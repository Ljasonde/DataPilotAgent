"""Generate 3 publication-quality evaluation figures (300 DPI PNG + PDF)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

PALETTE = ["#4C78A8", "#F58518", "#54A24B", "#E45756", "#72B7B2", "#B279A2"]


def _style_ax(ax) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="y", linestyle="--", alpha=0.35)
    ax.set_axisbelow(True)


def plot_retrieval_ablation(retrieval_json: Path | None, agent_summary: dict, out_dir: Path) -> Path:
    fig, ax = plt.subplots(figsize=(8.2, 4.6))
    if retrieval_json is not None and retrieval_json.exists():
        data = json.loads(retrieval_json.read_text(encoding="utf-8"))
        metrics_map = data.get("summary") or data.get("strategies") or data
        names = list(metrics_map.keys())
        r5 = [metrics_map[k].get("Recall@5", 0.0) * 100 for k in names]
        ctx_rec = [metrics_map[k].get("ContextRecall", metrics_map[k].get("Recall@5", 0.0)) * 100 for k in names]
        full_hit = [metrics_map[k].get("ContextFullHit", metrics_map[k].get("Full-Table-Hit@5", 0.0)) * 100 for k in names]
        title = "Schema Retrieval Ablation (R0-R3)"
    else:
        strat = agent_summary["strategies"]
        names = list(strat.keys())
        r5 = [strat[k]["context_table_recall"] * 100 for k in names]
        ctx_rec = r5
        full_hit = [strat[k]["context_full_table_hit"] * 100 for k in names]
        title = "Schema Context Recall & Full-Table Hit Rate"

    x = np.arange(len(names))
    w = 0.28
    bars1 = ax.bar(x - w / 2, ctx_rec, width=w, label="Context Table Recall (%)", color=PALETTE[0])
    bars2 = ax.bar(x + w / 2, full_hit, width=w, label="Full-Table Hit Rate (%)", color=PALETTE[2])

    for bars in (bars1, bars2):
        for b in bars:
            h = b.get_height()
            ax.annotate(f"{h:.1f}%", (b.get_x() + b.get_width() / 2, h), xytext=(0, 3),
                        textcoords="offset points", ha="center", va="bottom", fontsize=8.5)

    ax.set_xticks(x)
    ax.set_xticklabels(names, rotation=10)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Score (%)")
    ax.set_title(title, fontweight="bold")
    ax.legend(frameon=False)
    _style_ax(ax)

    out_png = out_dir / "fig1_retrieval_ablation.png"
    fig.tight_layout()
    fig.savefig(out_png, dpi=300)
    fig.savefig(out_dir / "fig1_retrieval_ablation.pdf")
    plt.close(fig)
    return out_png


def plot_agent_ex_and_repair(agent_summary: dict, out_dir: Path) -> Path:
    strat = agent_summary["strategies"]
    names = list(strat.keys())
    strict_ex = [strat[k]["strict_ex"] * 100 for k in names]
    first_valid = [strat[k]["first_pass_valid_rate"] * 100 for k in names]
    final_valid = [strat[k]["exec_valid_rate"] * 100 for k in names]

    fig, ax = plt.subplots(figsize=(8.6, 4.8))
    x = np.arange(len(names))
    w = 0.25
    b1 = ax.bar(x - w, first_valid, width=w, label="First-Pass Exec Valid (%)", color=PALETTE[4])
    b2 = ax.bar(x, final_valid, width=w, label="Post-Repair Exec Valid (%)", color=PALETTE[0])
    b3 = ax.bar(x + w, strict_ex, width=w, label="Strict Execution Accuracy (%)", color=PALETTE[1])

    for bars in (b1, b2, b3):
        for b in bars:
            h = b.get_height()
            ax.annotate(f"{h:.1f}%", (b.get_x() + b.get_width() / 2, h), xytext=(0, 3),
                        textcoords="offset points", ha="center", va="bottom", fontsize=8)

    suffix = " [Mock Smoke]" if agent_summary.get("is_mock") else ""
    ax.set_xticks(x)
    ax.set_xticklabels(names, rotation=10)
    ax.set_ylim(0, 115)
    ax.set_ylabel("Rate (%)")
    ax.set_title(f"End-to-End Execution Accuracy & Self-Repair Lift{suffix}", fontweight="bold")
    ax.legend(frameon=False, loc="upper left")
    _style_ax(ax)

    out_png = out_dir / "fig2_agent_ex_and_repair.png"
    fig.tight_layout()
    fig.savefig(out_png, dpi=300)
    fig.savefig(out_dir / "fig2_agent_ex_and_repair.pdf")
    plt.close(fig)
    return out_png


def plot_badcase_attribution(agent_summary: dict, out_dir: Path) -> Path:
    bc = agent_summary["primary_badcases"]
    counts = bc["category_counts"]
    labels = list(counts.keys())
    values = [counts[k] for k in labels]

    fig, ax = plt.subplots(figsize=(8.2, 4.4))
    y = np.arange(len(labels))
    bars = ax.barh(y, values, color=PALETTE[: len(labels)])
    for b in bars:
        w = b.get_width()
        ax.annotate(f"{int(w)}", (w, b.get_y() + b.get_height() / 2), xytext=(4, 0),
                    textcoords="offset points", ha="left", va="center", fontsize=9)

    ax.set_yticks(y)
    ax.set_yticklabels(labels)
    ax.invert_yaxis()
    ax.set_xlabel("Failed Cases")
    ax.set_xlim(0, max(3, max(values) * 1.25))
    ax.set_title(f"Badcase Attribution · {bc['strategy_name']} (Failed={bc['failed_count']})", fontweight="bold")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(axis="x", linestyle="--", alpha=0.35)
    ax.set_axisbelow(True)

    out_png = out_dir / "fig3_badcase_attribution.png"
    fig.tight_layout()
    fig.savefig(out_png, dpi=300)
    fig.savefig(out_dir / "fig3_badcase_attribution.pdf")
    plt.close(fig)
    return out_png


def generate_all_figures(input_dir: str | Path, out_dir: str | Path, retrieval_json: str | Path | None = None) -> list[Path]:
    inp = Path(input_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    summary = json.loads((inp / "results_summary.json").read_text(encoding="utf-8"))
    ret_path = Path(retrieval_json) if retrieval_json else None
    return [
        plot_retrieval_ablation(ret_path, summary, out),
        plot_agent_ex_and_repair(summary, out),
        plot_badcase_attribution(summary, out),
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description="Plot DataPilotAgent evaluation figures")
    parser.add_argument("--input", required=True, help="Evaluation output directory containing results_summary.json")
    parser.add_argument("--out", required=True, help="Directory to write figures")
    parser.add_argument("--retrieval", default=None, help="Optional retrieval results.json for Fig 1")
    args = parser.parse_args()

    paths = generate_all_figures(args.input, args.out, retrieval_json=args.retrieval)
    for p in paths:
        print(f"[OK] {p}")


if __name__ == "__main__":
    main()
