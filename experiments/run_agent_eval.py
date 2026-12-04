"""End-to-end Text-to-SQL Data Agent evaluation harness with checkpoint resume and Badcase attribution."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import fmean
from typing import Any

from datapilot.agent.orchestrator import AGENT_STRATEGIES, DataPilotAgent
from datapilot.eval.badcase_analyzer import analyze_badcases, render_badcase_markdown
from datapilot.eval.sql_equiv import SqlEquivResult, evaluate_sql_equivalence
from datapilot.executor.readonly_runner import ReadonlySqlRunner
from datapilot.llm.base import BaseLLMClient
from datapilot.llm.mock_client import DeterministicMockLLM
from datapilot.llm.openai_client import OpenAICompatClient
from datapilot.schemas import AgentRunTrace, BenchmarkQuestion, SemanticIndex


def _percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * p) - 1))
    return float(ordered[idx])


def _load_questions(path: Path, mode: str, limit: int | None = None) -> list[BenchmarkQuestion]:
    questions = [
        BenchmarkQuestion.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if limit is not None:
        return questions[:limit]
    if mode == "smoke":
        # Balanced smoke slice: 3 per difficulty tier (12 total for GameDW-80)
        picked: list[BenchmarkQuestion] = []
        counts: dict[str, int] = {}
        for q in questions:
            if counts.get(q.difficulty, 0) < 3:
                picked.append(q)
                counts[q.difficulty] = counts.get(q.difficulty, 0) + 1
        return picked
    return questions


def _load_existing_traces(trace_file: Path) -> dict[tuple[str, str], dict[str, Any]]:
    cached: dict[tuple[str, str], dict[str, Any]] = {}
    if not trace_file.exists():
        return cached
    for line in trace_file.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        key = (obj["trace"]["question_id"], obj["trace"]["strategy_name"])
        cached[key] = obj
    return cached


def run_evaluation(
    *,
    dataset_path: str | Path,
    db_path: str | Path,
    index_path: str | Path,
    out_dir: str | Path,
    llm: BaseLLMClient,
    mode: str = "smoke",
    strategies: tuple[str, ...] = AGENT_STRATEGIES,
    offline_retrieval: bool = True,
    dense_model: str | None = None,
    rerank_model: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    trace_file = out / "raw_traces.jsonl"

    index = SemanticIndex.model_validate_json(Path(index_path).read_bytes())
    questions = _load_questions(Path(dataset_path), mode=mode, limit=limit)
    agent = DataPilotAgent(
        db_path,
        index,
        llm,
        offline_retrieval=offline_retrieval,
        dense_model=dense_model,
        rerank_model=rerank_model,
    )
    eval_runner = ReadonlySqlRunner(db_path, tables=index.tables)

    existing = _load_existing_traces(trace_file)
    records_by_strategy: dict[str, list[tuple[BenchmarkQuestion, AgentRunTrace, SqlEquivResult]]] = {
        s: [] for s in strategies
    }

    with trace_file.open("a", encoding="utf-8") as fh:
        for strategy in strategies:
            for q in questions:
                key = (q.question_id, strategy)
                if key in existing:
                    trace = AgentRunTrace.model_validate(existing[key]["trace"])
                    equiv = SqlEquivResult.model_validate(existing[key]["equiv"])
                else:
                    trace, _ = agent.run(
                        q.question,
                        question_id=q.question_id,
                        strategy=strategy,
                        default_limit=None,
                    )
                    equiv = evaluate_sql_equivalence(eval_runner, q.gold_sql, trace.final_sql)
                    row = {
                        "is_mock": bool(llm.is_mock),
                        "question": q.model_dump(),
                        "trace": trace.model_dump(),
                        "equiv": equiv.model_dump(),
                    }
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                    fh.flush()
                    existing[key] = row
                records_by_strategy[strategy].append((q, trace, equiv))

    strategy_metrics: dict[str, dict[str, Any]] = {}
    badcase_summaries: dict[str, dict[str, Any]] = {}

    for strategy in strategies:
        recs = records_by_strategy[strategy]
        n = max(1, len(recs))
        strict_hits = sum(1 for _, _, eq in recs if eq.strict_ex)
        relaxed_hits = sum(1 for _, _, eq in recs if eq.relaxed_ex)
        exec_valid = sum(1 for _, _, eq in recs if eq.pred_ok)
        first_pass_valid = sum(1 for _, tr, _ in recs if tr.steps and tr.steps[0].exec_ok)
        repaired_success = sum(
            1
            for _, tr, _ in recs
            if tr.steps and (not tr.steps[0].exec_ok) and tr.final_ok
        )

        recalls = []
        full_hits = []
        for q, tr, _ in recs:
            got = {h.table_name.lower() for h in tr.retrieved_tables}
            gold = {t.lower() for t in q.gold_tables}
            recalls.append(len(got & gold) / len(gold))
            full_hits.append(1.0 if gold.issubset(got) else 0.0)

        latencies = [tr.total_latency_ms for _, tr, _ in recs]
        tokens = [tr.total_tokens for _, tr, _ in recs]
        attempts = [len(tr.steps) for _, tr, _ in recs]

        strategy_metrics[strategy] = {
            "total": len(recs),
            "strict_ex": round(strict_hits / n, 4),
            "relaxed_ex": round(relaxed_hits / n, 4),
            "exec_valid_rate": round(exec_valid / n, 4),
            "first_pass_valid_rate": round(first_pass_valid / n, 4),
            "self_repair_lift": round(repaired_success / n, 4),
            "repaired_count": repaired_success,
            "context_table_recall": round(fmean(recalls), 4),
            "context_full_table_hit": round(fmean(full_hits), 4),
            "avg_attempts": round(fmean(attempts), 3),
            "avg_tokens": round(fmean(tokens), 1),
            "p50_latency_ms": round(_percentile(latencies, 0.50), 2),
            "p95_latency_ms": round(_percentile(latencies, 0.95), 2),
        }

        bc = analyze_badcases(strategy, recs)
        badcase_summaries[strategy] = bc.model_dump()

    primary_strategy = "DataPilot_Full" if "DataPilot_Full" in strategies else strategies[-1]
    primary_bc = analyze_badcases(primary_strategy, records_by_strategy[primary_strategy])
    (out / "badcase_report.md").write_text(render_badcase_markdown(primary_bc), encoding="utf-8")

    summary = {
        "mode": mode,
        "dataset": str(dataset_path),
        "is_mock": bool(llm.is_mock),
        "question_count": len(questions),
        "strategies": strategy_metrics,
        "primary_badcases": primary_bc.model_dump(),
        "all_badcases": badcase_summaries,
    }
    (out / "results_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def _print_table(summary: dict[str, Any]) -> None:
    tag = "MOCK" if summary["is_mock"] else "REAL"
    print(f"# DataPilot End-to-End Eval ({tag}, {summary['question_count']} questions)")
    print()
    print("| Strategy | Strict EX | Relaxed EX | First-Pass Valid | Final Valid | Repair Lift | Full-Table Hit | Avg Attempts | P95 ms |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for name, m in summary["strategies"].items():
        print(
            f"| {name} | {m['strict_ex']:.2%} | {m['relaxed_ex']:.2%} | "
            f"{m['first_pass_valid_rate']:.2%} | {m['exec_valid_rate']:.2%} | "
            f"+{m['self_repair_lift']:.2%} | {m['context_full_table_hit']:.2%} | "
            f"{m['avg_attempts']:.2f} | {m['p95_latency_ms']:.1f} |"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end DataPilotAgent benchmark evaluation")
    parser.add_argument("--mode", choices=["smoke", "full"], default="smoke")
    parser.add_argument("--backend", choices=["mock", "openai"], default="mock")
    parser.add_argument("--dataset", default="data/gamedw/benchmark_gamedw_80.jsonl")
    parser.add_argument("--db", default="data/gamedw/gamedw.sqlite")
    parser.add_argument("--index", default="data/gamedw/semantic_index.json")
    parser.add_argument("--out", default="outputs/smoke_agent")
    parser.add_argument("--model", default=None)
    parser.add_argument("--max-api-calls", type=int, default=600)
    parser.add_argument("--max-usd", type=float, default=3.0)
    parser.add_argument("--offline-retrieval", action="store_true")
    parser.add_argument("--dense-model", default=None)
    parser.add_argument("--rerank-model", default=None)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()

    if args.backend == "mock":
        llm: BaseLLMClient = DeterministicMockLLM(simulate_first_attempt_error=True)
        offline_ret = True
    else:
        llm = OpenAICompatClient(
            model=args.model,
            max_api_calls=args.max_api_calls,
            max_usd=args.max_usd,
        )
        offline_ret = args.offline_retrieval

    summary = run_evaluation(
        dataset_path=args.dataset,
        db_path=args.db,
        index_path=args.index,
        out_dir=args.out,
        llm=llm,
        mode=args.mode,
        offline_retrieval=offline_ret,
        dense_model=args.dense_model,
        rerank_model=args.rerank_model,
        limit=args.limit,
    )
    _print_table(summary)


if __name__ == "__main__":
    main()
