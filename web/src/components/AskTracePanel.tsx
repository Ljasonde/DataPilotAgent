import { useState } from "react";
import type { ExportedTraceRecord } from "../types";

interface LiveEvent {
  stage: string;
  payload: Record<string, unknown>;
}

export function AskTracePanel({ traces }: { traces: ExportedTraceRecord[] }) {
  const [mode, setMode] = useState<"replay" | "live">("replay");
  const [selectedIdx, setSelectedIdx] = useState(0);
  const [question, setQuestion] = useState("按注册服务器和末次归因渠道，统计发起过支付类工单的去重人数。");
  const [liveEvents, setLiveEvents] = useState<LiveEvent[]>([]);
  const [streaming, setStreaming] = useState(false);

  const current = traces[selectedIdx];

  async function runLiveAsk() {
    setLiveEvents([]);
    setStreaming(true);
    try {
      const resp = await fetch("/api/ask/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question, strategy: "DataPilot_Full" }),
      });
      if (!resp.ok || !resp.body) {
        setLiveEvents([{ stage: "error", payload: { message: `HTTP ${resp.status}（请先启动 FastAPI 后端）` } }]);
        return;
      }
      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const frames = buf.split("\n\n");
        buf = frames.pop() || "";
        for (const frame of frames) {
          const dataLine = frame.split("\n").find((l) => l.startsWith("data:"));
          if (!dataLine) continue;
          const parsed = JSON.parse(dataLine.slice(5).trim());
          setLiveEvents((prev) => [...prev, { stage: parsed.stage || "event", payload: parsed }]);
        }
      }
    } catch (err) {
      setLiveEvents([{ stage: "error", payload: { message: String(err) } }]);
    } finally {
      setStreaming(false);
    }
  }

  return (
    <div>
      <div className="card">
        <div className="row-flex" style={{ justifyContent: "space-between", marginBottom: 12 }}>
          <h2 style={{ margin: 0 }}>Text-to-SQL 检索与自修复轨迹台</h2>
          <div className="tabs">
            <button
              className={`tab-btn ${mode === "replay" ? "active" : ""}`}
              onClick={() => setMode("replay")}
            >
              离线评测回放
            </button>
            <button
              className={`tab-btn ${mode === "live" ? "active" : ""}`}
              onClick={() => setMode("live")}
            >
              在线 SSE 问数
            </button>
          </div>
        </div>

        {mode === "replay" ? (
          traces.length === 0 ? (
            <p className="subtitle">暂无导出的回放轨迹，请运行 export_web_demo.py。</p>
          ) : (
            <div>
              <div className="row-flex" style={{ marginBottom: 12 }}>
                {traces.map((rec, idx) => (
                  <button
                    key={rec.trace.question_id}
                    className={`tab-btn ${idx === selectedIdx ? "active" : ""}`}
                    onClick={() => setSelectedIdx(idx)}
                  >
                    {rec.trace.question_id} ({rec.trace.steps.length}轮)
                  </button>
                ))}
              </div>

              {current && (
                <div>
                  <div className="row-flex" style={{ marginBottom: 10 }}>
                    <span className="badge badge-info">{current.question.difficulty}</span>
                    <span className={`badge ${current.trace.final_ok ? "badge-ok" : "badge-err"}`}>
                      {current.trace.final_ok ? "执行成功" : "执行失败"}
                    </span>
                    <span className={`badge ${current.equiv.strict_ex ? "badge-ok" : "badge-err"}`}>
                      Strict EX: {current.equiv.strict_ex ? "PASS" : "FAIL"}
                    </span>
                    {current.is_mock && <span className="badge badge-graph">Mock 冒烟轨迹</span>}
                  </div>
                  <p><strong>问题：</strong>{current.trace.question}</p>

                  <h3>1. 找表上下文（Hybrid + Join 图扩展）</h3>
                  <div className="row-flex" style={{ marginBottom: 12 }}>
                    {current.trace.retrieved_tables.map((h) => (
                      <span
                        key={h.table_name}
                        className={`badge ${h.added_by_graph ? "badge-graph" : "badge-info"}`}
                      >
                        {h.table_name}
                        {h.added_by_graph ? " [+图/指标扩展]" : ` (score=${h.final_score.toFixed(3)})`}
                      </span>
                    ))}
                  </div>

                  <h3>2. SQL 生成 → AST 安全审计 → 报错自修复轨迹</h3>
                  {current.trace.steps.map((s) => (
                    <div className="card" key={s.attempt} style={{ background: "#fafcff" }}>
                      <div className="row-flex" style={{ marginBottom: 8 }}>
                        <strong>第 {s.attempt} 轮</strong>
                        <span className={`badge ${s.guard_result.is_safe ? "badge-ok" : "badge-err"}`}>
                          AST Guard: {s.guard_result.is_safe ? "SAFE" : s.guard_result.blocked_reason}
                        </span>
                        <span className={`badge ${s.exec_ok ? "badge-ok" : "badge-err"}`}>
                          {s.exec_ok ? `执行成功 (${s.row_count} 行)` : s.error_type || "FAILED"}
                        </span>
                      </div>
                      <pre className="sql-box">{s.sql}</pre>
                      {s.error_message && (
                        <p style={{ color: "var(--err)", fontSize: 12, marginBottom: 0 }}>
                          反馈给自修复环：{s.error_message}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )
        ) : (
          <div>
            <div className="row-flex" style={{ marginBottom: 12 }}>
              <input
                className="input-text"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="输入中文数仓问数问题..."
              />
              <button className="tab-btn active" disabled={streaming} onClick={runLiveAsk}>
                {streaming ? "流式推理中..." : "发起 SSE 问数"}
              </button>
            </div>
            {liveEvents.map((ev, idx) => (
              <div className="card" key={idx}>
                <span className="badge badge-info">{ev.stage}</span>
                <pre className="sql-box">{JSON.stringify(ev.payload, null, 2)}</pre>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
