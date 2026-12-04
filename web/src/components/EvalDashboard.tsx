import type { EvalSummary } from "../types";

export function EvalDashboard({ summary }: { summary: EvalSummary | null }) {
  if (!summary) return <div className="card">正在加载评测看板...</div>;

  return (
    <div>
      <div className="card">
        <div className="row-flex" style={{ justifyContent: "space-between" }}>
          <h2>端到端 Text-to-SQL 与自修复消融看板</h2>
          <span className={`badge ${summary.is_mock ? "badge-graph" : "badge-ok"}`}>
            {summary.is_mock ? "Offline Mock Smoke" : "Real LLM Eval"} · {summary.question_count} 题
          </span>
        </div>

        <table className="data-table">
          <thead>
            <tr>
              <th>策略</th>
              <th>Strict EX</th>
              <th>Relaxed EX</th>
              <th>首轮可执行率</th>
              <th>自修复后可执行率</th>
              <th>自修复净增益</th>
              <th>多表全命中率</th>
              <th>平均轮次</th>
              <th>P95 延迟(ms)</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(summary.strategies).map(([name, m]) => (
              <tr key={name}>
                <td><strong>{name}</strong></td>
                <td>{(m.strict_ex * 100).toFixed(1)}%</td>
                <td>{(m.relaxed_ex * 100).toFixed(1)}%</td>
                <td>{(m.first_pass_valid_rate * 100).toFixed(1)}%</td>
                <td>{(m.exec_valid_rate * 100).toFixed(1)}%</td>
                <td>+{(m.self_repair_lift * 100).toFixed(1)}%</td>
                <td>{(m.context_full_table_hit * 100).toFixed(1)}%</td>
                <td>{m.avg_attempts.toFixed(2)}</td>
                <td>{m.p95_latency_ms.toFixed(1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="card">
        <h3>自动化对比图表</h3>
        <div className="fig-grid">
          <img src="./figures/fig1_retrieval_ablation.png" alt="Retrieval Ablation" />
          <img src="./figures/fig2_agent_ex_and_repair.png" alt="EX and Repair Lift" />
          <img src="./figures/fig3_badcase_attribution.png" alt="Badcase Attribution" />
        </div>
      </div>
    </div>
  );
}
