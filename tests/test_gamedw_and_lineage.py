import json
import shutil
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from graphlib import TopologicalSorter
from unittest.mock import Mock

import pytest
import sqlglot
from pydantic import ValidationError

from data.build_gamedw import build
from datapilot.schemas import BenchmarkQuestion, SemanticIndex, TableMeta
from datapilot.semantic.metadata_extractor import extract_mysql, extract_sqlite
from datapilot.semantic.semantic_layer import build_semantic_index
from datapilot.semantic.sql_ast_lineage import extract_lineage, physical_tables


@pytest.fixture(scope="module")
def warehouse(tmp_path_factory):
    path = tmp_path_factory.mktemp("gamedw")
    build(path)
    return path


@pytest.fixture
def db(warehouse):
    with closing(sqlite3.connect((warehouse / "gamedw.sqlite").as_uri() + "?mode=ro", uri=True)) as conn:
        yield conn


def test_layers_integrity_and_reproducibility(warehouse, db, tmp_path):
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    tables = extract_sqlite(warehouse / "gamedw.sqlite")
    assert Counter(t.layer for t in tables) == {"ods": 8, "dwd": 10, "dws": 8, "ads": 6}
    assert all(t.row_count > 0 and t.domain and t.comment and t.ddl for t in tables)
    assert all(c.comment for t in tables for c in t.columns)
    assert sum(t.row_count for t in tables if t.layer == "ods") > 10000
    assert sum(c.fk_target is not None for t in tables for c in t.columns) >= 20
    build(tmp_path)
    for file in warehouse.iterdir():
        assert file.read_bytes() == (tmp_path / file.name).read_bytes(), file.name


def test_every_reference_executes_with_independently_verified_reads(warehouse, db):
    cases = [BenchmarkQuestion.model_validate_json(line) for line in
             (warehouse / "benchmark_gamedw_80.jsonl").read_bytes().splitlines()]
    assert len({case.question for case in cases}) == len({c.question_id for c in cases}) == 80
    assert len({case.gold_sql for case in cases}) == 80
    assert sorted(Counter(c.difficulty for c in cases).values()) == [20]*4
    read_tables = set()

    def trace_read(action, name, column, database, source):
        if action == sqlite3.SQLITE_READ:
            read_tables.add(name)
        return sqlite3.SQLITE_OK

    db.set_authorizer(trace_read)
    for case in cases:
        read_tables.clear()
        records = db.execute(case.gold_sql).fetchall()
        assert records and all(v is not None for row in records for v in row), case.question_id
        assert set(case.gold_tables) == read_tables, case.question_id
        if case.difficulty.startswith("L1"):
            assert len(read_tables) == 1
        if case.difficulty.startswith("L2"):
            assert 2 <= len(read_tables) <= 4
    assert len({t for case in cases for t in case.gold_tables}) == 32


def test_payment_and_attribution_reconcile(db):
    assert set(dict(db.execute("SELECT status,COUNT(*) FROM dwd_payment_detail GROUP BY status"))) == {
        "FAILED", "PAID", "PARTIAL", "REFUNDED"}
    assert db.execute("""SELECT COUNT(*) FROM ods_refund_log r JOIN ods_payment_order_log p USING(order_id)
                         WHERE r.day>p.day""").fetchone()[0] > 0
    daily_cash = dict(db.execute("""
        SELECT p.day,SUM(CASE WHEN p.pay_status='SUCCESS' THEN p.amount ELSE 0 END)-SUM(COALESCE(r.refund,0))
        FROM ods_payment_order_log p LEFT JOIN ods_refund_log r USING(order_id) GROUP BY p.day"""))
    for day, net in db.execute("SELECT day,net FROM ads_kpi_daily_overview"):
        assert daily_cash.get(day, 0) == net
    assert db.execute("SELECT SUM(cost) FROM dws_channel_daily_roi").fetchone() == db.execute(
        "SELECT SUM(cost) FROM ods_ad_click_log").fetchone()
    last_click = {}
    for uid, click, channel in db.execute("SELECT user_id,click_id,channel FROM ods_ad_click_log ORDER BY day,click_id"):
        last_click[uid] = (channel, click)
    for uid, channel, click in db.execute("SELECT user_id,channel,click_id FROM dwd_channel_attribution"):
        assert (channel, click) == last_click.get(uid, ("organic", None))


