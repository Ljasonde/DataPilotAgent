"""Export evaluation summaries, representative self-repair traces, lineage graph, and figures for web/public."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from datapilot.schemas import SemanticIndex


def export_web_assets(
    eval_dir: str | Path,
    web_public_dir: str | Path,
    *,
    index_path: str | Path = "data/gamedw/semantic_index.json",
    retrieval_dir: str | Path | None = None,
    max_traces: int = 8,
) -> dict[str, int]:
    eval_path = Path(eval_dir)
    web_pub = Path(web_public_dir)
    data_dir = web_pub / "data"
    fig_dir = web_pub / "figures"
    data_dir.mkdir(parents=True, exist_ok=True)
    fig_dir.mkdir(parents=True, exist_ok=True)

    summary = json.loads((eval_path / "results_summary.json").read_text(encoding="utf-8"))
    if retrieval_dir is not None and (Path(retrieval_dir) / "results.json").exists():
        ret_data = json.loads((Path(retrieval_dir) / "results.json").read_text(encoding="utf-8"))
        summary["retrieval_ablation"] = ret_data.get("summary") or ret_data
    (data_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    # Export semantic lineage + tables for LineageGraphView
    index = SemanticIndex.model_validate_json(Path(index_path).read_bytes())
    lineage_payload = {
        "tables": [
            {
                "table_name": t.table_name,
                "layer": t.layer,
                "domain": t.domain,
                "comment": t.comment,
                "row_count": t.row_count,
                "column_count": len(t.columns),
            }
            for t in index.tables
        ],
        "edges": [e.model_dump() for e in index.graph.edges if e.upstream_col is None],
        "joins": [j.model_dump() for j in index.graph.joins],
        "metrics": [m.model_dump() for m in index.metrics],
    }
    (data_dir / "lineage.json").write_text(
        json.dumps(lineage_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Pick representative traces (prioritize multi-step self-repair successes)
    raw_file = eval_path / "raw_traces.jsonl"
    picked: list[dict] = []
    if raw_file.exists():
        rows = [
            json.loads(line)
            for line in raw_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        full_rows = [r for r in rows if r["trace"]["strategy_name"] == "DataPilot_Full"] or rows
        full_rows.sort(
            key=lambda r: (
                -(int(len(r["trace"]["steps"]) > 1 and r["trace"]["final_ok"])),
                -(int(r["equiv"]["strict_ex"])),
                r["trace"]["question_id"],
            )
        )
        picked = full_rows[:max_traces]
    (data_dir / "traces.json").write_text(
        json.dumps(picked, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    copied_figs = 0
    src_fig_dir = eval_path / "figures"
    if src_fig_dir.exists():
        for png in src_fig_dir.glob("*.png"):
            shutil.copy2(png, fig_dir / png.name)
            copied_figs += 1

    return {"exported_traces": len(picked), "copied_figures": copied_figs}


def main() -> None:
    parser = argparse.ArgumentParser(description="Export evaluation artifacts for web frontend")
    parser.add_argument("--input", required=True, help="Eval output directory")
    parser.add_argument("--web-public", default="web/public")
    parser.add_argument("--index", default="data/gamedw/semantic_index.json")
    parser.add_argument("--retrieval", default=None)
    args = parser.parse_args()

    res = export_web_assets(
        args.input,
        args.web_public,
        index_path=args.index,
        retrieval_dir=args.retrieval,
    )
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
