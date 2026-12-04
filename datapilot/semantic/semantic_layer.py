"""Assemble the runtime semantic index using only physical metadata and curated business context."""

from collections import Counter
from pathlib import Path

from pydantic import TypeAdapter

from datapilot.schemas import MetricDef, SemanticIndex
from datapilot.semantic.metadata_extractor import extract_sqlite
from datapilot.semantic.sql_ast_lineage import extract_lineage


def build_semantic_index(database: Path, history: Path, catalog: Path) -> SemanticIndex:
    tables = extract_sqlite(database)
    names = {t.table_name for t in tables}
    metrics = TypeAdapter(list[MetricDef]).validate_json(catalog.read_bytes())
    duplicates = [key for key, count in Counter(m.metric_id for m in metrics).items() if count > 1]
    if duplicates:
        raise ValueError(f"Duplicate metric ids: {duplicates}")
    for metric in metrics:
        missing = set(metric.recommended_tables) - names
        if missing:
            raise ValueError(f"{metric.metric_id} refers to unknown tables: {sorted(missing)}")
    graph = extract_lineage(history.read_text(encoding="utf-8"), tables)
    return SemanticIndex(tables=tables, graph=graph, metrics=metrics)
