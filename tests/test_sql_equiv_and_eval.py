"""Tests for SQL result equivalence judge, 6-category Badcase attribution, and anti-leakage audit."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from datapilot.eval import (
    ALL_BADCASE_CATEGORIES,
    SqlEquivResult,
    analyze_badcases,
    compare_result_sets,
    evaluate_sql_equivalence,
    has_explicit_order_by,
    render_badcase_markdown,
)
from datapilot.executor import ReadonlySqlRunner
from datapilot.schemas import (
    AgentRunTrace,
    BenchmarkQuestion,
    RepairStep,
    RetrievalHit,
    SemanticIndex,
    SqlGuardResult,
)

ROOT = Path(__file__).resolve().parents[1]
GAMEDW_DB = ROOT / "data" / "gamedw" / "gamedw.sqlite"
SEMANTIC_INDEX_PATH = ROOT / "data" / "gamedw" / "semantic_index.json"


@pytest.fixture(scope="module")
def runner() -> ReadonlySqlRunner:
    index = SemanticIndex.model_validate_json(SEMANTIC_INDEX_PATH.read_bytes())
    return ReadonlySqlRunner(GAMEDW_DB, tables=index.tables)


def test_compare_result_sets_edge_cases() -> None:
    # 1. Row-order insensitive multiset equality
    strict, relaxed, _ = compare_result_sets(
        [["iOS", 10], ["Android", 20]],
        [["Android", 20], ["iOS", 10]],
        order_sensitive=False,
    )
    assert strict is True and relaxed is True

    # 2. Row-order sensitive rejects swapped rows
    strict, relaxed, _ = compare_result_sets(
        [["iOS", 10], ["Android", 20]],
        [["Android", 20], ["iOS", 10]],
        order_sensitive=True,
    )
    assert strict is False and relaxed is False

    # 3. Duplicate row multiplicity is preserved (not plain set equality!)
    strict, relaxed, _ = compare_result_sets(
        [[1], [1], [2]],
        [[1], [2], [2]],
        order_sensitive=False,
    )
    assert strict is False and relaxed is False

    # 4. Column permutation still passes strict EX
    strict, relaxed, _ = compare_result_sets(
        [["iOS", 10], ["Android", 20]],
        [[20, "Android"], [10, "iOS"]],
        order_sensitive=False,
    )
    assert strict is True and relaxed is True

    # 5. Float tolerance (including rounding boundary & int/float interoperability)
    strict, relaxed, _ = compare_result_sets(
        [["A", 0.123449, 5]],
        [["A", 0.123451, 5.0]],
        order_sensitive=True,
    )
    assert strict is True and relaxed is True

    # 6. NULL handling: None == None, None != 0 and None != ""
    s_null, _, _ = compare_result_sets([[None, 1]], [[None, 1]], order_sensitive=False)
    s_zero, _, _ = compare_result_sets([[None, 1]], [[0, 1]], order_sensitive=False)
    s_empty_str, _, _ = compare_result_sets([[None, 1]], [["", 1]], order_sensitive=False)
    assert s_null is True and s_zero is False and s_empty_str is False

    # 7. Empty result sets
    s_emp, r_emp, _ = compare_result_sets([], [], gold_col_count=2, pred_col_count=2)
    assert s_emp is True and r_emp is True
    s_emp_ne, _, _ = compare_result_sets([[1]], [])
    assert s_emp_ne is False

    # 8. Extra helper column: strict=False, relaxed=True
    strict, relaxed, _ = compare_result_sets(
        [["iOS", 10], ["Android", 20]],
        [[1, "Android", 20], [2, "iOS", 10]],
        order_sensitive=False,
    )
    assert strict is False and relaxed is True


def test_has_explicit_order_by() -> None:
    assert has_explicit_order_by("SELECT a FROM t ORDER BY a DESC LIMIT 3") is True
    assert has_explicit_order_by("SELECT a FROM (SELECT a FROM t ORDER BY a)") is False
    assert has_explicit_order_by("SELECT a, COUNT(*) FROM t GROUP BY a") is False


def test_evaluate_sql_equivalence_against_real_gamedw(runner: ReadonlySqlRunner) -> None:
    gold = "SELECT os, COUNT(*) FROM ods_user_register_log GROUP BY os"
    # Semantically identical with swapped columns and CTE wrapper
    pred_equiv = "WITH base AS (SELECT os FROM ods_user_register_log) SELECT COUNT(*) AS cnt, os FROM base GROUP BY os"
    res_ok = evaluate_sql_equivalence(runner, gold, pred_equiv)
    assert res_ok.gold_ok and res_ok.pred_ok
    assert res_ok.strict_ex is True and res_ok.relaxed_ex is True

    # Extra helper column -> strict False, relaxed True
    pred_extra = "SELECT os, COUNT(*) AS cnt, 'all' AS tag FROM ods_user_register_log GROUP BY os"
    res_extra = evaluate_sql_equivalence(runner, gold, pred_extra)
    assert res_extra.strict_ex is False and res_extra.relaxed_ex is True

    # Wrong filter -> both False
    pred_wrong = "SELECT os, COUNT(*) FROM ods_user_register_log WHERE os = 'iOS' GROUP BY os"
    res_wrong = evaluate_sql_equivalence(runner, gold, pred_wrong)
    assert res_wrong.strict_ex is False and res_wrong.relaxed_ex is False


def _make_trace(
    qid: str,
    retrieved: list[str],
    *,
    err_type: str | None = None,
    err_msg: str | None = None,
    blocked: str | None = None,
    exec_ok: bool = True,
    row_count: int = 1,
    sql: str = "SELECT 1",
) -> AgentRunTrace:
    guard = SqlGuardResult(
        is_safe=blocked is None,
        blocked_reason=blocked,
        parsed_tables=retrieved,
        parsed_columns=[],
        explain_ok=blocked is None,
        explain_plan=[],
        normalized_sql=sql,
    )
    step = RepairStep(
        attempt=1,
        sql=sql,
        guard_result=guard,
        exec_ok=exec_ok,
        error_type=err_type,
        error_message=err_msg,
        row_count=row_count,
        latency_ms=1.0,
    )
    return AgentRunTrace(
        question_id=qid,
        question=f"q-{qid}",
        strategy_name="DataPilot_Full",
        retrieved_tables=[RetrievalHit(table_name=t) for t in retrieved],
        matched_metrics=[],
        steps=[step],
        final_sql=sql,
        final_ok=exec_ok,
        total_tokens=100,
        total_latency_ms=10.0,
    )


def test_badcase_analyzer_classifies_all_6_categories_and_renders_markdown() -> None:
    def q(qid: str, diff: str, tables: list[str]) -> BenchmarkQuestion:
        return BenchmarkQuestion(
            question_id=qid,
            db_id="gamedw",
            question=f"测试问题 {qid}",
            gold_tables=tables,
            gold_sql="SELECT 1",
            difficulty=diff,
            tags=["测试"],
        )

    records = [
        # 0. Passed
        (
            q("Q0", "L1_single_table", ["t1"]),
            _make_trace("Q0", ["t1"]),
            SqlEquivResult(strict_ex=True, relaxed_ex=True, gold_ok=True, pred_ok=True, order_sensitive=False, gold_row_count=2, pred_row_count=2),
        ),
        # 1. RETRIEVAL_MISS
        (
            q("Q1", "L2_multi_join", ["t1", "t2"]),
            _make_trace("Q1", ["t1"]),
            SqlEquivResult(strict_ex=False, relaxed_ex=False, gold_ok=True, pred_ok=True, order_sensitive=False, gold_row_count=2, pred_row_count=1),
        ),
        # 2. SCHEMA_HALLUCINATION
        (
            q("Q2", "L1_single_table", ["t1"]),
            _make_trace("Q2", ["t1"], err_type="UNKNOWN_COLUMN", err_msg="UNKNOWN_COLUMN: t1.bad", blocked="UNKNOWN_COLUMN: t1.bad", exec_ok=False, row_count=0),
            SqlEquivResult(strict_ex=False, relaxed_ex=False, gold_ok=True, pred_ok=False, order_sensitive=False, gold_row_count=2, pred_row_count=0),
        ),
        # 3. SYNTAX_OR_DIALECT_ERROR
        (
            q("Q3", "L3_window_cte", ["t1"]),
            _make_trace("Q3", ["t1"], err_type="SYNTAX_ERROR", err_msg="SYNTAX_ERROR: bad token", blocked="SYNTAX_ERROR: bad token", exec_ok=False, row_count=0),
            SqlEquivResult(strict_ex=False, relaxed_ex=False, gold_ok=True, pred_ok=False, order_sensitive=False, gold_row_count=2, pred_row_count=0),
        ),
        # 4. METRIC_CAVEAT_MISS
        (
            q("Q4", "L4_metric_trap", ["t1"]),
            _make_trace("Q4", ["t1"]),
            SqlEquivResult(strict_ex=False, relaxed_ex=False, gold_ok=True, pred_ok=True, order_sensitive=False, gold_row_count=2, pred_row_count=2, reason="value_mismatch"),
        ),
        # 5. EMPTY_OR_TIMEOUT
        (
            q("Q5", "L2_multi_join", ["t1"]),
            _make_trace("Q5", ["t1"], row_count=0),
            SqlEquivResult(strict_ex=False, relaxed_ex=False, gold_ok=True, pred_ok=True, order_sensitive=False, gold_row_count=3, pred_row_count=0),
        ),
        # 6. LOGIC_MISMATCH
        (
            q("Q6", "L3_window_cte", ["t1"]),
            _make_trace("Q6", ["t1"]),
            SqlEquivResult(strict_ex=False, relaxed_ex=False, gold_ok=True, pred_ok=True, order_sensitive=False, gold_row_count=2, pred_row_count=2, reason="value_mismatch"),
        ),
    ]

    summary = analyze_badcases("DataPilot_Full", records)
    assert summary.total_questions == 7
    assert summary.passed_strict == 1
    assert summary.failed_count == 6
    for cat in ALL_BADCASE_CATEGORIES:
        assert summary.category_counts[cat] == 1, f"Expected 1 for {cat}, got {summary.category_counts}"

    md = render_badcase_markdown(summary)
    assert "# Badcase 自动归因报告" in md
    for cat in ALL_BADCASE_CATEGORIES:
        assert cat in md


def test_runtime_modules_never_reference_gold_fields() -> None:
    """Static AST audit: retrieval/executor/mcp/semantic modules must never read gold_* labels."""
    forbidden = {"gold_sql", "gold_tables", "gold_result"}
    target_dirs = [
        ROOT / "datapilot" / "semantic",
        ROOT / "datapilot" / "retrieval",
        ROOT / "datapilot" / "executor",
        ROOT / "datapilot" / "mcp_server",
    ]
    checked_files = 0
    for directory in target_dirs:
        for py_file in directory.rglob("*.py"):
            checked_files += 1
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in forbidden:
                    pytest.fail(f"Forbidden label '{node.id}' found in {py_file}")
                if isinstance(node, ast.Attribute) and node.attr in forbidden:
                    pytest.fail(f"Forbidden attribute '.{node.attr}' found in {py_file}")
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in forbidden:
                    pytest.fail(f"Forbidden string '{node.value}' found in {py_file}")
    assert checked_files >= 10
