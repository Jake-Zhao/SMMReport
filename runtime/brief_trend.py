"""Small, 30-calendar-day price charts. No imputation, no cross-unit joins."""
from datetime import date
from html import escape

from brief_core import positive
from work.scripts.product_catalog import WEEKLY


def chart(it, window, day):
    if not window:
        return '<span class="nochart">无存档</span>'
    start, end, observations, sessions = window
    weekly = it["品种"] in WEEKLY
    obs = dict(observations.get((it["品种"], it.get("单位")), {}))
    stamp, value = it.get("报价日"), it.get("均价")
    if stamp and start.isoformat() <= stamp <= day and positive(value):
        # Show the as-issued quote at the right edge, not a later restatement.
        obs[stamp] = value
    if not obs:
        return '<span class="nochart">0 点</span>'
    dates = sorted(obs) if weekly else sorted(set(sessions) | set(obs))
    hits = sorted(obs)
    lo, hi = min(obs.values()), max(obs.values())
    width, height = 73, 15
    def xy(stamp):
        x = 2 + (date.fromisoformat(stamp) - start).days / 29 * (width - 4)
        y = height / 2 if lo == hi else height - 2 - (obs[stamp] - lo) / (hi - lo) * (height - 4)
        return f"{x:.1f},{y:.1f}"
    runs, run = [], []
    for stamp in dates:
        if stamp in obs:
            run.append(xy(stamp))
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    # Weekly observations are points rather than a continuous daily series.
    paths = "" if weekly else "".join(
        f'<polyline points="{" ".join(r)}"/>' for r in runs if len(r) > 1)
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="{1.35 if weekly else 1.1}"/>'
                   for x, y in (xy(s).split(",") for s in hits))
    title = escape(f"{hits[0]} 至 {hits[-1]}；{len(obs)} 个实点；{lo:g}–{hi:g} {it.get('单位','')}")
    count = f"{len(obs)}点" if weekly else f"{len(obs)}/{len(dates)}"
    return (f'<span class="spark"><svg viewBox="0 0 {width} {height}" role="img">'
            f'<title>{title}</title>{paths}{dots}</svg><small>{count}</small></span>')


def weekly_delta(it, baseline):
    """Compare this published quote with the prior actual observation, same unit."""
    if baseline is None or not it.get("报价日") or not positive(it.get("均价")):
        return None, None
    stamp, price = baseline
    if not positive(price) or stamp >= it["报价日"]:
        return None, None
    return (it["均价"] / price - 1) * 100, stamp
