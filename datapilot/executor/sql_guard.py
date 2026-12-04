"""AST-based read-only SQL security audit, schema hallucination pre-check, LIMIT guard, and EXPLAIN verification."""

from __future__ import annotations

import difflib
import sqlite3
from contextlib import closing
from pathlib import Path

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from sqlglot.optimizer.scope import Scope, build_scope

from datapilot.schemas import SqlGuardResult, TableMeta

_FORBIDDEN_NODE_NAMES = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Alter",
    "Create",
    "Merge",
    "Command",
    "Pragma",
    "Transaction",
    "Commit",
    "Rollback",
    "Set",
    "Grant",
    "Revoke",
    "TruncateTable",
    "Attach",
    "Detach",
    "LoadData",
    "Copy",
)
_FORBIDDEN_NODE_TYPES = tuple(
    cls for name in _FORBIDDEN_NODE_NAMES if (cls := getattr(exp, name, None)) is not None
)

_FORBIDDEN_SYSTEM_TABLES = {
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "sqlite_temp_schema",
}

_FORBIDDEN_FUNCTIONS = {"load_extension"}


def _table_name(table: exp.Table) -> str:
    return ".".join(part.name for part in table.parts if part.name)


def _walk_scopes(root: Scope):
    pending = [root]
    seen: set[int] = set()
    while pending:
        scope = pending.pop()
        if id(scope) in seen:
            continue
        seen.add(id(scope))
        yield scope
        pending.extend(scope.union_scopes)
        pending.extend(scope.subquery_scopes)
        pending.extend(scope.cte_scopes)
        pending.extend(src for _, src in scope.selected_sources.values() if isinstance(src, Scope))


def _is_pure_single_row_aggregate(stmt: exp.Expression) -> bool:
    if not isinstance(stmt, exp.Select):
        return False
    if stmt.args.get("group") is not None:
        return False
    if not stmt.expressions:
        return False
    has_agg = any(e.find(exp.AggFunc) is not None for e in stmt.expressions)
    if not has_agg:
        return False
    for projection in stmt.expressions:
        # Any bare column outside an aggregate means it's not a pure scalar aggregate.
        for col in projection.find_all(exp.Column):
            if col.find_ancestor(exp.AggFunc) is None:
                return False
    return True


def _apply_limit_guard(stmt: exp.Expression, default_limit: int | None) -> exp.Expression:
    if default_limit is None or default_limit <= 0:
        return stmt
    if stmt.args.get("limit") is not None:
        return stmt
    if _is_pure_single_row_aggregate(stmt):
        return stmt
    cloned = stmt.copy()
    if isinstance(cloned, (exp.Select, exp.Union)):
        return cloned.limit(default_limit)
    return cloned


