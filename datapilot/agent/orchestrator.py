"""Plan -> Retrieve -> Draft -> AST Guard -> Readonly Execute -> Self-Repair Data Agent state machine."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from datapilot.executor.readonly_runner import QueryExecutionResult, ReadonlySqlRunner
from datapilot.executor.sql_guard import validate_sql_ast
from datapilot.llm.base import BaseLLMClient
from datapilot.retrieval.hybrid_retriever import HybridRetriever
from datapilot.schemas import (
    AgentRunTrace,
    JoinEdge,
    MetricDef,
    RepairStep,
    SemanticIndex,
    SqlGuardResult,
)

from .prompts import (
    build_repair_prompt,
    build_system_prompt,
    build_user_prompt,
    extract_sql_from_response,
)

AGENT_STRATEGIES = (
    "Baseline_Naive",
    "BM25_OneShot",
    "Hybrid_OneShot",
    "DataPilot_Full",
)

EventCallback = Callable[[dict[str, Any]], None]


def _match_metrics(question: str, metrics: list[MetricDef]) -> list[MetricDef]:
    matched: list[MetricDef] = []
    for metric in metrics:
        terms = [metric.name, *metric.aliases]
        for term in terms:
            if not term:
                continue
            pattern = re.escape(term)
            if term.isascii():
                pattern = rf"(?<![a-zA-Z0-9]){pattern}(?![a-zA-Z0-9])"
            if re.search(pattern, question, re.I):
                matched.append(metric)
                break
    return matched


class DataPilotAgent:
    """Multi-stage warehouse Data Agent supporting ablation strategies and live SSE event streaming."""

    def __init__(
        self,
        db_path: str | Path,
        index: SemanticIndex,
        llm: BaseLLMClient,
        *,
        offline_retrieval: bool = False,
        dense_model: str | None = None,
        rerank_model: str | None = None,
        dialect: str = "sqlite",
        timeout_ms: int = 5000,
        max_rows: int = 200,
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.index = index
        self.llm = llm
        self.dialect = dialect
        self.timeout_ms = timeout_ms
        self.max_rows = max_rows
        self.tables_by_name = {t.table_name: t for t in index.tables}
        ret_kwargs: dict[str, Any] = {"offline": offline_retrieval}
        if dense_model:
            ret_kwargs["dense_model"] = dense_model
        if rerank_model:
            ret_kwargs["rerank_model"] = rerank_model
        self.retriever = HybridRetriever(index, **ret_kwargs)
        self.runner = ReadonlySqlRunner(self.db_path, tables=index.tables, dialect=dialect)

    def _strategy_config(self, strategy: str) -> dict[str, Any]:
        if strategy == "Baseline_Naive":
            return {
                "retrieval": "R0_BM25",
                "top_k": 3,
                "use_joins": False,
                "use_metrics": False,
                "minimal_schema": True,
                "max_repairs": 0,
            }
        if strategy == "BM25_OneShot":
            return {
                "retrieval": "R0_BM25",
                "top_k": 5,
                "use_joins": False,
                "use_metrics": False,
                "minimal_schema": False,
                "max_repairs": 0,
            }
        if strategy == "Hybrid_OneShot":
            return {
                "retrieval": "R3_Hybrid_Rerank_Graph",
                "top_k": 5,
                "use_joins": True,
                "use_metrics": True,
                "minimal_schema": False,
                "max_repairs": 0,
            }
        if strategy == "DataPilot_Full":
            return {
                "retrieval": "R3_Hybrid_Rerank_Graph",
                "top_k": 5,
                "use_joins": True,
                "use_metrics": True,
                "minimal_schema": False,
                "max_repairs": 3,
            }
        raise ValueError(f"Unknown strategy '{strategy}'; expected one of {AGENT_STRATEGIES}")

    def _relevant_joins(self, table_names: set[str]) -> list[JoinEdge]:
        joins = [
            j
            for j in self.index.graph.joins
            if j.left_table in table_names or j.right_table in table_names
        ]
        joins.sort(
            key=lambda e: (
                -(int(e.left_table in table_names and e.right_table in table_names)),
                -e.frequency,
                e.left_table,
                e.right_table,
            )
        )
        return joins[:12]

    def run(
        self,
        question: str,
        *,
        question_id: str = "Q-LIVE",
        strategy: str = "DataPilot_Full",
        default_limit: int | None = 200,
        on_event: EventCallback | None = None,
    ) -> tuple[AgentRunTrace, QueryExecutionResult | None]:
        """Run full agent pipeline and return (AgentRunTrace, last QueryExecutionResult)."""
        cfg = self._strategy_config(strategy)
        t0 = time.perf_counter()

        def emit(stage: str, payload: dict[str, Any]) -> None:
            if on_event is not None:
                on_event({"stage": stage, "question_id": question_id, **payload})

        # 1. Schema Retrieval & Metric Grounding
        hits = self.retriever.search(question, strategy=cfg["retrieval"], top_k=cfg["top_k"])
        selected_tables = [self.tables_by_name[h.table_name] for h in hits if h.table_name in self.tables_by_name]
        selected_names = {t.table_name for t in selected_tables}
        matched_metrics = _match_metrics(question, self.index.metrics) if cfg["use_metrics"] else []
        joins = self._relevant_joins(selected_names) if cfg["use_joins"] else []

        emit(
            "retrieve",
            {
                "strategy": strategy,
                "hits": [h.model_dump() for h in hits],
                "matched_metrics": [m.name for m in matched_metrics],
            },
        )

        # 2. Build Initial Messages
        messages: list[dict[str, str]] = [
            {"role": "system", "content": build_system_prompt(self.dialect)},
            {
                "role": "user",
                "content": build_user_prompt(
                    question,
                    selected_tables,
                    joins=joins,
                    metrics=matched_metrics,
                    minimal_schema=cfg["minimal_schema"],
                ),
            },
        ]

        steps: list[RepairStep] = []
        total_tokens = 0
        final_sql = ""
        final_ok = False
        last_exec: QueryExecutionResult | None = None
        max_attempts = 1 + int(cfg["max_repairs"])

        # 3. Draft -> AST Guard -> Readonly Execute -> Self-Repair Loop
        for attempt in range(1, max_attempts + 1):
            step_start = time.perf_counter()
            llm_resp = self.llm.complete(messages, temperature=0.0, max_tokens=1024)
            total_tokens += llm_resp.total_tokens
            sql = extract_sql_from_response(llm_resp.content)
            final_sql = sql

            emit(
                "draft",
                {
                    "attempt": attempt,
                    "sql": sql,
                    "tokens": llm_resp.total_tokens,
                    "cached": llm_resp.cached,
                },
            )

            guard: SqlGuardResult = validate_sql_ast(
                sql,
                tables=self.index.tables,
                db_path=self.db_path,
                dialect=self.dialect,
                default_limit=default_limit,
            )
            emit("guard", {"attempt": attempt, **guard.model_dump()})

            if not guard.is_safe:
                err_type = (guard.blocked_reason or "GUARD_BLOCKED").split(":", 1)[0].strip()
                err_msg = guard.blocked_reason or "Blocked by SQL AST guard"
                step_ms = (time.perf_counter() - step_start) * 1000.0
                steps.append(
                    RepairStep(
                        attempt=attempt,
                        sql=sql,
                        guard_result=guard,
                        exec_ok=False,
                        error_type=err_type,
                        error_message=err_msg,
                        row_count=0,
                        latency_ms=step_ms,
                    )
                )
                last_exec = QueryExecutionResult(
                    ok=False,
                    error_type=err_type,
                    error_message=err_msg,
                    guard_result=guard,
                    latency_ms=step_ms,
                )
                if attempt < max_attempts:
                    messages.append({"role": "assistant", "content": llm_resp.content})
                    extra_hint = ""
                    if err_type == "UNKNOWN_TABLE":
                        extra_hint = "Available tables: " + ", ".join(sorted(self.tables_by_name))
                    messages.append(
                        {
                            "role": "user",
                            "content": build_repair_prompt(sql, err_type, err_msg, extra_hint=extra_hint),
                        }
                    )
                    emit("repair", {"attempt": attempt, "reason": err_msg})
                continue

            exec_res = self.runner.execute_raw_readonly(
                guard.normalized_sql,
                timeout_ms=self.timeout_ms,
                max_rows=self.max_rows,
            ).model_copy(update={"guard_result": guard})
            last_exec = exec_res
            step_ms = (time.perf_counter() - step_start) * 1000.0

            emit(
                "execute",
                {
                    "attempt": attempt,
                    "ok": exec_res.ok,
                    "row_count": exec_res.row_count,
                    "columns": exec_res.columns,
                    "preview_rows": exec_res.rows[:10],
                    "truncated": exec_res.truncated,
                    "error_type": exec_res.error_type,
                    "error_message": exec_res.error_message,
                },
            )

            steps.append(
                RepairStep(
                    attempt=attempt,
                    sql=guard.normalized_sql,
                    guard_result=guard,
                    exec_ok=exec_res.ok,
                    error_type=exec_res.error_type,
                    error_message=exec_res.error_message,
                    row_count=exec_res.row_count,
                    latency_ms=step_ms,
                )
            )
            final_sql = guard.normalized_sql

            if exec_res.ok:
                final_ok = True
                break

            if attempt < max_attempts:
                messages.append({"role": "assistant", "content": llm_resp.content})
                messages.append(
                    {
                        "role": "user",
                        "content": build_repair_prompt(
                            guard.normalized_sql,
                            exec_res.error_type or "EXECUTION_ERROR",
                            exec_res.error_message or "Query failed",
                        ),
                    }
                )
                emit("repair", {"attempt": attempt, "reason": exec_res.error_message or ""})

        total_ms = (time.perf_counter() - t0) * 1000.0
        trace = AgentRunTrace(
            question_id=question_id,
            question=question,
            strategy_name=strategy,
            retrieved_tables=hits,
            matched_metrics=[m.name for m in matched_metrics],
            steps=steps,
            final_sql=final_sql,
            final_ok=final_ok,
            total_tokens=total_tokens,
            total_latency_ms=total_ms,
        )
        emit(
            "done",
            {
                "trace": trace.model_dump(),
                "result": last_exec.model_dump() if last_exec else None,
            },
        )
        return trace, last_exec
