"""Tests for sqlglot AST SQL guard, read-only SQLite sandbox, and standard MCP server tools."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from datapilot.executor import ReadonlySqlRunner, validate_sql_ast
from datapilot.mcp_server import create_mcp_server
from datapilot.schemas import BenchmarkQuestion, SemanticIndex

ROOT = Path(__file__).resolve().parents[1]
GAMEDW_DB = ROOT / "data" / "gamedw" / "gamedw.sqlite"
SEMANTIC_INDEX_PATH = ROOT / "data" / "gamedw" / "semantic_index.json"
BENCHMARK_PATH = ROOT / "data" / "gamedw" / "benchmark_gamedw_80.jsonl"


@pytest.fixture(scope="module")
def semantic_index() -> SemanticIndex:
    return SemanticIndex.model_validate_json(SEMANTIC_INDEX_PATH.read_bytes())


@pytest.fixture(scope="module")
def runner(semantic_index: SemanticIndex) -> ReadonlySqlRunner:
    return ReadonlySqlRunner(GAMEDW_DB, tables=semantic_index.tables)


@pytest.mark.parametrize(
    ("sql", "expected_prefix"),
    [
        ("", "EMPTY_SQL"),
        ("   ;  ", "EMPTY_SQL"),
        ("DROP TABLE ods_user_register_log", "NON_READONLY_STATEMENT"),
        ("DELETE FROM ods_user_register_log WHERE user_id = 1", "NON_READONLY_STATEMENT"),
        ("UPDATE dwd_user_profile SET os = 'iOS'", "NON_READONLY_STATEMENT"),
        ("INSERT INTO ods_user_register_log(user_id) VALUES (999999)", "NON_READONLY_STATEMENT"),
        ("ALTER TABLE dwd_user_profile ADD COLUMN hacked TEXT", "NON_READONLY_STATEMENT"),
        ("CREATE TABLE hacked_tbl (id INT)", "NON_READONLY_STATEMENT"),
        ("ATTACH DATABASE 'evil.db' AS evil", "NON_READONLY_STATEMENT"),
        ("DETACH DATABASE main", "NON_READONLY_STATEMENT"),
        ("PRAGMA table_info(dwd_user_profile)", "NON_READONLY_STATEMENT"),
        ("SELECT * FROM dwd_user_profile; DROP TABLE ods_user_register_log", "MULTI_STATEMENT_BLOCKED"),
        ("SELECT 1; SELECT 2", "MULTI_STATEMENT_BLOCKED"),
        ("SELECT name FROM sqlite_master", "FORBIDDEN_SYSTEM_TABLE"),
        ("SELECT sql FROM sqlite_schema", "FORBIDDEN_SYSTEM_TABLE"),
        ("SELECT load_extension('evil.so')", "FORBIDDEN_FUNCTION"),
        ("SELECT * INTO hacked_copy FROM dwd_user_profile", "FORBIDDEN_AST_NODE"),
        ("WITH c AS (SELECT 1) DELETE FROM dwd_user_profile", "NON_READONLY_STATEMENT"),
        ("SELECT * FROM dwd_user_profil_typo", "UNKNOWN_TABLE"),
        ("SELECT u.nonexistent_col FROM dwd_user_profile u", "UNKNOWN_COLUMN"),
        ("SELECT totally_fake_col FROM dwd_user_profile", "UNKNOWN_COLUMN"),
        ("SELECT FROM WHERE", "SYNTAX_ERROR"),
    ],
)
def test_sql_guard_blocks_unsafe_or_hallucinated_queries(
    semantic_index: SemanticIndex,
    sql: str,
    expected_prefix: str,
) -> None:
    res = validate_sql_ast(sql, tables=semantic_index.tables, db_path=GAMEDW_DB)
    assert res.is_safe is False
    assert res.blocked_reason is not None
    assert res.blocked_reason.startswith(expected_prefix), f"got {res.blocked_reason}"


def test_sql_guard_table_allowlist(semantic_index: SemanticIndex) -> None:
    res = validate_sql_ast(
        "SELECT COUNT(*) FROM ods_refund_log",
        tables=semantic_index.tables,
        db_path=GAMEDW_DB,
        allowed_tables={"dwd_user_profile"},
    )
    assert res.is_safe is False
    assert res.blocked_reason is not None
    assert "UNAUTHORIZED_TABLE" in res.blocked_reason


def test_sql_guard_limit_protection_and_explain(semantic_index: SemanticIndex) -> None:
    # Ungrouped row listing gets automatic LIMIT 200
    r_list = validate_sql_ast(
        "SELECT user_id, os FROM dwd_user_profile",
        tables=semantic_index.tables,
        db_path=GAMEDW_DB,
        default_limit=200,
    )
    assert r_list.is_safe and r_list.explain_ok
    assert "LIMIT 200" in r_list.normalized_sql.upper()
    assert len(r_list.explain_plan) >= 1

    # Pure scalar aggregate does NOT get unnecessary LIMIT
    r_agg = validate_sql_ast(
        "SELECT COUNT(*) FROM dwd_user_profile",
        tables=semantic_index.tables,
        db_path=GAMEDW_DB,
        default_limit=200,
    )
    assert r_agg.is_safe and r_agg.explain_ok
    assert "LIMIT" not in r_agg.normalized_sql.upper()

    # Explicit LIMIT 5 is preserved
    r_explicit = validate_sql_ast(
        "SELECT user_id FROM dwd_user_profile LIMIT 5",
        tables=semantic_index.tables,
        db_path=GAMEDW_DB,
        default_limit=200,
    )
    assert r_explicit.is_safe
    assert "LIMIT 5" in r_explicit.normalized_sql.upper()


def test_all_80_gamedw_gold_queries_pass_ast_guard_and_explain(semantic_index: SemanticIndex) -> None:
    lines = BENCHMARK_PATH.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 80
    for line in lines:
        q = BenchmarkQuestion.model_validate_json(line)
        res = validate_sql_ast(
            q.gold_sql,
            tables=semantic_index.tables,
            db_path=GAMEDW_DB,
            default_limit=None,
        )
        assert res.is_safe, f"{q.question_id} blocked unexpectedly: {res.blocked_reason}"
        assert res.explain_ok, f"{q.question_id} explain failed: {res.blocked_reason}"
        assert set(res.parsed_tables) == set(q.gold_tables), (
            f"{q.question_id} tables mismatch: {res.parsed_tables} vs {q.gold_tables}"
        )


def test_readonly_runner_truncation_timeout_and_write_protection(runner: ReadonlySqlRunner) -> None:
    # Truncation check
    res = runner.execute_guarded(
        "SELECT user_id, os FROM dwd_user_profile",
        max_rows=5,
        default_limit=50,
    )
    assert res.ok is True
    assert res.row_count == 5
    assert res.truncated is True
    assert res.guard_result is not None and res.guard_result.explain_ok

    # Timeout interruption on heavy recursive CTE
    slow_sql = (
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50000000) "
        "SELECT COUNT(*) FROM cnt"
    )
    slow_res = runner.execute_raw_readonly(slow_sql, timeout_ms=10, max_rows=10)
    assert slow_res.ok is False
    assert slow_res.error_type == "TIMEOUT_ERROR"

    # OS/SQLite read-only enforcement even if bypassing AST guard
    write_res = runner.execute_raw_readonly("DELETE FROM ods_refund_log")
    assert write_res.ok is False
    assert write_res.error_type in {"READONLY_VIOLATION", "EXECUTION_ERROR"}


def test_mcp_server_registers_and_executes_all_5_tools() -> None:
    server, toolset = create_mcp_server(GAMEDW_DB, SEMANTIC_INDEX_PATH, offline=True)

    # Verify protocol-level MCP tool registration
    tools = asyncio.run(server.list_tools())
    tool_names = {t.name for t in tools}
    expected = {
        "search_tables",
        "get_table_schema",
        "get_lineage_and_metrics",
        "validate_sql_ast",
        "execute_readonly_sql",
    }
    assert expected.issubset(tool_names)

    # Direct toolset contract checks
    s_res = toolset.search_tables("各渠道的净付费收入和退款率", top_k=5)
    assert s_res["count"] >= 5

    schema_res = toolset.get_table_schema(["dwd_payment_detail", "dwd_user_profile", "missing_tbl"])
    assert len(schema_res["tables"]) == 2
    assert schema_res["missing_tables"] == ["missing_tbl"]
    assert len(schema_res["recommended_joins"]) >= 1

    lin_res = toolset.get_lineage_and_metrics("dwd_payment_detail")
    assert len(lin_res["upstream_lineage"]) >= 1
    assert len(lin_res["metrics"]) >= 1

    val_res = toolset.validate_sql_ast("SELECT os, COUNT(*) FROM dwd_user_profile GROUP BY os")
    assert val_res["is_safe"] is True
    assert val_res["explain_ok"] is True

    exec_ok = toolset.execute_readonly_sql("SELECT os, COUNT(*) AS n FROM dwd_user_profile GROUP BY os")
    assert exec_ok["ok"] is True
    assert exec_ok["row_count"] >= 1

    exec_blocked = toolset.execute_readonly_sql("DROP TABLE dwd_user_profile")
    assert exec_blocked["ok"] is False
    assert exec_blocked["error_type"] == "NON_READONLY_STATEMENT"

    # Protocol-level MCP tool invocation round-trip
    raw_call = asyncio.run(
        server.call_tool(
            "execute_readonly_sql",
            {"sql": "SELECT COUNT(*) AS total_users FROM dwd_user_profile"},
        )
    )
    # mcp 2.x returns CallToolResult or (content, structured)
    if isinstance(raw_call, tuple):
        content_blocks = raw_call[0]
    elif hasattr(raw_call, "content"):
        content_blocks = raw_call.content
    else:
        content_blocks = raw_call
    payload = json.loads(content_blocks[0].text)
    assert payload["ok"] is True
    assert payload["rows"][0][0] > 0