def _validate_schema_references(
    root: Scope,
    schema_map: dict[str, set[str]],
    allowed_tables: set[str] | None,
) -> tuple[list[str], list[str], str | None]:
    physical_tables: set[str] = set()
    parsed_columns: set[str] = set()
    known_tables_lower = {name.lower(): name for name in schema_map}
    allowed_lower = {t.lower() for t in allowed_tables} if allowed_tables is not None else None

    for scope in _walk_scopes(root):
        alias_to_table: dict[str, str] = {}
        has_derived_source = False
        scope_physical_tables: list[str] = []

        for alias, (_, source) in scope.selected_sources.items():
            if isinstance(source, exp.Table):
                raw_name = _table_name(source)
                if raw_name.lower() in _FORBIDDEN_SYSTEM_TABLES:
                    return sorted(physical_tables), sorted(parsed_columns), f"FORBIDDEN_SYSTEM_TABLE: {raw_name}"
                physical_tables.add(raw_name)
                scope_physical_tables.append(raw_name)
                alias_to_table[alias.lower()] = raw_name
                alias_to_table[raw_name.lower()] = raw_name
            else:
                has_derived_source = True

        # Check allowlist & table existence first
        for tbl in scope_physical_tables:
            if allowed_lower is not None and tbl.lower() not in allowed_lower:
                return sorted(physical_tables), sorted(parsed_columns), f"UNAUTHORIZED_TABLE: {tbl}"
            if schema_map and tbl.lower() not in known_tables_lower:
                hints = difflib.get_close_matches(tbl, list(schema_map.keys()), n=3, cutoff=0.4)
                hint_msg = f" (did you mean: {', '.join(hints)})" if hints else ""
                return sorted(physical_tables), sorted(parsed_columns), f"UNKNOWN_TABLE: {tbl}{hint_msg}"

        # Collect SELECT aliases and outer-scope alias map for correlated subqueries
        select_aliases: set[str] = set()
        if isinstance(scope.expression, exp.Select):
            for proj in scope.expression.expressions:
                if isinstance(proj, exp.Alias) and proj.alias:
                    select_aliases.add(proj.alias.lower())

        outer_alias_to_table: dict[str, str] = dict(alias_to_table)
        outer_has_derived = has_derived_source
        outer_tables = list(scope_physical_tables)
        parent = scope.parent
        while parent is not None:
            for alias, (_, source) in parent.selected_sources.items():
                if isinstance(source, exp.Table):
                    raw_name = _table_name(source)
                    outer_alias_to_table.setdefault(alias.lower(), raw_name)
                    outer_alias_to_table.setdefault(raw_name.lower(), raw_name)
                    outer_tables.append(raw_name)
                else:
                    outer_has_derived = True
            parent = parent.parent

        for col in scope.columns:
            col_name = col.name
            if not col_name or col_name == "*":
                continue
            tbl_qual = col.table
            if tbl_qual:
                qual_lower = tbl_qual.lower()
                if qual_lower in outer_alias_to_table:
                    real_tbl = outer_alias_to_table[qual_lower]
                    parsed_columns.add(f"{real_tbl}.{col_name}")
                    if schema_map:
                        canonical = known_tables_lower.get(real_tbl.lower())
                        if canonical is not None:
                            valid_cols = schema_map[canonical]
                            if col_name.lower() not in valid_cols:
                                hints = difflib.get_close_matches(col_name, sorted(valid_cols), n=3, cutoff=0.4)
                                hint_msg = f" (candidates: {', '.join(hints)})" if hints else ""
                                return (
                                    sorted(physical_tables),
                                    sorted(parsed_columns),
                                    f"UNKNOWN_COLUMN: {canonical}.{col_name}{hint_msg}",
                                )
                else:
                    parsed_columns.add(f"{tbl_qual}.{col_name}")
            else:
                parsed_columns.add(col_name)
                if not schema_map or outer_has_derived or not outer_tables:
                    continue
                if col_name.lower() in select_aliases:
                    continue
                union_cols: set[str] = set()
                for tbl in outer_tables:
                    canonical = known_tables_lower.get(tbl.lower())
                    if canonical is not None:
                        union_cols.update(schema_map[canonical])
                if union_cols and col_name.lower() not in union_cols:
                    hints = difflib.get_close_matches(col_name, sorted(union_cols), n=3, cutoff=0.4)
                    hint_msg = f" (candidates: {', '.join(hints)})" if hints else ""
                    return (
                        sorted(physical_tables),
                        sorted(parsed_columns),
                        f"UNKNOWN_COLUMN: {col_name}{hint_msg}",
                    )

    return sorted(physical_tables), sorted(parsed_columns), None


def _run_sqlite_explain(db_path: str | Path, sql: str) -> tuple[bool, list[str], str | None]:
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.execute("PRAGMA query_only = ON")
            rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
            plan = [str(row[-1]) for row in rows]
            return True, plan, None
    except sqlite3.Error as exc:
        return False, [], f"EXPLAIN_ERROR: {exc}"


