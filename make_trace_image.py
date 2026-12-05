# draws two real trajectories from eval/results_detail.json as a picture for the README
import json
import textwrap
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

rows = json.loads(Path("eval/results_detail.json").read_text())
pick = {(r["design"], r["id"]): r for r in rows}
shown = [pick[("specialised", 17)], pick[("specialised", 24)]]
COL = {"user": "#E8F1FA", "tool": "#FFF4E0", "error": "#FDE2E1", "answer": "#E6F4EA"}


def box(ax, y, kind, title, body, h):
    ax.add_patch(FancyBboxPatch((0.02, y - h), 0.96, h, boxstyle="round,pad=0.006,rounding_size=0.012",
                                fc=COL[kind], ec="#999", lw=0.6, transform=ax.transAxes))
    ax.text(0.04, y - 0.012, title, fontsize=8.5, weight="bold", va="top", transform=ax.transAxes)
    ax.text(0.04, y - 0.05, body, fontsize=7.8, va="top", family="monospace", transform=ax.transAxes)
    return y - h - 0.02


fig, axes = plt.subplots(1, 2, figsize=(12, 6.6))
for ax, r in zip(axes, shown):
    ax.axis("off")
    y = 0.98
    y = box(ax, y, "user", "User", textwrap.fill(r["question"], 62), 0.1)
    for i, c in enumerate(r["calls"], 1):
        args = json.dumps(c["args"])
        body = textwrap.fill(f"{c['tool']}({args})", 62)
        n = body.count("\n") + 1
        kind = "error" if c["error"] else "tool"
        title = f"Step {i}: tool call" + ("  -> error, the AI fixes it" if c["error"] else "")
        y = box(ax, y, kind, title, body, 0.065 + 0.033 * n)
    ans = textwrap.fill(r["answer"].replace("**", "").replace("`", ""), 62)
    box(ax, y, "answer", f"Answer  ({r['seconds']} s, correct)", ans, 0.065 + 0.033 * (ans.count("\n") + 1))
fig.suptitle("Real agent trajectories: Gemini using the Sri Lanka MCP server", fontsize=12, weight="bold")
fig.tight_layout()
fig.savefig("assets/trajectories.png", dpi=150)
print("saved assets/trajectories.png")
