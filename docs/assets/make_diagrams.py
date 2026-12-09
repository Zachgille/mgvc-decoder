"""Diagram-as-code for the MGVC decoder pipeline (Matplotlib).

Run:  python docs/assets/make_diagrams.py  ->  writes MGVC_Pipeline.png
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

OUT = Path(__file__).resolve().parent

INK = "#1b2f45"
MUTED = "#3f4c5e"
LINE = "#5b677a"
FILL = {
    "tool": "#deeaf4",
    "data": "#dfefe4",
    "outside": "#f8e9cb",
    "todo": "#eeeeee",
}


def canvas(w, h, title):
    fig, ax = plt.subplots(figsize=(w, h))
    ax.set_xlim(0, w)
    ax.set_ylim(0, h)
    ax.axis("off")
    ax.text(0.4, h - 0.5, title, fontsize=22, fontweight="bold", color=INK, ha="left", va="center")
    return fig, ax


def box(ax, x0, y0, x1, y1, title, body, kind, dashed=False):
    ax.add_patch(FancyBboxPatch(
        (x0, y0), x1 - x0, y1 - y0,
        boxstyle="round,pad=0,rounding_size=0.14",
        fc=FILL[kind], ec=INK, lw=2, ls=(0, (5, 3)) if dashed else "-", zorder=2))
    ax.text(x0 + 0.22, y1 - 0.22, title, fontsize=15, fontweight="bold", color=INK,
            ha="left", va="top", zorder=3)
    ax.text(x0 + 0.22, y1 - 0.68, body, fontsize=12, color=MUTED, ha="left", va="top",
            linespacing=1.35, zorder=3)


def arrow(ax, start, end, label=None, side="above", label_at=0.5, gap=0.12, dashed=False):
    """Draw an arrow; its label sits right against the line on the given side."""
    ax.add_patch(FancyArrowPatch(start, end, arrowstyle="-|>", mutation_scale=20,
                                 lw=2.2, color=LINE, shrinkA=0, shrinkB=0, zorder=1,
                                 ls=(0, (4, 3)) if dashed else "-"))
    if label:
        lx = start[0] + (end[0] - start[0]) * label_at
        ly = start[1] + (end[1] - start[1]) * label_at
        dx, dy, ha, va = {
            "above": (0, gap, "center", "bottom"),
            "below": (0, -gap, "center", "top"),
            "right": (gap, 0, "left", "center"),
            "left": (-gap, 0, "right", "center"),
        }[side]
        ax.text(lx + dx, ly + dy, label, fontsize=12, color=INK, ha=ha, va=va,
                linespacing=1.25, zorder=4)


# Four columns, 3.4 wide with 2.0 gaps.
C1, C2, C3, C4 = (0.4, 3.8), (5.8, 9.2), (11.2, 14.6), (16.6, 20.0)


def pipeline():
    fig, ax = canvas(20.4, 10.6, "How the MGVC decoder rebuilds 12-bit frames")

    top = (6.9, 9.0)
    mid = (4.1, 6.0)
    bottom = (1.0, 3.1)

    disc = (C1[0], top[0], C1[1], top[1])
    extractor = (C2[0], top[0], C2[1], top[1])
    dependent = (C3[0], top[0], C3[1], top[1])
    shift_x = (C4[0], top[0], C4[1], top[1])
    base = (C2[0], mid[0], C2[1], mid[1])
    shift_map = (C4[0], mid[0], C4[1], mid[1])
    encoder = (C1[0], bottom[0], C1[1], bottom[1])
    frames = (C2[0], bottom[0], C2[1], bottom[1])
    converter = (C3[0], bottom[0], C3[1], bottom[1])

    box(ax, *disc, "Your Blu-ray disc", "Not included.\nUnencrypted .m2ts\nfiles from a disc\nyou own", "outside", dashed=True)
    box(ax, *extractor, "Stream extractor", "m2ts_extract_pid.py\nPulls the two video\nstreams out", "tool")
    box(ax, *dependent, "Dependent view", "MVC (.mvc): the\ncorrections, plus the\nshift values", "data")
    box(ax, *shift_x, "Shift extractor", "mgvc_shift_extract.py\nFinds the shift values\nin SEI messages", "tool")
    box(ax, *base, "Base view", "8-bit AVC (.264),\nlossy", "data")
    box(ax, *shift_map, "Shift map", "shifts.tsv, one value\nper frame, marked\nverified", "data")
    box(ax, *converter, "Native converter", "mgvc_mvc_convert.c\nDecodes both views\nand adds corrections", "tool")
    box(ax, *frames, "12-bit frames", "Raw 4:2:0 video\n(yuv420p12le)", "data")
    box(ax, *encoder, "HEVC in MKV", "Not finished yet.\nThe goal: encode with\naudio, subtitles,\nand chapters", "todo", dashed=True)

    r1 = 7.95
    arrow(ax, (disc[2], r1), (extractor[0], r1), "reads the\n.m2ts file")
    arrow(ax, (extractor[2], r1), (dependent[0], r1), "dependent\nstream")
    arrow(ax, (dependent[2], r1), (shift_x[0], r1), "SEI\nmessages")
    arrow(ax, (7.5, extractor[1]), (7.5, base[3]), "base stream", side="right")
    arrow(ax, (18.3, shift_x[1]), (18.3, shift_map[3]), "one shift\nper frame", side="left")
    arrow(ax, (12.9, dependent[1]), (12.9, converter[3]), "corrections", side="right", label_at=0.55)
    arrow(ax, (base[2], 4.6), (converter[0], 2.6), "base\nstream", side="left", label_at=0.5, gap=0.3)
    arrow(ax, (shift_map[0], 4.6), (converter[2], 2.6), "verified\nshifts", side="right", label_at=0.5, gap=0.3)
    r3 = 2.05
    arrow(ax, (converter[0], r3), (frames[2], r3), "12-bit\nsamples")
    arrow(ax, (frames[0], r3), (encoder[2], r3), "planned", dashed=True)

    fig.savefig(OUT / "MGVC_Pipeline.png", dpi=120, facecolor="white",
                bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


if __name__ == "__main__":
    pipeline()
    print("wrote MGVC_Pipeline.png")
