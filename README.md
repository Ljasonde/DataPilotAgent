# DataPilotAgent

面向复杂多表数仓的 **Text-to-SQL Data Agent、SQL AST 血缘语义层、混合检索精排与自动化评测平台**。

```text
User Question
   │
   ▼
[1. 语义层与混合找表] BM25 + BGE Dense -> RRF -> Cross-Encoder Rerank -> Join/Lineage 图 1-hop 桥接表补全 + 指标口径匹配
   │
   ▼
[2. Data Agent 生成与自修复环] SQL Draft -> sqlglot AST 只读安全审计 & 幻觉预检 -> EXPLAIN -> 只读 SQLite 沙箱执行
   │                                                                          ▲
   └─────────────────────────── 报错反馈（最多 3 轮自修复）────────────────────┘
   │
   ▼
[3. 交付形态] 标准 MCP Server (5 Tools) | FastAPI SSE 流式接口 | React 血缘与轨迹交互台 | 自动化 EX & 6类 Badcase 归因
```

## 核心特性

1. **`GameDW-32` 真实四层游戏数仓基准 + 公开 Spider/BIRD 适配器**
   - 内置 `data/build_gamedw.py`（`seed=42` 确定性构建）：32 张表（ODS 8 / DWD 10 / DWS 8 / ADS 6，184,903 行业务数据）、40 条历史生产 ETL/分析 SQL、15 个易歧义游戏指标口径（ARPU / ARPPU / 净收入去退款 / 成熟同期群留存 / LTV7 / ROI）与 80 道中文复杂问数题（L1 单表 / L2 多表桥接 / L3 窗口函数与 CTE / L4 口径陷阱，80/80 真值 SQL 均经过实库执行校验）。
   - 提供 `data/load_spider.py` 一键转换标准 Spider / BIRD SQLite 基准，支持非自建外部库跨库评测。
2. **作用域感知 `sqlglot` AST 血缘与高频 Join 图谱**
   - `datapilot/semantic/sql_ast_lineage.py` 基于 `sqlglot.optimizer.qualify` + `build_scope` + `lineage.to_node` 穿透 CTE/子查询抽取表级与列级血缘（138 条）与高频等值 Join 边（35 条）。
3. **四级找表检索消融（R0–R3）**
   - 对比 `R0_BM25`、`R1_Dense`（BGE）、`R2_Hybrid_RRF`、`R3_Hybrid_Rerank_Graph`（RRF + Cross-Encoder Rerank + Join 图 1-hop 桥接表补全 + 指标推荐表），统计 `Recall@1/3/5/10`、`Full-Table-Hit`、`MRR`、`NDCG@5`。
4. **AST 只读 SQL 安全审计 + 标准 MCP Server**
   - `datapilot/executor/sql_guard.py` 阻断全部写操作/DDL/多语句注入/系统表/危险函数，提前捕获表与字段幻觉并给出候选字段提示，自动追加 `LIMIT` 防爆保护并执行 `EXPLAIN QUERY PLAN`。
   - `datapilot/mcp_server/server.py` 暴露 5 个标准 MCP 工具：`search_tables`、`get_table_schema`、`get_lineage_and_metrics`、`validate_sql_ast`、`execute_readonly_sql`。
5. **结果集等价评测 + 6 类 Badcase 自动归因**
   - `datapilot/eval/sql_equiv.py` 支持行序敏感/多重集等价、列重排、浮点容差、`NULL` 边界与 `strict_ex / relaxed_ex` 判定；`badcase_analyzer.py` 自动输出 6 类错误归因报告与 3 张对比图。

## 实测结果（GameDW-32 · 80 道中文数仓题 · `deepseek-chat`）

### 1. 四级找表检索消融（`bge-small-zh-v1.5` + `bge-reranker-base`）

| 策略 | Recall@5 | Recall@10 | MRR | ContextRecall | **ContextFullHit（多表全命中）** |
|---|---:|---:|---:|---:|---:|
| `R0_BM25` | 88.12% | 98.33% | 0.7727 | 88.12% | 78.75% |
| `R1_Dense (BGE)` | 88.54% | 95.00% | 0.7979 | 88.54% | 82.50% |
| `R2_Hybrid_RRF` | **93.02%** | 97.81% | **0.8337** | 93.02% | 85.00% |
| **`R3_Hybrid_Rerank_Graph`** | 91.25% | **98.96%** | 0.7666 | **95.21%** | **90.00% (+11.25%)** |