def test_retention_and_ltv_from_raw_activity(db):
    users = defaultdict(set)
    for uid, reg in db.execute("SELECT user_id,reg_day FROM ods_user_register_log"):
        users[date.fromisoformat(reg)].add(uid)
    active = defaultdict(set)
    for uid, day in db.execute("SELECT user_id,day FROM ods_user_login_log"):
        active[date.fromisoformat(day)].add(uid)
    end = max(active)
    for reg, installs, d1, d7 in db.execute("SELECT * FROM dws_retention_cohort_base"):
        start = date.fromisoformat(reg)
        assert len(users[start]) == installs
        for offset, value in ((1,d1), (7,d7)):
            follow = start + timedelta(days=offset)
            expected = len(active[follow] & users[start]) if follow <= end else None
            assert value == expected

    expected_ltv = {}
    for uid, reg, channel in db.execute("""
        SELECT r.user_id,r.reg_day,a.channel FROM ods_user_register_log r
        JOIN dwd_channel_attribution a USING(user_id)"""):
        start = date.fromisoformat(reg)
        if start + timedelta(days=6) <= end:
            expected_ltv.setdefault((reg, channel), [0, 0])[0] += 1
    for reg, channel, revenue in db.execute("""
        SELECT r.reg_day,a.channel,p.net FROM dwd_payment_detail p JOIN ods_user_register_log r USING(user_id)
        JOIN dwd_channel_attribution a USING(user_id) WHERE p.day BETWEEN r.reg_day AND date(r.reg_day,'+6 days')"""):
        if (reg,channel) in expected_ltv:
            expected_ltv[reg,channel][1] += revenue
    assert {(r,c):[n,v] for r,c,n,v in db.execute("SELECT * FROM ads_channel_ltv_report")} == expected_ltv


def test_experiments_funnel_and_guild_wars(db):
    for arm, exposed, payers, rate, _ in db.execute("SELECT * FROM ads_abtest_lift_summary"):
        denominator, numerator = db.execute("""
            SELECT COUNT(DISTINCT u.user_id),COUNT(DISTINCT p.user_id) FROM ods_user_register_log u
            LEFT JOIN ods_payment_order_log p ON p.user_id=u.user_id AND p.day=u.reg_day AND p.pay_status='SUCCESS'
            WHERE u.ab_group=?""", (arm,)).fetchone()
        assert exposed == denominator and payers == numerator
        assert rate == pytest.approx(numerator/denominator)
    assert db.execute("""SELECT COUNT(*) FROM dws_activity_funnel_daily
                         WHERE exposed < participants OR participants < finishers""").fetchone() == (0,)
    assert not db.execute("""SELECT match_id FROM dwd_pvp_match_detail GROUP BY match_id
                             HAVING COUNT(*)<>2 OR SUM(won)<>1 OR COUNT(DISTINCT user_id)<>2""").fetchone()
    assert db.execute("SELECT SUM(score) FROM dwd_pvp_match_detail WHERE mode='公会战'").fetchone() == db.execute(
        "SELECT SUM(score) FROM dws_guild_weekly_rank").fetchone()


