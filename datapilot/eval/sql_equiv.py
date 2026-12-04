"""Execution-based SQL result set equivalence judge (row/column order, NULL, float tolerance)."""

from __future__ import annotations

import itertools
import math
from collections import Counter
from decimal import Decimal
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError
from pydantic import Field

from datapilot.executor.readonly_runner import ReadonlySqlRunner
from datapilot.schemas import Contract


class SqlEquivResult(Contract):
    strict_ex: bool
    relaxed_ex: bool
    gold_ok: bool
    pred_ok: bool
    order_sensitive: bool
    gold_row_count: int = Field(ge=0)
    pred_row_count: int = Field(ge=0)
    reason: str = ""


def has_explicit_order_by(sql: str, dialect: str = "sqlite") -> bool:
    """Return True if the outermost SELECT/UNION specifies an ORDER BY clause."""
    try:
        stmt = sqlglot.parse_one(sql, read=dialect)
    except ParseError:
        return False
    if isinstance(stmt, (exp.Select, exp.Union)):
        return stmt.args.get("order") is not None
    return False


def _canonical_cell(val: Any, float_decimals: int = 4) -> tuple[str, Any]:
    if val is None:
        return ("null", None)
    if isinstance(val, bool):
        return ("num", float(int(val)))
    if isinstance(val, (int, float, Decimal)):
        f = float(val)
        if math.isnan(f):
            return ("nan", "nan")
        if math.isinf(f):
            return ("inf", 1 if f > 0 else -1)
        rounded = round(f, float_decimals)
        if rounded == 0.0:
            rounded = 0.0  # normalize -0.0
        return ("num", rounded)
    return ("str", str(val))


def _cell_sort_key(val: Any) -> tuple[int, Any]:
    if val is None:
        return (0, "")
    if isinstance(val, bool):
        return (1, float(int(val)))
    if isinstance(val, (int, float, Decimal)):
        f = float(val)
        if math.isnan(f):
            return (3, "")
        return (1, f)
    return (2, str(val))


def _cells_equal(a: Any, b: Any, abs_tol: float, rel_tol: float) -> bool:
    if a is None or b is None:
        return a is None and b is None
    a_num = isinstance(a, (bool, int, float, Decimal))
    b_num = isinstance(b, (bool, int, float, Decimal))
    if a_num and b_num:
        fa = float(int(a)) if isinstance(a, bool) else float(a)
        fb = float(int(b)) if isinstance(b, bool) else float(b)
        if math.isnan(fa) and math.isnan(fb):
            return True
        if math.isinf(fa) or math.isinf(fb):
            return fa == fb
        return math.isclose(fa, fb, rel_tol=rel_tol, abs_tol=abs_tol)
    if a_num != b_num:
        return False
    return str(a) == str(b)


def _rows_match_ordered(
    gold_rows: list[tuple[Any, ...]],
    pred_rows: list[tuple[Any, ...]],
    abs_tol: float,
    rel_tol: float,
) -> bool:
    if len(gold_rows) != len(pred_rows):
        return False
    for gr, pr in zip(gold_rows, pred_rows, strict=True):
        if len(gr) != len(pr):
            return False
        if not all(_cells_equal(gc, pc, abs_tol, rel_tol) for gc, pc in zip(gr, pr, strict=True)):
            return False
    return True


def _rows_match_unordered(
    gold_rows: list[tuple[Any, ...]],
    pred_rows: list[tuple[Any, ...]],
    abs_tol: float,
    rel_tol: float,
) -> bool:
    if len(gold_rows) != len(pred_rows):
        return False
    # Fast path: canonical rounded multiset equality.
    g_counter = Counter(tuple(_canonical_cell(c) for c in r) for r in gold_rows)
    p_counter = Counter(tuple(_canonical_cell(c) for c in r) for r in pred_rows)
    if g_counter == p_counter:
        return True
    # Boundary-safe fallback: sort both row lists canonically and compare with float tolerance.
    g_sorted = sorted(gold_rows, key=lambda r: tuple(_cell_sort_key(c) for c in r))
    p_sorted = sorted(pred_rows, key=lambda r: tuple(_cell_sort_key(c) for c in r))
    return _rows_match_ordered(g_sorted, p_sorted, abs_tol, rel_tol)


