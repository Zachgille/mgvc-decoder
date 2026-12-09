"""Draws the README banner (docs/assets/MGVC_Banner.png) with Matplotlib.

The mark is one 12-bit sample: eight bits from the base view plus four extra
bits recovered from the enhancement view.
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

OUT = Path(__file__).resolve().parent / "MGVC_Banner.png"

INK = "#1b2f45"
SLATE = "#4f6d8f"
MUTED = "#4a5868"
BASE = "#7fa6c9"
EXTRA = "#e2c07f"
BG = "#f6f8fb"

W, H = 16, 4
fig, ax = plt.subplots(figsize=(W, H))
fig.patch.set_facecolor(BG)
ax.set_xlim(0, W)
ax.set_ylim(0, H)
ax.axis("off")

# Mark: a 12-cell bit strip, 8 base bits and 4 recovered bits, stacked as a 4x3 block.
cell, gap = 0.5, 0.08
x0, y0 = 0.85, 0.95
for i in range(12):
    row, col = divmod(i, 3)
    color = BASE if i < 8 else EXTRA
    ax.add_patch(FancyBboxPatch((x0 + col * (cell + gap), y0 + (3 - row) * (cell + gap) - 0.3),
                                cell, cell, boxstyle="round,pad=0,rounding_size=0.07",
                                fc=color, ec=INK, lw=1.8))

first = ax.text(3.35, 2.32, "MGVC", fontsize=58, fontweight="bold", color=INK, ha="left", va="center")
fig.canvas.draw()
right_edge = ax.transData.inverted().transform(first.get_window_extent().get_points())[1][0]
ax.text(right_edge + 0.25, 2.32, "Decoder", fontsize=58, fontweight="bold", color=SLATE,
        ha="left", va="center")
ax.text(3.4, 1.15, "Rebuilding 12-bit video from Panasonic MGVC Blu-ray streams",
        fontsize=21, color=MUTED, ha="left", va="center")

fig.savefig(OUT, dpi=100, facecolor=BG)
print("wrote", OUT)
