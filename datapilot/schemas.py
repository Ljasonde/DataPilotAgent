from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ColumnMeta(Contract):
    name: str
    dtype: str
    comment: str = ""
    is_pk: bool = False
    fk_target: str | None = None
    sample_values: list[Any] = Field(default_factory=list)


class TableMeta(Contract):
    table_name: str
    layer: Literal["ods", "dwd", "dws", "ads", "external"]
    domain: str
    comment: str
    columns: list[ColumnMeta]
    row_count: int = Field(ge=0)
    ddl: str = ""


class JoinEdge(Contract):
    left_table: str
    left_col: str
    right_table: str
    right_col: str
    frequency: int = Field(gt=0)


class LineageEdge(Contract):
    upstream_table: str
    downstream_table: str
    upstream_col: str | None = None
    downstream_col: str | None = None
    source_query_id: str


class LineageGraph(Contract):
    edges: list[LineageEdge]
    joins: list[JoinEdge]


class MetricDef(Contract):
    metric_id: str
    name: str
    aliases: list[str]
    formula_desc: str
    recommended_tables: list[str]
    caveats: list[str]


class SemanticIndex(Contract):
    tables: list[TableMeta]
    graph: LineageGraph
    metrics: list[MetricDef]


class RetrievalHit(Contract):
    table_name: str
    bm25_score: float = 0
    dense_score: float = 0
    rrf_score: float = 0
    rerank_score: float = 0
    added_by_graph: bool = False
    final_score: float = 0


class SqlGuardResult(Contract):
    is_safe: bool
    blocked_reason: str | None = None
    parsed_tables: list[str]
    parsed_columns: list[str]
    explain_ok: bool
    explain_plan: list[str]
    normalized_sql: str


class RepairStep(Contract):
    attempt: int = Field(ge=1)
    sql: str
    guard_result: SqlGuardResult
    exec_ok: bool
    error_type: str | None = None
    error_message: str | None = None
    row_count: int = Field(ge=0)
    latency_ms: float = Field(ge=0)


class AgentRunTrace(Contract):
    question_id: str
    question: str
    strategy_name: str
    retrieved_tables: list[RetrievalHit]
    matched_metrics: list[str]
    steps: list[RepairStep]
    final_sql: str
    final_ok: bool
    total_tokens: int = Field(ge=0)
    total_latency_ms: float = Field(ge=0)


class BenchmarkQuestion(Contract):
    question_id: str
    db_id: str
    question: str
    gold_tables: list[str] = Field(min_length=1)
    gold_sql: str
    difficulty: str
    tags: list[str] = Field(min_length=1)


class EvalResult(Contract):
    question_id: str
    strategy_name: str
    strict_ex: bool
    relaxed_ex: bool
    is_mock: bool