def validate_sql_ast(
    sql: str,
    tables: list[TableMeta] | None = None,
    db_path: str | Path | None = None,
    dialect: str = "sqlite",
    default_limit: int | None = 200,
    allowed_tables: set[str] | None = None,
) -> SqlGuardResult:
    """Validate SQL safety via sqlglot AST, schema existence check, LIMIT guard, and optional EXPLAIN."""
    raw = (sql or "").strip()
    if not raw:
        return SqlGuardResult(
            is_safe=False,
            blocked_reason="EMPTY_SQL",
            parsed_tables=[],
            parsed_columns=[],
            explain_ok=False,
            explain_plan=[],
            normalized_sql="",
        )

    try:
        parsed_list = sqlglot.parse(raw, read=dialect)
    except ParseError as exc:
        return SqlGuardResult(
            is_safe=False,
            blocked_reason=f"SYNTAX_ERROR: {exc}",
            parsed_tables=[],
            parsed_columns=[],
            explain_ok=False,
            explain_plan=[],
            normalized_sql=raw,
        )

    statements = [s for s in parsed_list if s is not None and not isinstance(s, exp.Semicolon)]
    if len(statements) == 0:
        return SqlGuardResult(
            is_safe=False,
            blocked_reason="EMPTY_SQL",
            parsed_tables=[],
            parsed_columns=[],
            explain_ok=False,
            explain_plan=[],
            normalized_sql="",
        )
    if len(statements) > 1:
        return SqlGuardResult(
            is_safe=False,
            blocked_reason=f"MULTI_STATEMENT_BLOCKED: detected {len(statements)} statements",
            parsed_tables=[],
            parsed_columns=[],
            explain_ok=False,
            explain_plan=[],
            normalized_sql=raw,
        )

    stmt = statements[0]
    if not isinstance(stmt, (exp.Select, exp.Union)):
        return SqlGuardResult(
            is_safe=False,
            blocked_reason=f"NON_READONLY_STATEMENT: {type(stmt).__name__} is not allowed",
            parsed_tables=[],
            parsed_columns=[],
            explain_ok=False,
            explain_plan=[],
            normalized_sql=stmt.sql(dialect=dialect),
        )

    # Walk full AST to block any write/DDL/admin sub-nodes, SELECT INTO, or dangerous functions.
    for node in stmt.walk():
        if isinstance(node, _FORBIDDEN_NODE_TYPES):
            return SqlGuardResult(
                is_safe=False,
                blocked_reason=f"FORBIDDEN_AST_NODE: {type(node).__name__}",
                parsed_tables=[],
                parsed_columns=[],
                explain_ok=False,
                explain_plan=[],
                normalized_sql=stmt.sql(dialect=dialect),
            )
        if isinstance(node, exp.Into):
            return SqlGuardResult(
                is_safe=False,
                blocked_reason="FORBIDDEN_AST_NODE: SELECT INTO is not allowed",
                parsed_tables=[],
                parsed_columns=[],
                explain_ok=False,
                explain_plan=[],
                normalized_sql=stmt.sql(dialect=dialect),
            )
        if isinstance(node, exp.Anonymous) and node.name.lower() in _FORBIDDEN_FUNCTIONS:
            return SqlGuardResult(
                is_safe=False,
                blocked_reason=f"FORBIDDEN_FUNCTION: {node.name}",
                parsed_tables=[],
                parsed_columns=[],
                explain_ok=False,
                explain_plan=[],
                normalized_sql=stmt.sql(dialect=dialect),
            )
        if isinstance(node, exp.Func) and node.sql_name().lower() in _FORBIDDEN_FUNCTIONS:
            return SqlGuardResult(
                is_safe=False,
                blocked_reason=f"FORBIDDEN_FUNCTION: {node.sql_name()}",
                parsed_tables=[],
                parsed_columns=[],
                explain_ok=False,
                explain_plan=[],
                normalized_sql=stmt.sql(dialect=dialect),
            )

    root_scope = build_scope(stmt)
    schema_map = {
        t.table_name: {c.name.lower() for c in t.columns}
        for t in (tables or [])
    }

    parsed_tables: list[str] = []
    parsed_columns: list[str] = []
    if root_scope is not None:
        parsed_tables, parsed_columns, schema_err = _validate_schema_references(
            root_scope, schema_map, allowed_tables
        )
        if schema_err is not None:
            return SqlGuardResult(
                is_safe=False,
                blocked_reason=schema_err,
                parsed_tables=parsed_tables,
                parsed_columns=parsed_columns,
                explain_ok=False,
                explain_plan=[],
                normalized_sql=stmt.sql(dialect=dialect),
            )

    guarded_stmt = _apply_limit_guard(stmt, default_limit)
    normalized_sql = guarded_stmt.sql(dialect=dialect)

    explain_ok = False
    explain_plan: list[str] = []
    if db_path is not None:
        explain_ok, explain_plan, explain_err = _run_sqlite_explain(db_path, normalized_sql)
        if explain_err is not None:
            return SqlGuardResult(
                is_safe=False,
                blocked_reason=explain_err,
                parsed_tables=parsed_tables,
                parsed_columns=parsed_columns,
                explain_ok=False,
                explain_plan=[],
                normalized_sql=normalized_sql,
            )

    return SqlGuardResult(
        is_safe=True,
        blocked_reason=None,
        parsed_tables=parsed_tables,
        parsed_columns=parsed_columns,
        explain_ok=explain_ok,
        explain_plan=explain_plan,
        normalized_sql=normalized_sql,
    )
