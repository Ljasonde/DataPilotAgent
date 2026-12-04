"""Evaluation against held-out reference data."""

from .badcase_analyzer import (
    ALL_BADCASE_CATEGORIES,
    BadcaseItem,
    BadcaseSummary,
    analyze_badcases,
    classify_badcase,
    render_badcase_markdown,
)
from .retrieval_metrics import macro_average, retrieval_metrics
from .sql_equiv import SqlEquivResult, compare_result_sets, evaluate_sql_equivalence, has_explicit_order_by

__all__ = [
    "ALL_BADCASE_CATEGORIES",
    "BadcaseItem",
    "BadcaseSummary",
    "SqlEquivResult",
    "analyze_badcases",
    "classify_badcase",
    "compare_result_sets",
    "evaluate_sql_equivalence",
    "has_explicit_order_by",
    "macro_average",
    "render_badcase_markdown",
    "retrieval_metrics",
]
