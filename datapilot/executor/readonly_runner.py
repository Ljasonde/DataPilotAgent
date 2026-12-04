"""Read-only SQLite execution sandbox with URI mode=ro, progress-handler timeout, and row capping."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from pydantic import Field

from datapilot.schemas import Contract, SqlGuardResult, TableMeta

from .sql_guard import validate_sql_ast


class QueryExecutionResult(Contract):
    ok: bool
    columns: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    row_count: int = Field(default=0, ge=0)
    truncated: bool = False
    latency_ms: float = Field(default=0.0, ge=0.0)
    error_type: str | None = None
    error_message: str | None = None
    guard_result: SqlGuardResult | None = None


class ReadonlySqlRunner:
    """Executes vetted read-only SQL queries against a SQLite database safely."""

    def __init__(
        self,
        db_path: str | Path,
        tables: list[TableMeta] | None = None,
        dialect: str = "sqlite",
    ) -> None:
        self.db_path = Path(db_path).resolve()
        if not self.db_path.exists():
            raise FileNotFoundError(f"SQLite database not found: {self.db_path}")
        self.tables = tables
        self.dialect = dialect

    def execute_raw_readonly(
        self,
        sql: str,
        *,
        timeout_ms: int = 5000,
        max_rows: int = 200,
    ) -> QueryExecutionResult:
        """Run a SQL query in strict SQLite read-only mode with timeout and row truncation."""
        if timeout_ms <= 0:
            raise ValueError("timeout_ms must be positive")
        if max_rows <= 0:
            raise ValueError("max_rows must be positive")

        uri = self.db_path.as_uri() + "?mode=ro"
        start = time.perf_counter()
        deadline = start + timeout_ms / 1000.0
        timed_out = False

        def _progress() -> int:
            nonlocal timed_out
            if time.perf_counter() > deadline:
                timed_out = True
                return 1
            return 0

        try:
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                conn.execute("PRAGMA query_only = ON")
                conn.set_progress_handler(_progress, 1000)
                cur = conn.execute(sql)
                columns = [desc[0] for desc in (cur.description or [])]
                fetched = cur.fetchmany(max_rows + 1)
                truncated = len(fetched) > max_rows
                if truncated:
                    fetched = fetched[:max_rows]
                rows = [list(r) for r in fetched]
                latency_ms = (time.perf_counter() - start) * 1000.0
                return QueryExecutionResult(
                    ok=True,
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    truncated=truncated,
                    latency_ms=latency_ms,
                )
        except sqlite3.Error as exc:
            latency_ms = (time.perf_counter() - start) * 1000.0
            if timed_out or "interrupted" in str(exc).lower():
                err_type = "TIMEOUT_ERROR"
                err_msg = f"Query exceeded timeout of {timeout_ms} ms"
            elif "readonly" in str(exc).lower() or "read-only" in str(exc).lower():
                err_type = "READONLY_VIOLATION"
                err_msg = str(exc)
            else:
                err_type = "EXECUTION_ERROR"
                err_msg = str(exc)
            return QueryExecutionResult(
                ok=False,
                latency_ms=latency_ms,
                error_type=err_type,
                error_message=err_msg,
            )

    def execute_guarded(
        self,
        sql: str,
        *,
        timeout_ms: int = 5000,
        max_rows: int = 200,
        default_limit: int | None = None,
        allowed_tables: set[str] | None = None,
    ) -> QueryExecutionResult:
        """Run AST security guard + EXPLAIN first, then execute in read-only sandbox."""
        effective_limit = max_rows if default_limit is None else default_limit
        guard = validate_sql_ast(
            sql,
            tables=self.tables,
            db_path=self.db_path,
            dialect=self.dialect,
            default_limit=effective_limit,
            allowed_tables=allowed_tables,
        )
        if not guard.is_safe:
            err_type = (guard.blocked_reason or "GUARD_BLOCKED").split(":", 1)[0].strip()
            return QueryExecutionResult(
                ok=False,
                error_type=err_type,
                error_message=guard.blocked_reason,
                guard_result=guard,
            )
        result = self.execute_raw_readonly(
            guard.normalized_sql,
            timeout_ms=timeout_ms,
            max_rows=max_rows,
        )
        return result.model_copy(update={"guard_result": guard})
