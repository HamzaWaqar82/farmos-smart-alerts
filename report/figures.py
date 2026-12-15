"""Draw the report figures from results/evaluation_results.json and the code structure.

Usage:  python report/figures.py   (writes report/build/fig_*.png)
"""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "report" / "build"
COLORS = {"A": "#8c6d46", "B": "#c9a66b", "C": "#3d3fa8", "D": "#8f91d6", "E": "#2f6b3a"}
LABELS = {
    "A": "A farmOS rule",
    "B": "B tightened rule",
    "C": "C seasonal (AI)",
    "D": "D Isolation Forest",
    "E": "E hybrid (deployed)",
}
plt.rcParams.update({"font.family": "serif", "font.size": 9})


def recall_by_fault(run: dict) -> None:
    """Grouped bars: event recall per fault type and detector."""
    faults = list(run["groups"]["fault"])
    fig, ax = plt.subplots(figsize=(6.5, 2.8))
    width = 0.16
    for i, d in enumerate("ABCDE"):
        vals = [
            run["groups"]["fault"][f][d]["caught"] / max(1, run["groups"]["fault"][f][d]["total"])
            for f in faults
        ]
        ax.bar(
            [x + (i - 2) * width for x in range(len(faults))],
            vals,
            width,
            label=LABELS[d],
            color=COLORS[d],
        )
    ax.set_xticks(range(len(faults)), faults)
    ax.set_ylabel("Event recall")
    ax.set_ylim(0, 1.05)
    ax.legend(ncol=5, fontsize=7, loc="upper center", bbox_to_anchor=(0.5, 1.18), frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "fig_recall_by_fault.png", dpi=200)
    plt.close(fig)


