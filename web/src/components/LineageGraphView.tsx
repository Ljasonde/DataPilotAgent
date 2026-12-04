import { useMemo, useState } from "react";
import type { LineageData } from "../types";

const LAYERS = ["ods", "dwd", "dws", "ads"] as const;

export function LineageGraphView({ data }: { data: LineageData | null }) {
  const [selected, setSelected] = useState<string>("dwd_payment_detail");

  const relations = useMemo(() => {
    if (!data) return { up: new Set<string>(), down: new Set<string>(), joins: [] };
    const up = new Set<string>();
    const down = new Set<string>();
    for (const e of data.edges) {
      if (e.downstream_table === selected) up.add(e.upstream_table);
      if (e.upstream_table === selected) down.add(e.downstream_table);
    }
    const joins = data.joins.filter(
      (j) => j.left_table === selected || j.right_table === selected
    );
    return { up, down, joins };
  }, [data, selected]);

  if (!data) return <div className="card">正在加载数仓血缘图谱...</div>;

  return (
    <div>
      <div className="card">
        <h2>GameDW-32 四层数仓血缘与高频 Join 探索</h2>
        <p className="subtitle">
          点击任意物理表高亮上游血缘（绿）与下游血缘（橙）：共 {data.tables.length} 张表、
          {data.edges.length} 条表级血缘边、{data.joins.length} 条 AST 高频 Join 路径。
        </p>
        <div className="layers-grid" style={{ marginTop: 12 }}>
          {LAYERS.map((layer) => (
            <div className="layer-col" key={layer}>
              <div className="layer-title">{layer.toUpperCase()} 层</div>
              {data.tables
                .filter((t) => t.layer === layer)
                .map((t) => {
                  const cls =
                    t.table_name === selected
                      ? "table-pill selected"
                      : relations.up.has(t.table_name)
                      ? "table-pill upstream"
                      : relations.down.has(t.table_name)
                      ? "table-pill downstream"
                      : "table-pill";
                  return (
                    <button
                      key={t.table_name}
                      className={cls}
                      onClick={() => setSelected(t.table_name)}
                    >
                      <strong>{t.table_name}</strong>
                      <span className="pill-sub">
                        {t.comment || t.domain} · {t.row_count.toLocaleString()} 行
                      </span>
                    </button>
                  );
                })}
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3>当前选中表：`{selected}` 的血缘与 Join 关联</h3>
        <div className="row-flex" style={{ marginBottom: 10 }}>
          <span className="badge badge-ok">
            上游依赖 ({relations.up.size}): {Array.from(relations.up).join(", ") || "无"}
          </span>
          <span className="badge badge-graph">
            下游产出 ({relations.down.size}): {Array.from(relations.down).join(", ") || "无"}
          </span>
        </div>
        {relations.joins.length > 0 ? (
          <table className="data-table">
            <thead>
              <tr>
                <th>左表字段</th>
                <th>右表字段</th>
                <th>历史 SQL 共现频次</th>
              </tr>
            </thead>
            <tbody>
              {relations.joins.map((j, idx) => (
                <tr key={idx}>
                  <td><code>{j.left_table}.{j.left_col}</code></td>
                  <td><code>{j.right_table}.{j.right_col}</code></td>
                  <td>{j.frequency}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="subtitle">该表暂无高频 Join 边记录。</p>
        )}
      </div>
    </div>
  );
}
