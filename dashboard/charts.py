"""Server-side SVG line charts (no JS). One y-axis, thin lines, recessive grid, native hover titles."""
from __future__ import annotations

from datetime import date, datetime
from html import escape

# Categorical slots, fixed order (validated reference palette, light mode). Colour follows the entity.
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
W, H = 760, 260                # SVG viewBox (px); scales to container width
PAD_L, PAD_R, PAD_T, PAD_B = 64, 16, 12, 28
Y_TICKS = 4                    # horizontal grid lines


def eur(v) -> str:
    if v is None:
        return "–"
    return f"{v:,.0f} €".replace(",", " ")


def _ts(x) -> float:
    if isinstance(x, datetime):
        return x.timestamp()
    if isinstance(x, date):
        return datetime(x.year, x.month, x.day).timestamp()
    return float(x)


def _nice_step(span: float) -> float:
    raw = span / Y_TICKS
    mag = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 1
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def line_chart(series: list[dict], step: bool = False, fmt=eur, x_label=lambda t: t.strftime("%d.%m.%y"),
               x_end=None, title: str = "") -> str:
    """series: [{"name": str, "points": [(x, y), ...]}]. step=True draws a price that holds until it changes,
    extended to x_end (e.g. now, or the ad's removal)."""
    pts = [(p[0], p[1]) for s in series for p in s["points"] if p[1] is not None]
    if not pts:
        return '<p class="muted">Nu sunt date.</p>'
    xs = [_ts(x) for x, _ in pts] + ([_ts(x_end)] if x_end else [])
    ys = [float(y) for _, y in pts]
    x0, x1 = min(xs), max(xs)
    if x1 == x0:
        x0, x1 = x0 - 86400, x1 + 86400
    lo, hi = min(ys), max(ys)
    if hi == lo:
        lo, hi = lo * 0.95, hi * 1.05 or 1
    stp = _nice_step(hi - lo)
    lo = (lo // stp) * stp
    hi = -(-hi // stp) * stp
    sx = lambda x: PAD_L + (_ts(x) - x0) / (x1 - x0) * (W - PAD_L - PAD_R)
    sy = lambda y: PAD_T + (hi - float(y)) / (hi - lo) * (H - PAD_T - PAD_B)
    out = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(title)}">']
    v = lo
    while v <= hi + 1e-9:
        y = sy(v)
        out.append(f'<line class="grid" x1="{PAD_L}" x2="{W - PAD_R}" y1="{y:.1f}" y2="{y:.1f}"/>'
                   f'<text class="tick" x="{PAD_L - 6}" y="{y + 4:.1f}" text-anchor="end">{escape(fmt(v))}</text>')
        v += stp
    first, last = datetime.fromtimestamp(x0), datetime.fromtimestamp(x1)
    out.append(f'<text class="tick" x="{PAD_L}" y="{H - 8}">{escape(x_label(first))}</text>'
               f'<text class="tick" x="{W - PAD_R}" y="{H - 8}" text-anchor="end">{escape(x_label(last))}</text>')
    for i, s in enumerate(series):
        color = s.get("color") or SERIES[i % len(SERIES)]
        p = [(x, y) for x, y in s["points"] if y is not None]
        if not p:
            continue
        d = []
        for j, (x, y) in enumerate(p):
            if j == 0:
                d.append(f"M{sx(x):.1f},{sy(y):.1f}")
            elif step:   # hold the previous price until this observation, then jump
                d.append(f"H{sx(x):.1f} V{sy(y):.1f}")
            else:
                d.append(f"L{sx(x):.1f},{sy(y):.1f}")
        end = s.get("end", x_end)
        if step and end:
            d.append(f"H{sx(end):.1f}")
        out.append(f'<path d="{" ".join(d)}" fill="none" stroke="{color}" stroke-width="2"/>')
        for x, y in p:
            out.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="4" fill="{color}" stroke="#fff" stroke-width="2">'
                       f'<title>{escape(s["name"])}: {escape(fmt(y))} ({escape(x_label(x))})</title></circle>')
    out.append("</svg>")
    return "".join(out)
