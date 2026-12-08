"""Small, 30-calendar-day price charts. No imputation, no cross-unit joins."""
from datetime import date
from html import escape

from brief_core import positive
from work.scripts.product_catalog import WEEKLY


def chart(it, window, day):
    if not window:
        return '<span class="nochart">无存档</span>'
    start, end, observations, _sessions = window
    end = min(end, date.fromisoformat(day))
    weekly = it["品种"] in WEEKLY
    key = (it["品种"], it.get("单位"))
    obs = dict(observations.get(key, {}))
    stamp, value = it.get("报价日"), it.get("均价")
    if isinstance(stamp, str) and positive(value):
        # Show the as-issued quote, not a later restatement.
        obs[stamp] = value
    quotes = []
    for stamp, price in obs.items():
        try:
            d = date.fromisoformat(stamp)
        except (TypeError, ValueError):
            continue
        if d.isoformat() == stamp and start <= d <= end and d.weekday() < 5 and positive(price):
            quotes.append((stamp, price))
    quotes.sort()
    if not quotes:
        return '<span class="nochart">暂无报价</span>'
    lo = min(price for _, price in quotes)
    hi = max(price for _, price in quotes)
    width, height = 73, 15
    # Space actual observations evenly. A line connects quotes; it is not
    # an estimate or a plotted observation for omitted days.
    coords = []
    for idx, (_, price) in enumerate(quotes):
        x = width / 2 if len(quotes) == 1 else 2 + idx / (len(quotes) - 1) * (width - 4)
        y = height / 2 if lo == hi else height - 2 - (price - lo) / (hi - lo) * (height - 4)
        coords.append((f"{x:.1f}", f"{y:.1f}"))
    points = " ".join(f"{x},{y}" for x, y in coords)
    path = f'<polyline points="{points}"/>' if len(coords) > 1 else ""
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="{1.35 if weekly else 1.1}"/>'
                   for x, y in coords)
    title = escape(f"{quotes[0][0]} 至 {quotes[-1][0]}；{lo:g}–{hi:g} {it.get('单位','')}")
    return (f'<span class="spark"><svg viewBox="0 0 {width} {height}" role="img">'
            f'<title>{title}</title>{path}{dots}</svg></span>')


def weekly_delta(it, baseline):
    """Compare this published quote with the prior actual observation, same unit."""
    if baseline is None or not it.get("报价日") or not positive(it.get("均价")):
        return None, None
    stamp, price = baseline
    if not positive(price) or stamp >= it["报价日"]:
        return None, None
    return (it["均价"] / price - 1) * 100, stamp
