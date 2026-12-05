"""Log-log line charts as standalone SVG files (no plotting dependency).

Each series is a line with markers; an optional vertical bar at a point
shows the range over the robustness runs. Synthetic points get hollow
markers. Horizontal budget lines are dashed and labelled. Identity is never
colour alone: every line is labelled at its right end and has its own
marker shape, and README carries the same numbers as tables.

Colours: the first five categorical slots of the dataviz reference palette,
in fixed order, validated for colour-vision deficiency separation.
"""

import math
from pathlib import Path

WIDTH = 760
HEIGHT = 470
MARGIN_LEFT = 70
MARGIN_RIGHT = 120
MARGIN_TOP = 44
MARGIN_BOTTOM = 52

TEXT = "#1f1f1f"
TEXT_SECONDARY = "#5c5c5c"
GRID = "#e4e4e4"
SURFACE = "#ffffff"
SERIES_COLOURS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
MARKERS = ["circle", "square", "diamond", "triangle", "cross"]
LABEL_MIN_GAP = 13


def decades(low: float, high: float) -> list[float]:
    """Powers of ten covering [low, high]."""
    first = math.floor(math.log10(low))
    last = math.ceil(math.log10(high))
    values = []
    for exponent in range(first, last + 1):
        values.append(10.0 ** exponent)
    return values


def log_position(value: float, low: float, high: float, pixel_low: float, pixel_high: float) -> float:
    fraction = (math.log10(value) - math.log10(low)) / (math.log10(high) - math.log10(low))
    return pixel_low + fraction * (pixel_high - pixel_low)


def tick_label(value: float, unit: str) -> str:
    """1e-3 -> '0.001', 1e4 -> '10k', with the unit appended."""
    if value >= 1000000:
        text = format(value / 1000000, "g") + "M"
    elif value >= 1000:
        text = format(value / 1000, "g") + "k"
    else:
        text = format(value, "g")
    return text + unit


def marker_svg(shape: str, x: float, y: float, colour: str, hollow: bool) -> str:
    fill = colour
    if hollow:
        fill = SURFACE
    style = f'fill="{fill}" stroke="{colour}" stroke-width="1.6"'
    r = 4.0
    if shape == "circle":
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" {style}/>'
    if shape == "square":
        return f'<rect x="{x - r:.1f}" y="{y - r:.1f}" width="{2 * r}" height="{2 * r}" {style}/>'
    if shape == "diamond":
        points = f"{x:.1f},{y - r - 1:.1f} {x + r + 1:.1f},{y:.1f} {x:.1f},{y + r + 1:.1f} {x - r - 1:.1f},{y:.1f}"
        return f'<polygon points="{points}" {style}/>'
    if shape == "triangle":
        points = f"{x:.1f},{y - r - 1:.1f} {x + r + 1:.1f},{y + r:.1f} {x - r - 1:.1f},{y + r:.1f}"
        return f'<polygon points="{points}" {style}/>'
    return (f'<path d="M{x - r:.1f},{y - r:.1f}L{x + r:.1f},{y + r:.1f}M{x - r:.1f},{y + r:.1f}'
            f'L{x + r:.1f},{y - r:.1f}" stroke="{colour}" stroke-width="2.2"/>')


def spread_labels(wanted: list[float]) -> list[float]:
    """Move end labels apart vertically so none overlap (keeps order)."""
    order = sorted(range(len(wanted)), key=lambda i: wanted[i])
    placed = list(wanted)
    previous = None
    for index in order:
        if previous is not None and placed[index] < previous + LABEL_MIN_GAP:
            placed[index] = previous + LABEL_MIN_GAP
        previous = placed[index]
    return placed


def axis_range(series: list[dict], hlines: list[tuple[float, str]], axis: str) -> tuple[float, float]:
    values = []
    for item in series:
        for point in item["points"]:
            if axis == "x":
                values.append(point["x"])
            else:
                values.append(point["y"])
                if "low" in point:
                    values.append(point["low"])
                    values.append(point["high"])
    if axis == "y":
        for value, _label in hlines:
            values.append(value)
    ticks = decades(min(values), max(values))
    return ticks[0], ticks[-1]


