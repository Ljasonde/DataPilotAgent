import { useEffect, useState } from "react";
import { AskTracePanel } from "./components/AskTracePanel";
import { EvalDashboard } from "./components/EvalDashboard";
import { LineageGraphView } from "./components/LineageGraphView";
import type { EvalSummary, ExportedTraceRecord, LineageData } from "./types";

type Tab = "traces" | "lineage" | "eval";

export default function App() {
  const [tab, setTab] = useState<Tab>("traces");
  const [lineage, setLineage] = useState<LineageData | null>(null);
  const [summary, setSummary] = useState<EvalSummary | null>(null);
  const [traces, setTraces] = useState<ExportedTraceRecord[]>([]);

  useEffect(() => {
    fetch("./data/lineage.json")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setLineage(d))
      .catch(() => undefined);
    fetch("./data/summary.json")
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => d && setSummary(d))
      .catch(() => undefined);
    fetch("./data/traces.json")
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => Array.isArray(d) && setTraces(d))
      .catch(() => undefined);
  }, []);

  return (
    <div className="app">
      <header className="header">
        <div>
          <h1>DataPilotAgent</h1>
          <p className="subtitle">
            复杂数仓 Text-to-SQL Data Agent · sqlglot 血缘语义层 · 混合检索精排 · MCP 安全沙箱
          </p>
        </div>
        <nav className="tabs">
          <button
            className={`tab-btn ${tab === "traces" ? "active" : ""}`}
            onClick={() => setTab("traces")}
          >
            问数与自修复轨迹
          </button>
          <button
            className={`tab-btn ${tab === "lineage" ? "active" : ""}`}
            onClick={() => setTab("lineage")}
          >
            数仓血缘图谱
          </button>
          <button
            className={`tab-btn ${tab === "eval" ? "active" : ""}`}
            onClick={() => setTab("eval")}
          >
            评测与归因看板
          </button>
        </nav>
      </header>

      {tab === "traces" && <AskTracePanel traces={traces} />}
      {tab === "lineage" && <LineageGraphView data={lineage} />}
      {tab === "eval" && <EvalDashboard summary={summary} />}
    </div>
  );
}
