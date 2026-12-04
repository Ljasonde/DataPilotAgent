export interface TableSummary {
  table_name: string;
  layer: "ods" | "dwd" | "dws" | "ads" | "external";
  domain: string;
  comment: string;
  row_count: number;
  column_count: number;
}

export interface LineageEdge {
  upstream_table: string;
  downstream_table: string;
  source_query_id: string;
}

export interface JoinEdge {
  left_table: string;
  left_col: string;
  right_table: string;
  right_col: string;
  frequency: number;
}

export interface MetricDef {
  metric_id: string;
  name: string;
  aliases: string[];
  formula_desc: string;
  recommended_tables: string[];
  caveats: string[];
}

export interface LineageData {
  tables: TableSummary[];
  edges: LineageEdge[];
  joins: JoinEdge[];
  metrics: MetricDef[];
}

export interface RetrievalHit {
  table_name: string;
  bm25_score: number;
  dense_score: number;
  rrf_score: number;
  rerank_score: number;
  added_by_graph: boolean;
  final_score: number;
}

export interface SqlGuardResult {
  is_safe: boolean;
  blocked_reason: string | null;
  parsed_tables: string[];
  parsed_columns: string[];
  explain_ok: boolean;
  explain_plan: string[];
  normalized_sql: string;
}

export interface RepairStep {
  attempt: number;
  sql: string;
  guard_result: SqlGuardResult;
  exec_ok: boolean;
  error_type: string | null;
  error_message: string | null;
  row_count: number;
  latency_ms: number;
}

export interface AgentRunTrace {
  question_id: string;
  question: string;
  strategy_name: string;
  retrieved_tables: RetrievalHit[];
  matched_metrics: string[];
  steps: RepairStep[];
  final_sql: string;
  final_ok: boolean;
  total_tokens: number;
  total_latency_ms: number;
}

export interface ExportedTraceRecord {
  is_mock: boolean;
  question: {
    question_id: string;
    question: string;
    difficulty: string;
    gold_tables: string[];
    gold_sql: string;
  };
  trace: AgentRunTrace;
  equiv: {
    strict_ex: boolean;
    relaxed_ex: boolean;
    pred_ok: boolean;
    reason: string;
  };
}

export interface StrategyMetric {
  total: number;
  strict_ex: number;
  relaxed_ex: number;
  exec_valid_rate: number;
  first_pass_valid_rate: number;
  self_repair_lift: number;
  repaired_count: number;
  context_table_recall: number;
  context_full_table_hit: number;
  avg_attempts: number;
  avg_tokens: number;
  p50_latency_ms: number;
  p95_latency_ms: number;
}

export interface EvalSummary {
  mode: string;
  is_mock: boolean;
  question_count: number;
  strategies: Record<string, StrategyMetric>;
  primary_badcases: {
    strategy_name: string;
    total_questions: number;
    passed_strict: number;
    failed_count: number;
    category_counts: Record<string, number>;
  };
}
