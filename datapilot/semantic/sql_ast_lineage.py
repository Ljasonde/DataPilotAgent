"""Scope-aware table dependencies, column provenance and equality-join frequencies."""

from collections import Counter

import sqlglot
from sqlglot import exp
from sqlglot.lineage import to_node
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import Scope, build_scope, find_all_in_scope

from datapilot.schemas import JoinEdge, LineageEdge, LineageGraph, TableMeta


def _name(table):
    return ".".join(part.name for part in table.parts)


def _active_scopes(root):
    pending = [root]
    seen = set()
    while pending:
        scope = pending.pop()
        if id(scope) in seen:
            continue
        seen.add(id(scope))
        yield scope
        pending.extend(scope.union_scopes)
        pending.extend(scope.subquery_scopes)
        pending.extend(source for _, source in scope.selected_sources.values() if isinstance(source, Scope))


def _physical_sources(scope):
    return {_name(source) for part in _active_scopes(scope)
            for _, source in part.selected_sources.values() if isinstance(source, exp.Table)}


def physical_tables(sql: str, dialect: str = "sqlite") -> list[str]:
    """Physical reads of a SELECT, excluding aliases, unused CTEs and write targets."""
    statement = sqlglot.parse_one(sql, read=dialect)
    scope = build_scope(statement)
    return sorted(_physical_sources(scope)) if scope else []


def _leaves(scope, column, dialect):
    node = to_node(column, scope, dialect, trim_selects=False)
    return {(_name(leaf.expression), exp.to_column(leaf.name, dialect=dialect).name)
            for leaf in node.walk() if isinstance(leaf.expression, exp.Table) and leaf.name != "*"}


def _origins(scope, column, dialect):
    current = scope
    while current:
        source = current.sources.get(column.table)
        if isinstance(source, exp.Table):
            return {(_name(source), column.name)}
        if isinstance(source, Scope):
            return _leaves(source, column.name, dialect)
        current = current.parent
    return set()


def _count_joins(scope, counts, dialect):
    for join in scope.expression.args.get("joins") or []:
        on = join.args.get("on")
        if on is None:
            continue
        for predicate in find_all_in_scope(on, exp.EQ):
            left, right = predicate.this, predicate.expression
            if not isinstance(left, exp.Column) or not isinstance(right, exp.Column) or left.table == right.table:
                continue
            # Multiple CTE paths can resolve to the same physical key.
            pairs = {tuple(sorted((a, b))) for a in _origins(scope, left, dialect)
                     for b in _origins(scope, right, dialect)}
            counts.update(pairs)


def extract_lineage(sql: str, tables: list[TableMeta] | None = None, dialect: str = "sqlite") -> LineageGraph:
    schema = {t.table_name: {c.name: c.dtype or "TEXT" for c in t.columns} for t in tables or []}
    edges = []
    counts = Counter()
    for idx, statement in enumerate(sqlglot.parse(sql, read=dialect), 1):
        if statement is None or isinstance(statement, exp.Semicolon):
            continue
        writes = isinstance(statement, (exp.Insert, exp.Create))
        query = statement.expression if writes else statement
        if not isinstance(query, exp.Query):
            continue
        if writes and statement.args.get("with_"):
            query = query.copy()
            query.set("with_", statement.args["with_"].copy())
        query = qualify(query, schema=schema, dialect=dialect, identify=False, validate_qualify_columns=False)
        root = build_scope(query)
        if root is None:
            continue
        for scope in _active_scopes(root):
            _count_joins(scope, counts, dialect)
        if not writes:
            continue
        target = statement.this
        fields = []
        if isinstance(target, exp.Schema):
            fields = [field.name for field in target.expressions]
            target = target.this
        if not isinstance(target, exp.Table):
            continue
        target_name = _name(target)
        if not fields and isinstance(statement, exp.Insert):
            fields = list(schema.get(target_name, {}))
        if not fields:
            fields = query.named_selects
        if len(fields) != len(query.selects):
            raise ValueError(f"Projection width differs from target {target_name}; supply its schema for wildcard projections")
        query_id = f"H{idx:03d}"
        for source in sorted(_physical_sources(root)):
            edges.append(LineageEdge(upstream_table=source, downstream_table=target_name, source_query_id=query_id))
        for pos, field in enumerate(fields):
            for source, origin in sorted(_leaves(root, pos, dialect)):
                edges.append(LineageEdge(upstream_table=source, downstream_table=target_name,
                                         upstream_col=origin, downstream_col=field, source_query_id=query_id))
    joins = [JoinEdge(left_table=a[0], left_col=a[1], right_table=b[0], right_col=b[1], frequency=count)
             for (a, b), count in sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))]
    return LineageGraph(edges=edges, joins=joins)
