"""Automatic 6-category Badcase attribution and Markdown report generator."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Literal

from pydantic import Field

from datapilot.schemas import AgentRunTrace, BenchmarkQuestion, Contract

from .sql_equiv import SqlEquivResult

BadcaseCategory = Literal[
    "RETRIEVAL_MISS",
    "SCHEMA_HALLUCINATION",
    "SYNTAX_OR_DIALECT_ERROR",
    "METRIC_CAVEAT_MISS",
    "EMPTY_OR_TIMEOUT",
    "LOGIC_MISMATCH",
]

ALL_BADCASE_CATEGORIES: tuple[BadcaseCategory, ...] = (
    "RETRIEVAL_MISS",
    "SCHEMA_HALLUCINATION",
    "SYNTAX_OR_DIALECT_ERROR",
    "METRIC_CAVEAT_MISS",
    "EMPTY_OR_TIMEOUT",
    "LOGIC_MISMATCH",
)

_CATEGORY_LABELS: dict[BadcaseCategory, str] = {
    "RETRIEVAL_MISS": "检索漏表 (Retrieval Miss)",
    "SCHEMA_HALLUCINATION": "表/字段幻觉 (Schema Hallucination)",
    "SYNTAX_OR_DIALECT_ERROR": "语法/方言或安全拦截 (Syntax/Guard Error)",
    "METRIC_CAVEAT_MISS": "业务口径陷阱遗漏 (Metric Caveat Miss)",
    "EMPTY_OR_TIMEOUT": "空结果或超时 (Empty / Timeout)",
    "LOGIC_MISMATCH": "关联/窗口/逻辑偏差 (Logic Mismatch)",
}


class BadcaseItem(Contract):
    question_id: str
    difficulty: str
    category: BadcaseCategory
    question: str
    missing_tables: list[str] = Field(default_factory=list)
    final_sql: str = ""
    detail: str = ""


class BadcaseSummary(Contract):
    strategy_name: str
    total_questions: int = Field(ge=0)
    passed_strict: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    category_counts: dict[str, int]
    category_ratios: dict[str, float]
    by_difficulty: dict[str, dict[str, int]]
    items: list[BadcaseItem] = Field(default_factory=list)


def classify_badcase(
    question: BenchmarkQuestion,
    trace: AgentRunTrace,
    equiv: SqlEquivResult,
) -> BadcaseItem:
    """Classify a single failed evaluation case into one of 6 root-cause categories."""
    retrieved = {h.table_name.lower() for h in trace.retrieved_tables}
    missing_tables = sorted(t for t in question.gold_tables if t.lower() not in retrieved)

    last_step = trace.steps[-1] if trace.steps else None
    last_err_type = (last_step.error_type or "").upper() if last_step else ""
    last_err_msg = (last_step.error_message or "") if last_step else ""
    all_err_text = " ".join(
        f"{s.error_type or ''} {s.error_message or ''} {s.guard_result.blocked_reason or ''}"
        for s in trace.steps
    ).lower()

    if missing_tables:
        return BadcaseItem(
            question_id=question.question_id,
            difficulty=question.difficulty,
            category="RETRIEVAL_MISS",
            question=question.question,
            missing_tables=missing_tables,
            final_sql=trace.final_sql,
            detail=f"未召回目标表: {', '.join(missing_tables)}",
        )

    if not equiv.pred_ok:
        if "timeout" in last_err_type.lower() or "timeout" in last_err_msg.lower():
            return BadcaseItem(
                question_id=question.question_id,
                difficulty=question.difficulty,
                category="EMPTY_OR_TIMEOUT",
                question=question.question,
                final_sql=trace.final_sql,
                detail=last_err_msg or equiv.reason,
            )
        if any(
            token in all_err_text
            for token in ("unknown_table", "unknown_column", "no such table", "no such column")
        ):
            return BadcaseItem(
                question_id=question.question_id,
                difficulty=question.difficulty,
                category="SCHEMA_HALLUCINATION",
                question=question.question,
                final_sql=trace.final_sql,
                detail=last_err_msg or equiv.reason,
            )
        return BadcaseItem(
            question_id=question.question_id,
            difficulty=question.difficulty,
            category="SYNTAX_OR_DIALECT_ERROR",
            question=question.question,
            final_sql=trace.final_sql,
            detail=last_err_msg or equiv.reason,
        )

    if equiv.pred_row_count == 0 and equiv.gold_row_count > 0:
        return BadcaseItem(
            question_id=question.question_id,
            difficulty=question.difficulty,
            category="EMPTY_OR_TIMEOUT",
            question=question.question,
            final_sql=trace.final_sql,
            detail=f"查询返回 0 行（真值应为 {equiv.gold_row_count} 行）",
        )

    if question.difficulty == "L4_metric_trap":
        return BadcaseItem(
            question_id=question.question_id,
            difficulty=question.difficulty,
            category="METRIC_CAVEAT_MISS",
            question=question.question,
            final_sql=trace.final_sql,
            detail=f"口径陷阱结果不匹配: {equiv.reason}",
        )

    return BadcaseItem(
        question_id=question.question_id,
        difficulty=question.difficulty,
        category="LOGIC_MISMATCH",
        question=question.question,
        final_sql=trace.final_sql,
        detail=f"SQL 可执行但结果集不一致: {equiv.reason}",
    )


def analyze_badcases(
    strategy_name: str,
    records: list[tuple[BenchmarkQuestion, AgentRunTrace, SqlEquivResult]],
) -> BadcaseSummary:
    """Aggregate root-cause counts across an evaluation run."""
    counts: Counter[str] = Counter({cat: 0 for cat in ALL_BADCASE_CATEGORIES})
    by_diff: dict[str, Counter[str]] = defaultdict(Counter)
    items: list[BadcaseItem] = []
    passed = 0

    for question, trace, equiv in records:
        if equiv.strict_ex:
            passed += 1
            continue
        item = classify_badcase(question, trace, equiv)
        items.append(item)
        counts[item.category] += 1
        by_diff[question.difficulty][item.category] += 1

    failed = len(items)
    ratios = {
        cat: round(counts[cat] / failed, 4) if failed > 0 else 0.0
        for cat in ALL_BADCASE_CATEGORIES
    }
    return BadcaseSummary(
        strategy_name=strategy_name,
        total_questions=len(records),
        passed_strict=passed,
        failed_count=failed,
        category_counts={cat: counts[cat] for cat in ALL_BADCASE_CATEGORIES},
        category_ratios=ratios,
        by_difficulty={diff: dict(c) for diff, c in sorted(by_diff.items())},
        items=items,
    )


def render_badcase_markdown(summary: BadcaseSummary, max_examples_per_category: int = 3) -> str:
    """Render a concise, readable Chinese Badcase attribution report."""
    lines = [
        f"# Badcase 自动归因报告 · `{summary.strategy_name}`",
        "",
        f"- 评测总题数：**{summary.total_questions}**",
        f"- Strict EX 通过：**{summary.passed_strict}** "
        f"({(summary.passed_strict / summary.total_questions * 100):.1f}%)" if summary.total_questions else "- Strict EX 通过：**0**",
        f"- 失败题数：**{summary.failed_count}**",
        "",
        "## 1. 错误类型分布",
        "",
        "| 错误类型 | 中文说明 | 数量 | 占失败比例 |",
        "|---|---|---:|---:|",
    ]
    for cat in ALL_BADCASE_CATEGORIES:
        cnt = summary.category_counts.get(cat, 0)
        ratio = summary.category_ratios.get(cat, 0.0) * 100.0
        lines.append(f"| `{cat}` | {_CATEGORY_LABELS[cat]} | {cnt} | {ratio:.1f}% |")

    if summary.by_difficulty:
        lines.extend(["", "## 2. 分难度错误拆解", ""])
        for diff, d_counts in summary.by_difficulty.items():
            parts = ", ".join(f"`{k}`={v}" for k, v in sorted(d_counts.items()))
            lines.append(f"- **{diff}**：{parts}")

    if summary.items:
        lines.extend(["", "## 3. 典型失败样本", ""])
        grouped: dict[str, list[BadcaseItem]] = defaultdict(list)
        for item in summary.items:
            grouped[item.category].append(item)
        for cat in ALL_BADCASE_CATEGORIES:
            samples = grouped.get(cat, [])[:max_examples_per_category]
            if not samples:
                continue
            lines.append(f"### `{cat}` · {_CATEGORY_LABELS[cat]}")
            for s in samples:
                lines.append(f"- **{s.question_id}** (`{s.difficulty}`): {s.question}")
                lines.append(f"  - 归因：{s.detail}")
                if s.final_sql:
                    compact_sql = " ".join(s.final_sql.split())
                    lines.append(f"  - 最终 SQL：`{compact_sql}`")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
