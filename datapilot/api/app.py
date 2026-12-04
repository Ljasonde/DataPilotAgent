"""FastAPI backend exposing SSE streaming Data Agent, SQL AST lineage graph, and eval dashboard APIs."""

from __future__ import annotations

import json
import os
import queue
import threading
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from datapilot.agent.orchestrator import AGENT_STRATEGIES, DataPilotAgent
from datapilot.llm.base import BaseLLMClient
from datapilot.llm.mock_client import DeterministicMockLLM
from datapilot.llm.openai_client import OpenAICompatClient
from datapilot.schemas import SemanticIndex


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    strategy: str = Field(default="DataPilot_Full")


def _default_llm() -> BaseLLMClient:
    if os.environ.get("OPENAI_API_KEY") or os.environ.get("DEEPSEEK_API_KEY"):
        return OpenAICompatClient()
    return DeterministicMockLLM(simulate_first_attempt_error=True)


def create_app(
    *,
    db_path: str | Path = "data/gamedw/gamedw.sqlite",
    index_path: str | Path = "data/gamedw/semantic_index.json",
    eval_summary_path: str | Path = "outputs/smoke_agent/results_summary.json",
    llm: BaseLLMClient | None = None,
    offline_retrieval: bool = True,
) -> FastAPI:
    app = FastAPI(title="DataPilotAgent API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    idx_file = Path(index_path)
    index = SemanticIndex.model_validate_json(idx_file.read_bytes())
    active_llm = llm or _default_llm()
    agent = DataPilotAgent(db_path, index, active_llm, offline_retrieval=offline_retrieval)
    summary_file = Path(eval_summary_path)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "tables": len(index.tables),
            "lineage_edges": len(index.graph.edges),
            "join_edges": len(index.graph.joins),
            "metrics": len(index.metrics),
            "llm_is_mock": active_llm.is_mock,
        }

    @app.get("/api/lineage")
    def get_lineage() -> dict[str, Any]:
        return {
            "tables": [
                {
                    "table_name": t.table_name,
                    "layer": t.layer,
                    "domain": t.domain,
                    "comment": t.comment,
                    "row_count": t.row_count,
                    "column_count": len(t.columns),
                }
                for t in index.tables
            ],
            "edges": [e.model_dump() for e in index.graph.edges if e.upstream_col is None],
            "joins": [j.model_dump() for j in index.graph.joins],
            "metrics": [m.model_dump() for m in index.metrics],
        }

    @app.get("/api/eval/summary")
    def get_eval_summary() -> dict[str, Any]:
        if not summary_file.exists():
            raise HTTPException(status_code=404, detail=f"Evaluation summary not found: {summary_file}")
        return json.loads(summary_file.read_text(encoding="utf-8"))

    @app.post("/api/ask/stream")
    def ask_stream(req: AskRequest) -> StreamingResponse:
        if req.strategy not in AGENT_STRATEGIES:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown strategy '{req.strategy}'; expected one of {AGENT_STRATEGIES}",
            )

        ev_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def worker() -> None:
            try:
                agent.run(
                    req.question,
                    strategy=req.strategy,
                    on_event=lambda payload: ev_queue.put(payload),
                )
            except Exception as exc:  # pragma: no cover
                ev_queue.put({"stage": "error", "message": str(exc)})
            finally:
                ev_queue.put(None)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

        def event_generator():
            while True:
                item = ev_queue.get()
                if item is None:
                    break
                stage = item.get("stage", "message")
                yield f"event: {stage}\ndata: {json.dumps(item, ensure_ascii=False)}\n\n"

        return StreamingResponse(
            event_generator(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


def get_default_app() -> FastAPI:  # pragma: no cover
    return create_app(
        db_path=os.environ.get("DATAPILOT_DB", "data/gamedw/gamedw.sqlite"),
        index_path=os.environ.get("DATAPILOT_INDEX", "data/gamedw/semantic_index.json"),
        eval_summary_path=os.environ.get("DATAPILOT_SUMMARY", "outputs/smoke_agent/results_summary.json"),
    )