def test_metadata_and_persisted_graph(warehouse, db):
    index = SemanticIndex.model_validate_json((warehouse / "semantic_index.json").read_bytes())
    metadata = {t.table_name: t for t in index.tables}
    for col in metadata["dwd_payment_detail"].columns:
        assert col.sample_values
    order_id = metadata["dwd_payment_detail"].columns[0]
    assert order_id.is_pk and order_id.fk_target == "ods_payment_order_log.order_id"
    assert order_id.sample_values == ["[已脱敏]"]
    assert len(index.metrics) == len({m.metric_id for m in index.metrics}) == 15
    assert all(set(m.recommended_tables) <= metadata.keys() for m in index.metrics)

    statements = sqlglot.parse((warehouse / "history_queries.sql").read_text("utf-8"), read="sqlite")
    assert len(statements) == 40
    # Prepare and execute every archived SQL statement against empty destinations in a disposable in-memory copy.
    with closing(sqlite3.connect(":memory:")) as replica:
        db.backup(replica)
        for statement in statements:
            if isinstance(statement, sqlglot.exp.Insert):
                replica.execute(f'DELETE FROM "{statement.this.name}"')
            replica.execute(statement.sql(dialect="sqlite")).fetchall()

    dag = TopologicalSorter()
    fields = {name: {c.name for c in t.columns} for name,t in metadata.items()}
    for e in index.graph.edges:
        assert e.upstream_table in fields and e.downstream_table in fields
        dag.add(e.downstream_table, e.upstream_table)
        if e.upstream_col:
            assert e.upstream_col in fields[e.upstream_table]
            assert e.downstream_col in fields[e.downstream_table]
    assert list(dag.static_order())
    origins = {(e.upstream_table,e.upstream_col) for e in index.graph.edges
               if e.downstream_table == "dwd_payment_detail" and e.downstream_col == "net"}
    assert origins == {("ods_refund_log","refund"), ("ods_payment_order_log","amount"), ("ods_payment_order_log","pay_status")}
    assert any(j.frequency >= 2 for j in index.graph.joins)
    assert all(j.left_col in fields[j.left_table] and j.right_col in fields[j.right_table] for j in index.graph.joins)


def test_cte_scoping_ordinal_targets_and_frequency():
    graph = extract_lineage("""
        INSERT INTO totals (buyer, value)
        WITH unused AS (SELECT id FROM decoy), first AS (SELECT p.uid AS person,p.amount AS v FROM payments p),
        second AS (SELECT f.person,f.v FROM first f)
        SELECT s.person,s.v*2 FROM second s JOIN users u ON s.person=u.id AND s.v>0;
        SELECT u.id FROM users u JOIN (SELECT uid FROM payments) p ON u.id=p.uid;
    """)
    assert {(e.upstream_table,e.upstream_col,e.downstream_col) for e in graph.edges} == {
        ("payments",None,None), ("users",None,None), ("payments","uid","buyer"), ("payments","amount","value")}
    assert [(j.left_table,j.left_col,j.right_table,j.right_col,j.frequency) for j in graph.joins] == [
        ("payments","uid","users","id",2)]
    assert physical_tables("""WITH data AS (SELECT id FROM source) SELECT id FROM data
                              UNION ALL SELECT id FROM (WITH data AS (SELECT id FROM other) SELECT id FROM data)""") == ["other","source"]


@pytest.mark.parametrize(("dialect","query"), [
    ("mysql", "CREATE TABLE mart AS SELECT p.uid AS buyer FROM payments p JOIN users u ON p.uid=u.id"),
    ("hive", "INSERT OVERWRITE TABLE mart SELECT p.uid AS buyer FROM payments p JOIN users u ON p.uid=u.id"),
    ("sqlite", "WITH c AS (SELECT uid FROM payments) INSERT INTO mart(buyer) SELECT c.uid FROM c JOIN users u ON c.uid=u.id"),
])
def test_lineage_dialects(dialect, query):
    graph = extract_lineage(query, dialect=dialect)
    assert any((e.upstream_table,e.upstream_col,e.downstream_table,e.downstream_col) ==
               ("payments","uid","mart","buyer") for e in graph.edges)
    assert graph.joins[0].frequency == 1