def _rows_match(
    gold_rows: list[tuple[Any, ...]],
    pred_rows: list[tuple[Any, ...]],
    *,
    order_sensitive: bool,
    abs_tol: float,
    rel_tol: float,
) -> bool:
    if order_sensitive:
        return _rows_match_ordered(gold_rows, pred_rows, abs_tol, rel_tol)
    return _rows_match_unordered(gold_rows, pred_rows, abs_tol, rel_tol)


def _project_rows(rows: list[tuple[Any, ...]], col_indices: tuple[int, ...]) -> list[tuple[Any, ...]]:
    return [tuple(r[i] for i in col_indices) for r in rows]


def _column_bag_matches(
    gold_col: list[Any],
    pred_col: list[Any],
    *,
    order_sensitive: bool,
    abs_tol: float,
    rel_tol: float,
) -> bool:
    g = [(v,) for v in gold_col]
    p = [(v,) for v in pred_col]
    return _rows_match(g, p, order_sensitive=order_sensitive, abs_tol=abs_tol, rel_tol=rel_tol)


def _find_matching_column_mapping(
    gold_rows: list[tuple[Any, ...]],
    pred_rows: list[tuple[Any, ...]],
    n_gold_cols: int,
    n_pred_cols: int,
    *,
    order_sensitive: bool,
    abs_tol: float,
    rel_tol: float,
) -> bool:
    # Candidate pred columns for each gold column (dramatically prunes search space).
    gold_cols = [[r[c] for r in gold_rows] for c in range(n_gold_cols)]
    pred_cols = [[r[c] for r in pred_rows] for c in range(n_pred_cols)]
    candidates: list[list[int]] = []
    for gc in gold_cols:
        matches = [
            j
            for j, pc in enumerate(pred_cols)
            if _column_bag_matches(gc, pc, order_sensitive=order_sensitive, abs_tol=abs_tol, rel_tol=rel_tol)
        ]
        if not matches:
            return False
        candidates.append(matches)

    # Backtracking search over injective column mappings (caps at 256 checks for safety).
    checked = 0
    used: set[int] = set()
    chosen: list[int] = []

    def _dfs(idx: int) -> bool:
        nonlocal checked
        if idx == n_gold_cols:
            checked += 1
            projected = _project_rows(pred_rows, tuple(chosen))
            return _rows_match(
                gold_rows,
                projected,
                order_sensitive=order_sensitive,
                abs_tol=abs_tol,
                rel_tol=rel_tol,
            )
        for cand in candidates[idx]:
            if cand in used:
                continue
            if checked >= 256:
                return False
            used.add(cand)
            chosen.append(cand)
            if _dfs(idx + 1):
                return True
            chosen.pop()
            used.remove(cand)
        return False

    return _dfs(0)


