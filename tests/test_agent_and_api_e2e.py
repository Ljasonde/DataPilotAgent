"""End-to-end tests for self-repair Data Agent, LLM cache/budget breaker, Spider loader, eval, plots, and FastAPI SSE."""

from __future__ import annotations

import ast
import json
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from data.load_spider import convert_spider_or_bird
from datapilot.agent import DataPilotAgent
from datapilot.api import create_app
from datapilot.llm import BudgetExceededError, DeterministicMockLLM, LLMResponse, OpenAICompatClient
from datapilot.schemas import SemanticIndex
from experiments.export_web_demo import export_web_assets
from experiments.run_agent_eval import run_evaluation
from scripts.plot_eval_figures import generate_all_figures

ROOT = Path(__file__).resolve().parents[1]
GAMEDW_DB = ROOT / "data" / "gamedw" / "gamedw.sqlite"
SEMANTIC_INDEX_PATH = ROOT / "data" / "gamedw" / "semantic_index.json"
BENCHMARK_PATH = ROOT / "data" / "gamedw" / "benchmark_gamedw_80.jsonl"


def test_agent_self_repair_recovers_from_hallucinated_column() -> None:
    index = SemanticIndex.model_validate_json(SEMANTIC_INDEX_PATH.read_bytes())
    llm = DeterministicMockLLM(
        scripted_responses=[
            # Attempt 1: hallucinated column caught by AST guard
            "```sql\nSELECT nonexistent_os_col, COUNT(*) FROM ods_user_register_log GROUP BY nonexistent_os_col\n```",
            # Attempt 2: repaired with real column
            "```sql\nSELECT os, COUNT(*) AS cnt FROM ods_user_register_log GROUP BY os\n```",
        ]
    )
    agent = DataPilotAgent(GAMEDW_DB, index, llm, offline_retrieval=True)
    events: list[dict] = []
    trace, exec_res = agent.run(
        "各操作系统各有多少注册玩家？",
        question_id="GDW-REPAIR-TEST",
        strategy="DataPilot_Full",
        on_event=events.append,
    )
    assert len(trace.steps) == 2
    assert trace.steps[0].exec_ok is False
    assert trace.steps[0].error_type == "UNKNOWN_COLUMN"
    assert trace.steps[1].exec_ok is True
    assert trace.final_ok is True
    assert exec_res is not None and exec_res.ok and exec_res.row_count >= 1
    stages = [e["stage"] for e in events]
    assert "retrieve" in stages and "repair" in stages and "done" in stages


def test_openai_client_sqlite_cache_and_budget_breaker(tmp_path: Path) -> None:
    cache_db = tmp_path / "cache.sqlite"
    client = OpenAICompatClient(
        model="deepseek-chat",
        api_key="sk-test-dummy",
        cache_path=cache_db,
        max_api_calls=0,
        max_usd=1.0,
    )
    messages = [{"role": "user", "content": "SELECT 1"}]
    key = client._cache_key(messages, 0.0, 256)
    client._store_cache(
        key,
        LLMResponse(
            content="```sql\nSELECT 1\n```",
            model="deepseek-chat",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            cost_usd=0.0001,
        ),
    )
    # Cache hit succeeds even when max_api_calls=0
    hit = client.complete(messages, temperature=0.0, max_tokens=256)
    assert hit.cached is True
    assert "SELECT 1" in hit.content
    assert client.cache_hits == 1

    # Cache miss triggers strict BudgetExceededError
    try:
        client.complete([{"role": "user", "content": "uncached prompt"}], temperature=0.0, max_tokens=256)
        assert False, "Expected BudgetExceededError"
    except BudgetExceededError:
        pass


def test_spider_loader_converts_external_sqlite_benchmark(tmp_path: Path) -> None:
    db_dir = tmp_path / "databases" / "school"
    db_dir.mkdir(parents=True)
    db_file = db_dir / "school.sqlite"
    conn = sqlite3.connect(db_file)
    conn.execute("CREATE TABLE dept (dept_id INT PRIMARY KEY, name TEXT)")
    conn.execute("CREATE TABLE student (stu_id INT PRIMARY KEY, dept_id INT, score REAL)")
    conn.execute("INSERT INTO dept VALUES (1, 'CS'), (2, 'EE')")
    conn.execute("INSERT INTO student VALUES (10, 1, 95.0), (11, 2, 88.5)")
    conn.commit()
    conn.close()

    dev_json = tmp_path / "dev.json"
    dev_json.write_text(
        json.dumps(
            [
                {
                    "db_id": "school",
                    "question": "Average score by department?",
                    "query": "SELECT d.name, AVG(s.score) FROM dept d JOIN student s ON d.dept_id = s.dept_id GROUP BY d.name",
                }
            ]
        ),
        encoding="utf-8",
    )
    out_jsonl = tmp_path / "ext.jsonl"
    idx_dir = tmp_path / "indices"
    stats = convert_spider_or_bird(dev_json, tmp_path / "databases", out_jsonl, index_out_dir=idx_dir)
    assert stats["converted"] == 1
    assert stats["databases"] == 1
    assert (idx_dir / "school_semantic_index.json").exists()
    row = json.loads(out_jsonl.read_text(encoding="utf-8").splitlines()[0])
    assert set(row["gold_tables"]) == {"dept", "student"}


