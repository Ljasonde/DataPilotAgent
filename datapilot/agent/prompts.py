"""Prompt builders and robust SQL extractor for warehouse Text-to-SQL and self-repair."""

from __future__ import annotations

import re

from datapilot.schemas import JoinEdge, MetricDef, TableMeta

_FENCED_SQL_RE = re.compile(r"```(?:sql|sqlite)?\s*(.*?)```", re.I | re.S)
_BARE_SQL_RE = re.compile(r"\b(?:WITH|SELECT)\b.*", re.I | re.S)


def build_system_prompt(dialect: str = "sqlite") -> str:
    return (
        f"You are DataPilot, a senior data warehouse Text-to-SQL engineer writing strictly read-only {dialect} SQL.\n"
        "Rules:\n"
        "1. Output ONLY one executable read-only SELECT / WITH CTE query wrapped in a ```sql ... ``` code block.\n"
        "2. Use ONLY exact table names and column names from the provided schema.\n"
        "3. Strictly follow any provided business metric definitions and caveats (e.g., refund exclusion, mature cohort IS NOT NULL, DISTINCT deduplication).\n"
        "4. Prefer explicit JOIN conditions from the recommended Join Graph; use 1.0 * numerator / NULLIF(denominator, 0) for ratios.\n"
        "5. Never emit DDL, DML, PRAGMA, ATTACH, or multiple SQL statements."
    )


def build_user_prompt(
    question: str,
    tables: list[TableMeta],
    joins: list[JoinEdge] | None = None,
    metrics: list[MetricDef] | None = None,
    *,
    minimal_schema: bool = False,
) -> str:
    lines = ["## Candidate Warehouse Tables", ""]
    for t in tables:
        header = f"### {t.table_name} ({t.layer} | {t.domain})"
        if t.comment:
            header += f" — {t.comment}"
        lines.append(header)
        for col in t.columns:
            parts = [f"- {col.name} ({col.dtype or 'TEXT'})"]
            if col.comment:
                parts.append(col.comment)
            if not minimal_schema:
                if col.fk_target:
                    parts.append(f"FK->{col.fk_target}")
                if col.sample_values:
                    preview = ", ".join(repr(v) for v in col.sample_values[:3])
                    parts.append(f"samples=[{preview}]")
            lines.append("  " + " | ".join(parts))
        lines.append("")

    if joins and not minimal_schema:
        lines.append("## Recommended Join Paths (from SQL AST Lineage)")
        for j in joins[:12]:
            lines.append(
                f"- {j.left_table}.{j.left_col} = {j.right_table}.{j.right_col} (freq={j.frequency})"
            )
        lines.append("")

    if metrics and not minimal_schema:
        lines.append("## Matched Business Metric Definitions & Caveats")
        for m in metrics:
            lines.append(f"- **{m.name}** ({', '.join(m.aliases)}): {m.formula_desc}")
            if m.recommended_tables:
                lines.append(f"  Recommended tables: {', '.join(m.recommended_tables)}")
            for caveat in m.caveats:
                lines.append(f"  Caveat: {caveat}")
        lines.append("")

    lines.extend(
        [
            "## User Question",
            question,
            "",
            "Return the single read-only SQLite query inside ```sql ... ```:",
        ]
    )
    return "\n".join(lines)


def build_repair_prompt(
    previous_sql: str,
    error_type: str,
    error_message: str,
    extra_hint: str = "",
) -> str:
    lines = [
        "[REPAIR_FEEDBACK]",
        f"Previous SQL failed with `{error_type}`:",
        f"Error detail: {error_message}",
        "",
        "Previous SQL:",
        f"```sql\n{previous_sql}\n```",
    ]
    if extra_hint:
        lines.extend(["", "Additional schema/lineage hint:", extra_hint])
    lines.extend(
        [
            "",
            "Fix the SQL using ONLY valid tables/columns from the schema above and return one read-only SQLite query in ```sql ... ```.",
        ]
    )
    return "\n".join(lines)


def extract_sql_from_response(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    match = _FENCED_SQL_RE.search(raw)
    if match:
        return match.group(1).strip().rstrip(";")
    bare = _BARE_SQL_RE.search(raw)
    if bare:
        return bare.group(0).strip().rstrip(";")
    return raw.rstrip(";")
