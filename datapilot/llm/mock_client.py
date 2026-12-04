"""Deterministic offline Mock LLM client for CI and self-repair loop verification."""

from __future__ import annotations

import re

from .base import BaseLLMClient, LLMResponse

_TABLE_HEADER_RE = re.compile(r"^###\s+([a-zA-Z_][a-zA-Z0-9_]*)", re.M)
_COLUMN_RE = re.compile(r"^\s*-\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(", re.M)


def _extract_tables_and_columns(prompt: str) -> list[tuple[str, list[str]]]:
    sections = list(_TABLE_HEADER_RE.finditer(prompt))
    parsed: list[tuple[str, list[str]]] = []
    for idx, match in enumerate(sections):
        start = match.end()
        end = sections[idx + 1].start() if idx + 1 < len(sections) else len(prompt)
        body = prompt[start:end]
        cols = _COLUMN_RE.findall(body)
        parsed.append((match.group(1), cols))
    return parsed


class DeterministicMockLLM(BaseLLMClient):
    """Deterministic offline LLM that exercises schema grounding and self-repair without touching any ground truth."""

    is_mock: bool = True

    def __init__(
        self,
        *,
        scripted_responses: list[str] | None = None,
        simulate_first_attempt_error: bool = True,
    ) -> None:
        self.scripted_responses = list(scripted_responses) if scripted_responses is not None else None
        self.simulate_first_attempt_error = simulate_first_attempt_error
        self.call_count = 0

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> LLMResponse:
        self.call_count += 1
        if self.scripted_responses is not None:
            idx = min(self.call_count - 1, len(self.scripted_responses) - 1)
            content = self.scripted_responses[idx]
        else:
            content = self._synthesize_from_context(messages)

        p_tok = sum(len(m.get("content", "")) // 4 for m in messages)
        c_tok = max(12, len(content) // 4)
        return LLMResponse(
            content=content,
            model="mock-deterministic-v1",
            prompt_tokens=p_tok,
            completion_tokens=c_tok,
            total_tokens=p_tok + c_tok,
            cost_usd=0.0,
            cached=False,
            latency_ms=1.5,
        )

    def _synthesize_from_context(self, messages: list[dict[str, str]]) -> str:
        full_prompt = "\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
        tables = _extract_tables_and_columns(full_prompt)
        if not tables:
            return "```sql\nSELECT 1 AS ok\n```"

        table_name, cols = tables[0]
        is_repair_turn = any("[REPAIR_FEEDBACK]" in m.get("content", "") for m in messages)

        # On first turn, deterministically inject a column hallucination on half of questions
        # to exercise AST guard interception + multi-turn self-repair.
        if self.simulate_first_attempt_error and not is_repair_turn and (len(full_prompt) % 2 == 0):
            return f"```sql\nSELECT nonexistent_metric_col, COUNT(*) FROM {table_name} GROUP BY nonexistent_metric_col\n```"

        if cols:
            group_col = cols[0]
            sql = f"SELECT {group_col}, COUNT(*) AS cnt FROM {table_name} GROUP BY {group_col} LIMIT 20"
        else:
            sql = f"SELECT COUNT(*) AS cnt FROM {table_name}"
        return f"```sql\n{sql}\n```"