def render(path: Path, title: str, x_label: str, y_label: str, y_unit: str,
           series: list[dict], hlines: list[tuple[float, str]], note: str) -> None:
    """Write one chart. series items: {label, points: [{x, y, low?, high?,
    synthetic?}], dashed?}. hlines: (y value, label)."""
    x_low, x_high = axis_range(series, hlines, "x")
    y_low, y_high = axis_range(series, hlines, "y")
    left = MARGIN_LEFT
    right = WIDTH - MARGIN_RIGHT
    top = MARGIN_TOP
    bottom = HEIGHT - MARGIN_BOTTOM

    def px(x: float) -> float:
        return log_position(x, x_low, x_high, left, right)

    def py(y: float) -> float:
        return log_position(y, y_low, y_high, bottom, top)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
             f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12">',
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{SURFACE}"/>',
             f'<text x="{left}" y="22" font-size="15" font-weight="600" fill="{TEXT}">{title}</text>']
    for value in decades(y_low, y_high):
        y = py(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="{GRID}"/>')
        parts.append(f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end" fill="{TEXT_SECONDARY}">'
                     f'{tick_label(value, y_unit)}</text>')
    for value in decades(x_low, x_high):
        x = px(value)
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}" stroke="{GRID}"/>')
        parts.append(f'<text x="{x:.1f}" y="{bottom + 16}" text-anchor="middle" fill="{TEXT_SECONDARY}">'
                     f'{tick_label(value, "")}</text>')
    parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="{TEXT_SECONDARY}"/>')
    parts.append(f'<text x="{(left + right) / 2:.1f}" y="{HEIGHT - 14}" text-anchor="middle" fill="{TEXT}">'
                 f'{x_label}</text>')
    parts.append(f'<text transform="translate(16,{(top + bottom) / 2:.1f}) rotate(-90)" text-anchor="middle" '
                 f'fill="{TEXT}">{y_label}</text>')

    for value, label in hlines:
        y = py(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="{TEXT}" '
                     f'stroke-dasharray="6 4" stroke-width="1"/>')
        parts.append(f'<text x="{left + 4}" y="{y - 4:.1f}" fill="{TEXT}">{label}</text>')

    end_wanted = []
    for index, item in enumerate(series):
        colour = SERIES_COLOURS[index]
        dash = ""
        if item.get("dashed"):
            dash = ' stroke-dasharray="2 4" stroke-linecap="round"'
        coords = []
        for point in item["points"]:
            coords.append(f'{px(point["x"]):.1f},{py(point["y"]):.1f}')
        if len(coords) > 1:
            parts.append(f'<polyline points="{" ".join(coords)}" fill="none" stroke="{colour}" '
                         f'stroke-width="2"{dash}/>')
        for point in item["points"]:
            if "low" in point and point["high"] > point["low"]:
                x = px(point["x"])
                parts.append(f'<line x1="{x:.1f}" y1="{py(point["low"]):.1f}" x2="{x:.1f}" '
                             f'y2="{py(point["high"]):.1f}" stroke="{colour}" stroke-width="1.2" opacity="0.7"/>')
            parts.append(marker_svg(MARKERS[index], px(point["x"]), py(point["y"]), colour,
                                    point.get("synthetic", False)))
        last = item["points"][-1]
        end_wanted.append(py(last["y"]) + 4)

    placed = spread_labels(end_wanted)
    for index, item in enumerate(series):
        last = item["points"][-1]
        parts.append(f'<text x="{px(last["x"]) + 10:.1f}" y="{placed[index]:.1f}" fill="{TEXT}">'
                     f'{item["label"]}</text>')
    parts.append(f'<text x="{left}" y="{top - 8}" fill="{TEXT_SECONDARY}">{note}</text>')
    parts.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


# --- Category chart (fee levels) ----------------------------------------------

ZERO_GAP = 26  # pixels between the lowest decade and the "0" row


def category_positions(count: int, left: float, right: float) -> list[float]:
    step = (right - left) / count
    positions = []
    for index in range(count):
        positions.append(left + step * (index + 0.5))
    return positions


def positive_range(series: list[dict]) -> tuple[float, float]:
    values = []
    for item in series:
        for value in item["values"]:
            if value > 0:
                values.append(value)
    ticks = decades(1.0, max(values))
    return ticks[0], ticks[-1]


def render_categories(path: Path, title: str, x_label: str, categories: list[str], y_label: str,
                      series: list[dict], note: str) -> None:
    """Lines over categories (e.g. fee levels), log y for counts. Zero has no
    place on a log axis, so zeros sit on their own "0" row below the axis.
    series items: {label, values (one per category)}."""
    y_low, y_high = positive_range(series)
    left = MARGIN_LEFT
    right = WIDTH - MARGIN_RIGHT
    top = MARGIN_TOP
    zero_row = HEIGHT - MARGIN_BOTTOM
    bottom = zero_row - ZERO_GAP
    xs = category_positions(len(categories), left, right)

    def py(value: float) -> float:
        if value <= 0:
            return zero_row
        return log_position(value, y_low, y_high, bottom, top)

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
             f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12">',
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="{SURFACE}"/>',
             f'<text x="{left}" y="22" font-size="15" font-weight="600" fill="{TEXT}">{title}</text>',
             f'<text x="{left}" y="{top - 8}" fill="{TEXT_SECONDARY}">{note}</text>']
    for value in decades(y_low, y_high):
        y = py(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="{GRID}"/>')
        parts.append(f'<text x="{left - 6}" y="{y + 4:.1f}" text-anchor="end" fill="{TEXT_SECONDARY}">'
                     f'{tick_label(value, "")}</text>')
    parts.append(f'<line x1="{left}" y1="{zero_row}" x2="{right}" y2="{zero_row}" stroke="{TEXT_SECONDARY}"/>')
    parts.append(f'<text x="{left - 6}" y="{zero_row + 4}" text-anchor="end" fill="{TEXT_SECONDARY}">0</text>')
    for x, label in zip(xs, categories):
        parts.append(f'<text x="{x:.1f}" y="{zero_row + 18}" text-anchor="middle" fill="{TEXT_SECONDARY}">{label}</text>')
    parts.append(f'<text x="{(left + right) / 2:.1f}" y="{HEIGHT - 10}" text-anchor="middle" fill="{TEXT}">'
                 f'{x_label}</text>')
    parts.append(f'<text transform="translate(16,{(top + bottom) / 2:.1f}) rotate(-90)" text-anchor="middle" '
                 f'fill="{TEXT}">{y_label}</text>')
    end_wanted = []
    for index, item in enumerate(series):
        colour = SERIES_COLOURS[index]
        coords = []
        for x, value in zip(xs, item["values"]):
            coords.append(f"{x:.1f},{py(value):.1f}")
        parts.append(f'<polyline points="{" ".join(coords)}" fill="none" stroke="{colour}" stroke-width="2"/>')
        for x, value in zip(xs, item["values"]):
            parts.append(marker_svg(MARKERS[index], x, py(value), colour, False))
        end_wanted.append(py(item["values"][-1]) + 4)
    placed = spread_labels(end_wanted)
    for index, item in enumerate(series):
        parts.append(f'<text x="{xs[-1] + 12:.1f}" y="{placed[index]:.1f}" fill="{TEXT}">{item["label"]}</text>')
    parts.append("</svg>")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