def test_wildcard_union_and_insert_target_order(warehouse):
    tables = extract_sqlite(warehouse / "gamedw.sqlite", sample_size=0)
    graph = extract_lineage("INSERT INTO dwd_user_profile SELECT * FROM ods_user_register_log", tables)
    assert {e.downstream_col for e in graph.edges if e.upstream_col} == {"user_id","reg_day","server_id","os","ab_group"}
    graph = extract_lineage("""CREATE TABLE result AS SELECT uid AS person FROM pay
                               UNION ALL SELECT player AS who FROM refund""")
    assert {(e.upstream_table,e.upstream_col) for e in graph.edges if e.downstream_col=="person"} == {
        ("pay","uid"), ("refund","player")}


def test_external_sqlite_masking_and_composite_keys(tmp_path):
    path = tmp_path / "edge #1.sqlite"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript('CREATE TABLE "odd table"(id INTEGER,email TEXT,n INTEGER,PRIMARY KEY(id,n));'
                           """INSERT INTO "odd table" VALUES(1,'player@example.test',7)""")
    table, = extract_sqlite(path)
    assert table.layer == "external" and table.row_count == 1
    assert [c.is_pk for c in table.columns] == [True,False,True]
    assert table.columns[1].sample_values == ["[已脱敏]"]
    assert table.columns[2].sample_values == [7]
    with pytest.raises(sqlite3.OperationalError):
        extract_sqlite(tmp_path / "missing")
    assert not (tmp_path / "missing").exists()


def test_mysql_catalog_mapping():
    connection, cur = Mock(), Mock()
    connection.cursor.return_value = cur
    cur.fetchall.side_effect = [[("events","业务事件")], [("user_id","users","id")],
                                [("user_id","bigint","","PRI"),("email","varchar(64)","邮箱","")],
                                [(9,"player@example.test")]]
    cur.fetchone.side_effect = [(1,),("events","CREATE TABLE events (...)")]
    table, = extract_mysql(connection,"games")
    assert table.row_count == 1 and table.comment == "业务事件"
    assert table.columns[0].fk_target == "users.id" and table.columns[0].is_pk
    assert table.columns[1].sample_values == ["[已脱敏]"]
    cur.close.assert_called_once()


def test_implicit_foreign_keys_and_camelcase_masking(tmp_path):
    path = tmp_path / "implicit.sqlite"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE accounts(region TEXT, accountId INTEGER, PRIMARY KEY(region,accountId));
            CREATE TABLE tickets(region TEXT, owner INTEGER, FOREIGN KEY(region,owner) REFERENCES accounts);
            INSERT INTO accounts VALUES ('east',987654321);
        """)
    accounts, tickets = extract_sqlite(path)
    assert accounts.columns[1].sample_values == ["[已脱敏]"]
    assert [c.fk_target for c in tickets.columns] == ["accounts.region","accounts.accountId"]


def test_semantic_layer_requires_only_runtime_inputs(warehouse, tmp_path):
    for name in ("gamedw.sqlite", "history_queries.sql", "metrics_catalog.json"):
        shutil.copyfile(warehouse / name, tmp_path / name)
    catalog = tmp_path / "metrics_catalog.json"
    index = build_semantic_index(tmp_path / "gamedw.sqlite", tmp_path / "history_queries.sql", catalog)
    assert index == SemanticIndex.model_validate_json((warehouse / "semantic_index.json").read_bytes())
    data = json.loads(catalog.read_bytes())
    data[0]["recommended_tables"] = ["missing"]
    invalid = tmp_path / "invalid.json"
    invalid.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown tables"):
        build_semantic_index(warehouse / "gamedw.sqlite", warehouse / "history_queries.sql", invalid)
    with pytest.raises(ValidationError):
        TableMeta.model_validate({"table_name":"x", "layer":"external", "comment":"", "domain":"external",
                                  "row_count":"1", "columns":[]})