def test_end_to_end_eval_resume_plots_and_web_export(tmp_path: Path) -> None:
    out_dir = tmp_path / "eval_out"
    llm1 = DeterministicMockLLM(simulate_first_attempt_error=True)
    summary1 = run_evaluation(
        dataset_path=BENCHMARK_PATH,
        db_path=GAMEDW_DB,
        index_path=SEMANTIC_INDEX_PATH,
        out_dir=out_dir,
        llm=llm1,
        mode="smoke",
        limit=4,
    )
    assert summary1["is_mock"] is True
    assert summary1["question_count"] == 4
    assert summary1["strategies"]["DataPilot_Full"]["self_repair_lift"] >= 0.0
    assert (out_dir / "badcase_report.md").exists()

    # Checkpoint resume should make zero additional LLM calls
    llm2 = DeterministicMockLLM(simulate_first_attempt_error=True)
    summary2 = run_evaluation(
        dataset_path=BENCHMARK_PATH,
        db_path=GAMEDW_DB,
        index_path=SEMANTIC_INDEX_PATH,
        out_dir=out_dir,
        llm=llm2,
        mode="smoke",
        limit=4,
    )
    assert llm2.call_count == 0
    assert summary2["question_count"] == 4

    figs = generate_all_figures(out_dir, out_dir / "figures")
    assert len(figs) == 3
    for fig in figs:
        assert fig.exists() and fig.stat().st_size > 1000

    web_pub = tmp_path / "web_public"
    exp_res = export_web_assets(out_dir, web_pub, index_path=SEMANTIC_INDEX_PATH)
    assert exp_res["exported_traces"] == 4
    assert exp_res["copied_figures"] == 3
    assert (web_pub / "data" / "lineage.json").exists()


def test_fastapi_endpoints_and_sse_stream(tmp_path: Path) -> None:
    summary_file = tmp_path / "summary.json"
    summary_file.write_text(json.dumps({"ok": True, "mode": "smoke"}), encoding="utf-8")

    app = create_app(
        db_path=GAMEDW_DB,
        index_path=SEMANTIC_INDEX_PATH,
        eval_summary_path=summary_file,
        llm=DeterministicMockLLM(
            scripted_responses=[
                "```sql\nSELECT os, COUNT(*) AS n FROM ods_user_register_log GROUP BY os\n```"
            ]
        ),
        offline_retrieval=True,
    )
    client = TestClient(app)

    r_health = client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["tables"] == 32

    r_lin = client.get("/api/lineage")
    assert r_lin.status_code == 200
    assert len(r_lin.json()["joins"]) >= 20

    r_sum = client.get("/api/eval/summary")
    assert r_sum.status_code == 200
    assert r_sum.json()["mode"] == "smoke"

    with client.stream(
        "POST",
        "/api/ask/stream",
        json={"question": "各操作系统各有多少注册玩家？", "strategy": "DataPilot_Full"},
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    assert "event: retrieve" in body
    assert "event: draft" in body
    assert "event: guard" in body
    assert "event: execute" in body
    assert "event: done" in body


def test_agent_and_llm_modules_never_reference_gold_fields() -> None:
    forbidden = {"gold_sql", "gold_tables", "gold_result"}
    for directory in (ROOT / "datapilot" / "agent", ROOT / "datapilot" / "llm"):
        for py_file in directory.rglob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in forbidden:
                    raise AssertionError(f"Forbidden label '{node.id}' in {py_file}")
                if isinstance(node, ast.Attribute) and node.attr in forbidden:
                    raise AssertionError(f"Forbidden attr '.{node.attr}' in {py_file}")
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in forbidden:
                    raise AssertionError(f"Forbidden string '{node.value}' in {py_file}")