### 2. 端到端 Text-to-SQL 与自修复评测（80 题全量实测）

| 策略 | Strict EX | Relaxed EX | SQL 可执行率 | 多表全命中率 | 检索漏表 Badcase | 幻觉/语法报错 |
|---|---:|---:|---:|---:|---:|---:|
| `Baseline_Naive` | 53.75% | 57.50% | 86.25% | 71.25% | 20 题 | 2 题 |
| `BM25_OneShot` | 66.25% | 71.25% | 88.75% | 78.75% | — | — |
| `Hybrid_OneShot` | 66.25% | 72.50% | 98.75% | 90.00% | — | — |
| **`DataPilot_Full`** | **67.50%** | **73.75%** | **100.00%** | **90.00%** | **4 题 (-80%)** | **0 题** |

> **Badcase 归因洞察**：`DataPilot_Full` 将 SQL 可执行率从 `86.25%` 提升至 **`100.00%`**（语法错、表/字段幻觉、超时空结果均清零），检索漏表从 20 题压降至 4 题（**-80%**）；剩余失败主要源于低基数枚举值抽样不足（`LIMIT 3` 未覆盖 `PARTIAL_REFUND/FULL_REFUND`，占 7 题）与复杂窗口/逻辑偏差，为后续 `SELECT DISTINCT` 枚举画像优化指明了清晰方向。

## 快速开始

```powershell
# 1. 构建 GameDW-32 数据库、语义索引并校验全部 80 条真值 SQL
.\.venv\Scripts\python.exe data/build_gamedw.py

# 2. 运行全部单元测试（M1-M5 全链路）
.\.venv\Scripts\pytest.exe -q

# 3. 离线检索消融与端到端冒烟评测 + 绘图 + 前端资产导出
.\.venv\Scripts\python.exe -m experiments.run_retrieval_eval --dataset data/gamedw/benchmark_gamedw_80.jsonl --offline --out outputs/smoke_retrieval
.\.venv\Scripts\python.exe -m experiments.run_agent_eval --mode smoke --backend mock --out outputs/smoke_agent
.\.venv\Scripts\python.exe scripts/plot_eval_figures.py --input outputs/smoke_agent --out outputs/smoke_agent/figures --retrieval outputs/smoke_retrieval/results.json
.\.venv\Scripts\python.exe -m experiments.export_web_demo --input outputs/smoke_agent --web-public web/public --retrieval outputs/smoke_retrieval
```

## 真实大模型正式评测（需在 `.env` 配置 `DEEPSEEK_API_KEY` 或 `OPENAI_API_KEY`）

```powershell
# 真实 BGE + Reranker 检索消融
.\.venv\Scripts\python.exe -m experiments.run_retrieval_eval --dataset data/gamedw/benchmark_gamedw_80.jsonl --out outputs/final/retrieval

# 真实 LLM 完整 80 题端到端评测（含 SQLite 磁盘缓存、断点续跑与 $3 预算熔断）
.\.venv\Scripts\python.exe -m experiments.run_agent_eval --mode full --backend openai --model deepseek-chat --max-usd 3.0 --out outputs/final/gamedw_deepseek
.\.venv\Scripts\python.exe scripts/plot_eval_figures.py --input outputs/final/gamedw_deepseek --out outputs/final/gamedw_deepseek/figures --retrieval outputs/final/retrieval/results.json
.\.venv\Scripts\python.exe -m experiments.export_web_demo --input outputs/final/gamedw_deepseek --web-public web/public --retrieval outputs/final/retrieval
```

## 启动 MCP Server / FastAPI SSE / 前端看板

```powershell
# 启动标准 MCP Server (stdio)
.\.venv\Scripts\python.exe -m datapilot.mcp_server.server --db data/gamedw/gamedw.sqlite --index data/gamedw/semantic_index.json --offline

# 启动 FastAPI SSE 后端
.\.venv\Scripts\uvicorn.exe datapilot.api.app:get_default_app --factory --port 8000

# 构建或启动前端看板
cd web && npm install && npm run build
```