def false_by_sensor(run: dict) -> None:
    """Bars: false alerts per stream-day by sensor type."""
    sensors = list(run["groups"]["sensor"])
    fig, ax = plt.subplots(figsize=(6.5, 2.6))
    width = 0.16
    for i, d in enumerate("ABCDE"):
        vals = [run["groups"]["sensor"][s][d]["false_alerts_per_day"] for s in sensors]
        ax.bar(
            [x + (i - 2) * width for x in range(len(sensors))],
            vals,
            width,
            label=LABELS[d],
            color=COLORS[d],
        )
    ax.axhline(1.0, color="#a33", lw=0.8, ls="--")
    ax.text(len(sensors) - 0.5, 1.08, "REQ-08 limit (1/day)", color="#a33", ha="right", fontsize=7)
    ax.set_xticks(range(len(sensors)), sensors)
    ax.set_ylabel("False alerts per stream-day")
    ax.legend(ncol=5, fontsize=7, loc="upper center", bbox_to_anchor=(0.5, 1.2), frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    fig.savefig(OUT / "fig_false_by_sensor.png", dpi=200)
    plt.close(fig)


def _box(ax, xy, w, h, text, color):
    ax.add_patch(FancyBboxPatch(xy, w, h, boxstyle="round,pad=0.02", fc=color, ec="#333", lw=0.8))
    ax.text(xy[0] + w / 2, xy[1] + h / 2, text, ha="center", va="center", fontsize=7.5)


def _arrow(ax, a, b, style="-|>", color="#333", ls="-"):
    ax.add_patch(
        FancyArrowPatch(a, b, arrowstyle=style, mutation_scale=9, color=color, lw=0.9, ls=ls)
    )


def architecture() -> None:
    """Module diagram of the prototype with the request path and fallback path."""
    fig, ax = plt.subplots(figsize=(6.6, 3.6))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    ax.axis("off")
    grey, blue, green = "#e6e6e6", "#d6e4f5", "#d9efd9"
    _box(ax, (0.1, 4.6), 1.8, 0.9, "Sensor / browser", grey)
    _box(ax, (2.3, 4.6), 2.0, 0.9, "web/app.py\nFlask API + UI", blue)
    _box(ax, (4.8, 4.6), 2.4, 0.9, "services/workflow.py\nAlertWorkflow", blue)
    _box(ax, (7.6, 4.6), 2.3, 0.9, "rules/validation.py\nkey + payload checks", blue)
    _box(
        ax,
        (4.8, 2.9),
        2.4,
        1.0,
        "services/anomaly_check.py\nAI condition: timeout,\noutput checks, fallback",
        green,
    )
    _box(ax, (7.6, 2.9), 2.3, 1.0, "rules/decision.py\nnumeric_condition.py\nnotification.py", grey)
    _box(ax, (0.1, 2.9), 2.2, 1.0, "ai/interface.py\nScorer (adapter)", green)
    _box(ax, (0.1, 0.6), 1.45, 1.3, "seasonal.py\n(primary)", green)
    _box(ax, (1.65, 0.6), 1.45, 1.3, "iforest.py\n(shadow)", green)
    _box(ax, (3.2, 0.6), 1.5, 1.3, "http_scorer.py\n-> service.py\n(local only)", green)
    _box(
        ax,
        (4.8, 0.6),
        2.4,
        1.3,
        "data/repository.py\nSQLite: readings,\nanomaly_result, feedback,\nscoring_event_log",
        grey,
    )
    _box(
        ax,
        (7.6, 0.6),
        2.3,
        1.3,
        "config/settings.py\nenv / .env\nlogging_setup.py\n(redacted JSON)",
        grey,
    )
    _arrow(ax, (1.9, 5.05), (2.3, 5.05))
    _arrow(ax, (4.3, 5.05), (4.8, 5.05))
    _arrow(ax, (7.2, 5.05), (7.6, 5.05))
    _arrow(ax, (6.0, 4.6), (6.0, 3.9))
    _arrow(ax, (7.2, 3.6), (7.6, 3.6))
    _arrow(ax, (4.8, 3.4), (2.3, 3.4))
    _arrow(ax, (1.2, 2.9), (0.8, 1.9))
    _arrow(ax, (1.2, 2.9), (2.35, 1.9))
    _arrow(ax, (1.2, 2.9), (3.9, 1.9))
    _arrow(ax, (6.0, 2.9), (6.0, 1.9))
    _arrow(ax, (7.2, 3.05), (7.6, 3.05), color="#b36b00", ls="--")
    ax.text(
        7.62,
        2.82,
        "dashed: fallback to the\nfixed rule when AI fails,\nis slow or breaks a rule",
        va="top",
        fontsize=6.5,
        color="#b36b00",
    )
    ax.text(
        0.1,
        5.75,
        "Green = new AI code, blue = modified farmOS step, grey = existing logic / infrastructure",
        fontsize=7,
    )
    fig.tight_layout()
    fig.savefig(OUT / "fig_architecture.png", dpi=200)
    plt.close(fig)


def main() -> None:
    """Write every figure."""
    OUT.mkdir(parents=True, exist_ok=True)
    result = json.loads((ROOT / "results" / "evaluation_results.json").read_text())
    run = result["runs"][str(result["config"]["test_seeds"][0])]
    recall_by_fault(run)
    false_by_sensor(run)
    architecture()
    cover_banner()
    print("figures written to", OUT)


def cover_banner() -> None:
    """Cover artwork: sensor readings, the learned normal band and a flagged stuck sensor."""
    import numpy as np

    fig = plt.figure(figsize=(6.5, 3.4))
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    grad = np.linspace(0, 1, 256).reshape(1, -1)
    ax.imshow(grad, extent=(0, 1, 0, 1), aspect="auto", cmap=_cover_cmap(), zorder=0)
    x = np.linspace(0.04, 0.96, 300)
    base = 0.30 + 0.09 * np.sin(2 * np.pi * (x - 0.3) * 1.6)
    ax.fill_between(x, base - 0.045, base + 0.045, color="white", alpha=0.16, lw=0, zorder=1)
    rng = np.random.default_rng(3)
    xs = np.linspace(0.04, 0.96, 70)
    ys = 0.30 + 0.09 * np.sin(2 * np.pi * (xs - 0.3) * 1.6) + rng.normal(0, 0.008, xs.size)
    ys[48:56] = ys[48]  # a stuck sensor
    ax.plot(xs, ys, color="white", lw=1.2, alpha=0.9, zorder=2)
    ax.scatter(xs, ys, s=6, color="white", zorder=3)
    ax.scatter(xs[48:56], ys[48:56], s=22, color="#f2b84b", zorder=4, edgecolor="white", lw=0.6)
    ax.annotate(
        "stuck sensor flagged by AI",
        (xs[52], ys[52]),
        (0.70, 0.08),
        color="#f2b84b",
        fontsize=7.5,
        arrowprops={"arrowstyle": "-", "color": "#f2b84b", "lw": 0.7},
    )
    ax.text(
        0.05,
        0.86,
        "COMSATS UNIVERSITY ISLAMABAD",
        color="white",
        fontsize=10,
        fontweight="bold",
        alpha=0.95,
    )
    ax.text(0.05, 0.80, "Department of Computer Science", color="white", fontsize=8.5, alpha=0.85)
    ax.text(0.05, 0.64, "AI-Based Sensor Alerts", color="white", fontsize=22, fontweight="bold")
    ax.text(0.05, 0.54, "for farmOS", color="white", fontsize=22, fontweight="bold")
    ax.text(
        0.05,
        0.46,
        "From design to a working, tested and evaluated prototype",
        color="white",
        fontsize=9,
        style="italic",
        alpha=0.9,
    )
    ax.add_patch(
        FancyBboxPatch(
            (0.745, 0.80), 0.205, 0.10, boxstyle="round,pad=0.01", fc="white", ec="none", alpha=0.95
        )
    )
    ax.text(
        0.8475,
        0.85,
        "ASSIGNMENT 03",
        color="#1f4d2b",
        fontsize=9,
        fontweight="bold",
        ha="center",
        va="center",
    )
    fig.savefig(OUT / "fig_cover_banner.png", dpi=250)
    plt.close(fig)


def _cover_cmap():
    from matplotlib.colors import LinearSegmentedColormap

    return LinearSegmentedColormap.from_list("cover", ["#163b22", "#2f6b3a", "#3d3fa8"])


if __name__ == "__main__":
    main()