def compare_result_sets(
    gold_rows: list[list[Any] | tuple[Any, ...]],
    pred_rows: list[list[Any] | tuple[Any, ...]],
    *,
    gold_col_count: int | None = None,
    pred_col_count: int | None = None,
    order_sensitive: bool = False,
    abs_tol: float = 1e-3,
    rel_tol: float = 1e-4,
) -> tuple[bool, bool, str]:
    """Compare gold and predicted result sets; returns (strict_ex, relaxed_ex, reason)."""
    g_rows = [tuple(r) for r in gold_rows]
    p_rows = [tuple(r) for r in pred_rows]

    if len(g_rows) != len(p_rows):
        return False, False, f"row_count_mismatch: gold={len(g_rows)}, pred={len(p_rows)}"

    g_ncols = len(g_rows[0]) if g_rows else (gold_col_count or 0)
    p_ncols = len(p_rows[0]) if p_rows else (pred_col_count or 0)

    if len(g_rows) == 0:
        strict = g_ncols == p_ncols
        relaxed = p_ncols >= g_ncols
        reason = "both_empty_exact" if strict else f"both_empty_col_diff: gold={g_ncols}, pred={p_ncols}"
        return strict, relaxed, reason

    if p_ncols < g_ncols:
        return False, False, f"fewer_columns: gold={g_ncols}, pred={p_ncols}"

    # 1. Exact column order check when column counts equal.
    if g_ncols == p_ncols:
        if _rows_match(g_rows, p_rows, order_sensitive=order_sensitive, abs_tol=abs_tol, rel_tol=rel_tol):
            return True, True, "exact_match"
        # Allow column reordering for strict EX (semantically identical SELECT columns).
        if g_ncols <= 5:
            for perm in itertools.permutations(range(p_ncols)):
                if perm == tuple(range(p_ncols)):
                    continue
                if _rows_match(
                    g_rows,
                    _project_rows(p_rows, perm),
                    order_sensitive=order_sensitive,
                    abs_tol=abs_tol,
                    rel_tol=rel_tol,
                ):
                    return True, True, "column_reordered_match"
        elif _find_matching_column_mapping(
            g_rows,
            p_rows,
            g_ncols,
            p_ncols,
            order_sensitive=order_sensitive,
            abs_tol=abs_tol,
            rel_tol=rel_tol,
        ):
            return True, True, "column_reordered_match"
        return False, False, "value_mismatch"

    # 2. Extra helper columns in pred: strict_ex is False, check relaxed_ex via column projection.
    if _find_matching_column_mapping(
        g_rows,
        p_rows,
        g_ncols,
        p_ncols,
        order_sensitive=order_sensitive,
        abs_tol=abs_tol,
        rel_tol=rel_tol,
    ):
        return False, True, f"relaxed_extra_columns: gold={g_ncols}, pred={p_ncols}"
    return False, False, "value_mismatch_with_extra_columns"


def evaluate_sql_equivalence(
    runner: ReadonlySqlRunner,
    gold_sql: str,
    pred_sql: str,
    *,
    dialect: str = "sqlite",
    timeout_ms: int = 5000,
    max_rows: int = 10000,
    abs_tol: float = 1e-3,
    rel_tol: float = 1e-4,
) -> SqlEquivResult:
    """Execute both gold_sql and pred_sql in read-only sandbox and compute strict/relaxed EX."""
    order_sensitive = has_explicit_order_by(gold_sql, dialect=dialect)

    gold_res = runner.execute_raw_readonly(gold_sql, timeout_ms=timeout_ms, max_rows=max_rows)
    if not gold_res.ok:
        return SqlEquivResult(
            strict_ex=False,
            relaxed_ex=False,
            gold_ok=False,
            pred_ok=False,
            order_sensitive=order_sensitive,
            gold_row_count=0,
            pred_row_count=0,
            reason=f"gold_exec_failed: {gold_res.error_message}",
        )

    pred_res = runner.execute_guarded(
        pred_sql,
        timeout_ms=timeout_ms,
        max_rows=max_rows,
        default_limit=max_rows,
    )
    if not pred_res.ok:
        return SqlEquivResult(
            strict_ex=False,
            relaxed_ex=False,
            gold_ok=True,
            pred_ok=False,
            order_sensitive=order_sensitive,
            gold_row_count=gold_res.row_count,
            pred_row_count=0,
            reason=f"pred_exec_failed: {pred_res.error_type}: {pred_res.error_message}",
        )

    strict_ex, relaxed_ex, reason = compare_result_sets(
        gold_res.rows,
        pred_res.rows,
        gold_col_count=len(gold_res.columns),
        pred_col_count=len(pred_res.columns),
        order_sensitive=order_sensitive,
        abs_tol=abs_tol,
        rel_tol=rel_tol,
    )
    return SqlEquivResult(
        strict_ex=strict_ex,
        relaxed_ex=relaxed_ex,
        gold_ok=True,
        pred_ok=True,
        order_sensitive=order_sensitive,
        gold_row_count=gold_res.row_count,
        pred_row_count=pred_res.row_count,
        reason=reason,
    )
