import ast
import math
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from datapilot.eval.retrieval_metrics import macro_average, retrieval_metrics
from datapilot.retrieval.hybrid_retriever import HybridRetriever, STRATEGIES, reciprocal_rank_fusion
from datapilot.retrieval.tokenizer import tokenize
from datapilot.schemas import JoinEdge, LineageEdge, LineageGraph, MetricDef, SemanticIndex, TableMeta
from datapilot.semantic.metadata_extractor import extract_sqlite


def test_metric_formulas_and_duplicates():
    ranked = ["noise", "a", "a", "noise2", "b", "c"]
    result = retrieval_metrics(ranked, ["a", "b", "c"], context_size=6)
    dcg = 1 / math.log2(3) + 1 / math.log2(6)
    ideal = 1 + 1 / math.log2(3) + 1 / math.log2(4)
    assert result == pytest.approx({
        "Recall@1": 0, "Recall@3": 1/3, "Recall@5": 2/3, "Recall@10": 1,
        "Full-Table-Hit@5": 0, "MRR": 1/2, "NDCG@5": dcg/ideal,
        "ContextRecall": 1, "ContextFullHit": 1,
    })
    assert all(value == 0 for value in retrieval_metrics([], ["a"]).values())
    perfect = retrieval_metrics(["a"], ["a"])
    assert all(v == 1 for v in perfect.values())
    assert macro_average([result, perfect])["MRR"] == pytest.approx(0.75)
    with pytest.raises(ValueError):
        retrieval_metrics(["a"], [])


def test_rrf_depth_and_tokenizer():
    assert {"dwd","payment","detail","付费","订单","http","server","退款"} <= set(
        tokenize("dwd_payment_detail HTTPServer 退款"))
    names = list("abcdefghijklmnop")
    scores = reciprocal_rank_fusion([names, ["c","b"]])
    assert scores["c"] == pytest.approx(1/63 + 1/61)
    assert scores["b"] == pytest.approx(2/62)
    assert scores["o"] == pytest.approx(1/75)
    assert "p" not in scores


def _index():
    names = ["players", "items", "third", "association", "metric_source", "weak", "extra"]
    tables = [TableMeta(table_name=n, layer="external", domain="test", comment=n, columns=[], row_count=1)
              for n in names]
    joins = [JoinEdge(left_table=a, right_table=b, left_col="k", right_col="k", frequency=f)
             for a,b,f in [("players","association",8), ("items","association",6), ("third","weak",9)]]
    metric = MetricDef(metric_id="m", name="兑换转化率", aliases=["兑换率"],
                       recommended_tables=["metric_source","extra"], formula_desc="兑换/曝光", caveats=[])
    return SemanticIndex(tables=tables, graph=LineageGraph(joins=joins, edges=[]), metrics=[metric])


class FixedReranker:
    """Control the pre-expansion order so any new hit must come from graph/metric evidence."""
    def scores(self, question, documents):
        priority = {"players": 3, "items": 2, "third": 1}
        return [priority.get(doc.split()[0], 0) for doc in documents]


def test_bridge_and_metric_expansion_change_the_actual_context():
    index = _index()
    engine = HybridRetriever(index, offline=True, reranker=FixedReranker())
    result = engine.search("玩家的兑换率", top_k=3)
    assert [h.table_name for h in result] == ["players","items","third","association","metric_source"]
    assert [h.added_by_graph for h in result] == [False,False,False,True,True]
    target = ["players","association"]
    assert retrieval_metrics([h.table_name for h in result[:3]], target)["ContextFullHit"] == 0
    assert retrieval_metrics([h.table_name for h in result], target)["ContextFullHit"] == 1
    index.graph.joins.clear()
    without = HybridRetriever(index, offline=True, reranker=FixedReranker())
    assert "association" not in [h.table_name for h in without.search("玩家的兑换率", top_k=3)]
    expanded = engine.search("玩家的兑换率", top_k=3, include_tail=True)
    assert expanded[:5] == result
    assert len({h.table_name for h in expanded}) == len(expanded) == len(index.tables)


def test_lineage_can_complete_a_shared_neighbor():
    index = _index()
    index.graph.joins.clear()
    index.graph.edges = [LineageEdge(upstream_table=n, downstream_table="association", source_query_id="H1")
                         for n in ["players", "items"]]
    hits = HybridRetriever(index, offline=True, reranker=FixedReranker()).search("items", top_k=3)
    assert [(h.table_name,h.added_by_graph) for h in hits[3:]] == [("association",True)]


def test_all_offline_strategies_are_repeatable():
    engine = HybridRetriever(_index(), offline=True)
    for strategy in STRATEGIES:
        hits = engine.search("players", strategy, top_k=3)
        assert hits == engine.search("players", strategy, top_k=3)
        assert len({h.table_name for h in hits}) == len(hits)
        if strategy != STRATEGIES[-1]:
            assert len(hits) == 3 and all(not h.added_by_graph for h in hits)
    assert engine.search("players", STRATEGIES[0], 1)[0].table_name == "players"
    assert engine.search("players", STRATEGIES[1], 1)[0].table_name == "players"


def test_retrieval_source_has_no_answer_key_access():
    folder = Path(__file__).resolve().parents[1] / "datapilot" / "retrieval"
    sources = sorted(folder.rglob("*.py"))
    assert sources
    forbidden = {"gold_tables","gold_sql","gold_result"}
    for path in sources:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith(("data.", "experiments", "datapilot.eval")), path
            if isinstance(node, ast.Import):
                assert all(not n.name.startswith(("data.", "experiments", "datapilot.eval")) for n in node.names), path
        assert all(field not in source for field in forbidden), path


def test_sample_privacy_boundaries(tmp_path):
    path = tmp_path / "samples.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE products(product_id INTEGER, productName TEXT, city TEXT, email TEXT,
                IPAddress TEXT, accessToken TEXT, note TEXT);
            INSERT INTO products VALUES (7,'Explorer','上海','a@b.c','1.2.3.4','token','012345678901234567890123456789012');
            CREATE TABLE dwd_servers ( /* 运维 | 区服 */ server_id TEXT, user_id INTEGER);
            INSERT INTO dwd_servers VALUES ('青龙',11);
        """)
    game, external = extract_sqlite(path)
    assert [c.sample_values for c in game.columns] == [["青龙"], ["[已脱敏]"]]
    assert [c.sample_values for c in external.columns] == [
        [7], ["Explorer"], ["上海"], ["[已脱敏]"], ["[已脱敏]"], ["[已脱敏]"], ["[已脱敏]"]]
