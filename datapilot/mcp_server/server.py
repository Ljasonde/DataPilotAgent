"""Standard Model Context Protocol (MCP) server exposing 5 DataPilot warehouse tools."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from datapilot.executor.readonly_runner import ReadonlySqlRunner
from datapilot.executor.sql_guard import validate_sql_ast
from datapilot.retrieval.hybrid_retriever import STRATEGIES, HybridRetriever
from datapilot.schemas import SemanticIndex

try:
    from mcp.server.mcpserver import MCPServer as _MCPServerBase
except ImportError:  # pragma: no cover - compatibility fallback for mcp v1.x
    from mcp.server.fastmcp import FastMCP as _MCPServerBase  # type: ignore[no-redef]


class DataPilotToolset:
    """Backing implementation for the 5 MCP Data Agent tools."""

    def __init__(
        self,
        db_path: str | Path,
        index: SemanticIndex,
        *,
        offline: bool = False,
        dialect: str = "sqlite",
    ) -> None:
        self.db_path = Path(db_path).resolve()
        self.index = index
        self.dialect = dialect
        self.tables_by_name = {t.table_name: t for t in index.tables}
        self.retriever = HybridRetriever(index, offline=offline)
        self.runner = ReadonlySqlRunner(self.db_path, tables=index.tables, dialect=dialect)

    def search_tables(
        self,
        query: str,
        top_k: int = 5,
        strategy: str = STRATEGIES[-1],
    ) -> dict[str, Any]:
        """Search relevant warehouse tables via hybrid BM25+Dense+RRF+Rerank+Graph expansion."""
        if strategy not in STRATEGIES:
            raise ValueError(f"Unknown strategy '{strategy}'; expected one of {STRATEGIES}")
        hits = self.retriever.search(query, strategy=strategy, top_k=top_k)
        results = []
        for h in hits:
            meta = self.tables_by_name.get(h.table_name)
            results.append(
                {
                    **h.model_dump(),
                    "layer": meta.layer if meta else "external",
                    "domain": meta.domain if meta else "",
                    "comment": meta.comment if meta else "",
                }
            )
        return {
            "query": query,
            "strategy": strategy,
            "count": len(results),
            "hits": results,
        }

    def get_table_schema(self, table_names: list[str]) -> dict[str, Any]:
        """Return DDL, annotated columns with masked samples, row counts, and known Join hints."""
        found: list[dict[str, Any]] = []
        missing: list[str] = []
        requested = set(table_names)

        for name in table_names:
            meta = self.tables_by_name.get(name)
            if meta is None:
                missing.append(name)
                continue
            found.append(meta.model_dump())

        joins = [
            edge.model_dump()
            for edge in self.index.graph.joins
            if edge.left_table in requested or edge.right_table in requested
        ]
        # Prioritize joins where both endpoints are in the requested table set.
        joins.sort(
            key=lambda e: (
                -(int(e["left_table"] in requested and e["right_table"] in requested)),
                -e["frequency"],
                e["left_table"],
                e["right_table"],
            )
        )
        return {
            "tables": found,
            "missing_tables": missing,
            "recommended_joins": joins[:20],
        }

    def get_lineage_and_metrics(self, entity: str) -> dict[str, Any]:
        """Query upstream/downstream table & column lineage and matching business metric caveats."""
        needle = entity.strip().lower()
        upstream = []
        downstream = []
        for edge in self.index.graph.edges:
            if edge.downstream_table.lower() == needle or (
                edge.downstream_col and f"{edge.downstream_table}.{edge.downstream_col}".lower() == needle
            ):
                upstream.append(edge.model_dump())
            if edge.upstream_table.lower() == needle or (
                edge.upstream_col and f"{edge.upstream_table}.{edge.upstream_col}".lower() == needle
            ):
                downstream.append(edge.model_dump())

        matched_metrics = []
        for metric in self.index.metrics:
            haystack = [
                metric.metric_id,
                metric.name,
                *metric.aliases,
                *metric.recommended_tables,
            ]
            if any(needle in term.lower() or term.lower() in needle for term in haystack if term):
                matched_metrics.append(metric.model_dump())

        return {
            "entity": entity,
            "upstream_lineage": upstream,
            "downstream_lineage": downstream,
            "metrics": matched_metrics,
        }

    def validate_sql_ast(
        self,
        sql: str,
        dialect: str | None = None,
        default_limit: int = 200,
    ) -> dict[str, Any]:
        """Audit SQL via sqlglot AST (read-only allowlist, schema existence, LIMIT guard, EXPLAIN)."""
        result = validate_sql_ast(
            sql,
            tables=self.index.tables,
            db_path=self.db_path,
            dialect=dialect or self.dialect,
            default_limit=default_limit,
        )
        return result.model_dump()

    def execute_readonly_sql(
        self,
        sql: str,
        timeout_ms: int = 5000,
        max_rows: int = 200,
    ) -> dict[str, Any]:
        """Validate via AST guard and execute safely in a read-only SQLite sandbox."""
        result = self.runner.execute_guarded(
            sql,
            timeout_ms=timeout_ms,
            max_rows=max_rows,
        )
        return result.model_dump()


def create_mcp_server(
    db_path: str | Path,
    semantic_index_path: str | Path,
    *,
    offline: bool = False,
    dialect: str = "sqlite",
    name: str = "datapilot-mcp",
):
    """Instantiate a standard MCP server with all 5 DataPilot warehouse tools registered."""
    index = SemanticIndex.model_validate_json(Path(semantic_index_path).read_bytes())
    toolset = DataPilotToolset(db_path=db_path, index=index, offline=offline, dialect=dialect)
    server = _MCPServerBase(
        name,
        instructions=(
            "DataPilot warehouse Data Agent MCP server. Use search_tables -> get_table_schema -> "
            "get_lineage_and_metrics -> validate_sql_ast -> execute_readonly_sql."
        ),
    )

    @server.tool(name="search_tables", description="Hybrid BM25+Dense+Rerank+Join-Graph warehouse table search.")
    def search_tables(query: str, top_k: int = 5, strategy: str = STRATEGIES[-1]) -> dict[str, Any]:
        return toolset.search_tables(query=query, top_k=top_k, strategy=strategy)

    @server.tool(name="get_table_schema", description="Inspect DDL, annotated columns, masked samples, and join hints.")
    def get_table_schema(table_names: list[str]) -> dict[str, Any]:
        return toolset.get_table_schema(table_names=table_names)

    @server.tool(name="get_lineage_and_metrics", description="Query table/column lineage DAG and metric caveats.")
    def get_lineage_and_metrics(entity: str) -> dict[str, Any]:
        return toolset.get_lineage_and_metrics(entity=entity)

    @server.tool(name="validate_sql_ast", description="Run sqlglot AST read-only security check and EXPLAIN verification.")
    def validate_sql_ast_tool(sql: str, dialect: str = "sqlite", default_limit: int = 200) -> dict[str, Any]:
        return toolset.validate_sql_ast(sql=sql, dialect=dialect, default_limit=default_limit)

    @server.tool(name="execute_readonly_sql", description="Execute AST-vetted SQL safely in a read-only sandbox.")
    def execute_readonly_sql(sql: str, timeout_ms: int = 5000, max_rows: int = 200) -> dict[str, Any]:
        return toolset.execute_readonly_sql(sql=sql, timeout_ms=timeout_ms, max_rows=max_rows)

    return server, toolset


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Run DataPilot MCP Server")
    parser.add_argument("--db", default="data/gamedw/gamedw.sqlite")
    parser.add_argument("--index", default="data/gamedw/semantic_index.json")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--transport", choices=["stdio", "sse", "streamable-http"], default="stdio")
    args = parser.parse_args()

    server, _ = create_mcp_server(args.db, args.index, offline=args.offline)
    server.run(transport=args.transport)


if __name__ == "__main__":  # pragma: no cover
    main()
