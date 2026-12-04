"""Build and verify the deterministic GameDW-32 fixture. Run from any working directory."""

import argparse
import json
import math
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import dedent

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data.warehouse.events import generate_events, insert_rows
from data.warehouse.history import history_statements
from data.warehouse.metrics import METRICS
from data.warehouse.questions import LEVELS
from data.warehouse.schema import TABLES, create_tables
from datapilot.schemas import BenchmarkQuestion
from datapilot.semantic.semantic_layer import build_semantic_index
from datapilot.semantic.sql_ast_lineage import physical_tables


SEED = 42
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "gamedw"

# Expected output arity was established from the business questions, separately from SQL execution.
WIDTHS = {
    "L1_single_table": [2,2,2,2,2,2,2,2,2,1,2,2,2,1,2,1,2,2,2,2],
    "L2_multi_join": [2,3,2,2,3,2,2,2,2,2,3,2,3,2,2,2,2,3,3,2],
    "L3_window_cte": [3,4,2,2,2,3,1,3,2,2,3,5,3,2,3,3,3,3,1,2],
    "L4_metric_trap": [2,2,2,1,2,1,2,2,4,2,1,1,2,2,2,2,2,2,2,1],
}


def build_questions(conn):
    questions = []
    for level, cases in LEVELS.items():
        if len(cases) != 20 or len(WIDTHS[level]) != len(cases):
            raise ValueError(f"Expected 20 questions in {level}")
        for (question, tags, source), width in zip(cases, WIDTHS[level]):
            sql = dedent(source).strip()
            record = BenchmarkQuestion(question_id=f"GDW-{len(questions)+1:03d}", db_id="gamedw",
                                       question=question, gold_sql=sql, gold_tables=physical_tables(sql),
                                       difficulty=level, tags=tags.split())
            try:
                cur = conn.execute(sql)
                rows = cur.fetchall()
            except sqlite3.Error as error:
                raise ValueError(f"{record.question_id}: {error}") from error
            if (len(cur.description) != width or not rows
                    or any(cell is None or isinstance(cell, float) and not math.isfinite(cell)
                           for row in rows for cell in row)):
                raise ValueError(f"{record.question_id}: empty, non-finite or unexpected result shape")
            if not set(record.gold_tables) <= TABLES.keys():
                raise ValueError(f"{record.question_id}: unknown physical table")
            questions.append(record)
    return questions


def validate_warehouse(conn):
    counts = {name: conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] for name in TABLES}
    if not all(counts.values()) or conn.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("Empty warehouse table or broken foreign key")
    # Reconcile independently at different grains to catch fan-out and refund errors.
    checks = {
        "daily net revenue": """
          SELECT (SELECT SUM(net) FROM ads_kpi_daily_overview) =
                 (SELECT SUM(amount) FROM ods_payment_order_log WHERE pay_status='SUCCESS') -
                 (SELECT SUM(refund) FROM ods_refund_log)""",
        "distinct active user-days": """
          SELECT (SELECT SUM(dau) FROM ads_kpi_daily_overview) =
                 (SELECT COUNT(*) FROM (SELECT DISTINCT day,user_id FROM ods_user_login_log))""",
        "registered players": """
          SELECT (SELECT SUM(exposed) FROM ads_abtest_lift_summary) =
                 (SELECT COUNT(*) FROM ods_user_register_log)""",
        "funnel": """
          SELECT COUNT(*)=0 FROM dws_activity_funnel_daily WHERE finishers>participants OR participants>exposed""",
        "mature cohorts": """
          SELECT COUNT(*)=0 FROM dws_retention_cohort_base
          WHERE d1>installs OR d7>installs OR (d1 IS NULL AND d7 IS NOT NULL)""",
    }
    for label, sql in checks.items():
        if conn.execute(sql).fetchone()[0] != 1:
            raise ValueError(f"Warehouse reconciliation failed: {label}")
    return counts


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def build(output: Path = DEFAULT_OUTPUT):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    statements = history_statements()
    if len(statements) != 40 or len(METRICS) != 15:
        raise ValueError("Invalid history or catalog size")
    with TemporaryDirectory(prefix=".build-", dir=output) as stage:
        staging = Path(stage)
        db = staging / "gamedw.sqlite"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("BEGIN")
            create_tables(conn)
            source = generate_events(SEED)
            for name in TABLES:
                if name.startswith("ods_"):
                    insert_rows(conn, name, source[name])
            for idx, sql in enumerate(statements):
                conn.execute(sql).fetchall()
                if idx == 0:
                    # Service exports reference the newly materialized player profile.
                    for name, rows in source.items():
                        if name.startswith("dwd_"):
                            insert_rows(conn, name, rows)
            counts = validate_warehouse(conn)
            questions = build_questions(conn)
        history = staging / "history_queries.sql"
        history.write_text("\n\n".join(f"-- H{i:03d}\n{s};" for i, s in enumerate(statements, 1))+"\n", encoding="utf-8")
        catalog = staging / "metrics_catalog.json"
        write_json(catalog, [m.model_dump() for m in METRICS])
        (staging / "benchmark_gamedw_80.jsonl").write_text(
            "".join(q.model_dump_json()+"\n" for q in questions), encoding="utf-8")
        index = build_semantic_index(db, history, catalog)
        write_json(staging / "semantic_index.json", index.model_dump())
        # Publish only after all 80 queries, cross-grain checks, and AST extraction succeeded.
        for file in staging.iterdir():
            file.replace(output / file.name)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    counts = build(args.out)
    layers = Counter(t.split("_",1)[0] for t in counts)
    print(f"GameDW-32: {dict(layers)}, {sum(counts.values()):,} rows; seed={SEED}")
    print(f"40 history statements executed, 15 metrics, 80/80 reference queries validated. Output: {args.out}")
