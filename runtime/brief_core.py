"""Short daily brief: validated evidence and shared text/PDF presentation rules."""
import math
import re
from datetime import date, datetime, timezone, timedelta
from collections import defaultdict

from work.scripts.product_catalog import QUOTES, WEEKLY, WEEKLY_MAX_AGE_DAYS

BEIJING = timezone(timedelta(hours=8))
LITHIUM = "电池级碳酸锂"
CONTRACT = re.compile(r"LC[0-9]{2}(?:0[1-9]|1[0-2])\Z")


def beijing_today():
    return datetime.now(BEIJING).date()


def positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def quote_coverage(items, raw_day, *, require_id=False):
    day = date.fromisoformat(raw_day)
    groups = defaultdict(list)
    for row in items:
        groups[row.get("品种")].append(row)
    counts = {"daily": 0, "weekly": 0, "missing": 0, "stale": 0, "invalid": 0}
    problems = []
    for name, (group, code) in QUOTES.items():
        matches = groups.get(name, [])
        if not matches or (len(matches) == 1 and not positive(matches[0].get("均价"))):
            counts["missing"] += 1
            problems.append(name)
            continue
        row = matches[0]
        if (len(matches) != 1 or row.get("板块") != group or not row.get("单位")
                or ((require_id or "品种ID" in row) and (row.get("品种ID") or None) != code)):
            counts["invalid"] += 1
            problems.append(name)
            continue
        raw = row.get("报价日")
        try:
            quote_day = date.fromisoformat(raw)
        except (ValueError, TypeError):
            counts["missing"] += 1
            problems.append(name)
            continue
        age = (day - quote_day).days
        if raw != quote_day.isoformat() or age < 0:
            counts["invalid"] += 1
            problems.append(name)
        elif age > (WEEKLY_MAX_AGE_DAYS if name in WEEKLY else 0):
            counts["stale"] += 1
            problems.append(name)
        else:
            counts["weekly" if name in WEEKLY else "daily"] += 1
    extra = set(groups) - set(QUOTES)
    if extra:
        counts["invalid"] += len(extra)
        problems.extend(sorted(str(x) for x in extra))
    return counts, problems


def coverage_line(counts):
    return (f"日频有效 {counts['daily']}/{len(QUOTES) - len(WEEKLY)}；"
            f"周频有效 {counts['weekly']}/{len(WEEKLY)}；"
            f"缺失 {counts['missing']}；过期 {counts['stale']}；异常 {counts['invalid']}")


def report_date(facts, *, live=False):
    rows = [row for row in facts.get("items", []) if row.get("品种") == LITHIUM]
    if len(rows) != 1 or not positive(rows[0].get("均价")):
        raise ValueError("电池级碳酸锂现货报价缺失、重复或无效")
    raw = rows[0].get("报价日")
    try:
        day = date.fromisoformat(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("电池级碳酸锂报价日无效") from exc
    if day.isoformat() != raw or facts.get("meta", {}).get("report_date") != raw:
        raise ValueError("事实包数据日与电池级碳酸锂报价日不一致")
    if live:
        if day != beijing_today():
            raise ValueError(f"现货数据日 {raw} 不是今日（北京时间），不生成待发送日报")
        counts, problems = quote_coverage(facts["items"], raw, require_id=True)
        if problems:
            raise ValueError(f"报价覆盖校验未过：{coverage_line(counts)}；示例：{'、'.join(problems[:5])}")
    return raw


def basis_summary(facts, day, spot):
    """Only the independently selected, same-day near contract can drive the brief."""
    records = [r for r in facts.get("near_basis", []) if r.get("品种") == LITHIUM]
    if len(records) != 1 or not positive(spot):
        return None, "近月基差未核实", "缺少可唯一核验的近月记录；未列主连。"
    row = records[0]
    code = row.get("近月合约")
    if (row.get("近月目标日") != day or row.get("现货报价日") != day
            or row.get("现货价") != spot or not isinstance(code, str) or not CONTRACT.fullmatch(code)):
        return None, "近月基差未核实", "近月合约或现货日期无法核验；未列主连。"
    day_obj = date.fromisoformat(day)
    following = (day_obj.replace(day=28) + timedelta(days=4)).replace(day=1)
    if code[2:] not in (day_obj.strftime("%y%m"), following.strftime("%y%m")):
        return None, "近月基差未核实", "近月目标不在本月或下一月；未列主连。"
    settlement = row.get("近月结算价")
    source = row.get("近月结算来源")
    if row.get("近月结算日") != day or not positive(settlement) or not source:
        return None, f"近月基差未核实（{code}）", f"{code} 缺可核验的同日结算，不用其他月份代替；未列主连。"
    rate = (spot - settlement) / spot * 100
    return rate, f"近月基差 {rate:.2f}%（{code}）", (
        f"结算日 {day}：{code} 结算 {settlement:,g} 元/吨；来源：{source}。未列主连。"
    )


def make_summary(facts, day):
    li = next(row for row in facts["items"] if row["品种"] == LITHIUM)
    near_rate, basis_line, basis_note = basis_summary(facts, day, li["均价"])
    tr = li.get("trend") or {}
    streak_dir, streak_len = tr.get("streak_dir"), tr.get("streak_len") or 0
    chg5, day_pct = tr.get("chg_5obs_pct"), li.get("涨跌幅_pct")
    if streak_dir == "跌" and streak_len >= 2:
        tone = f"下行未止，碳酸锂连跌 {streak_len} 日"
    elif streak_dir == "涨" and streak_len >= 2:
        tone = f"反弹中，碳酸锂连涨 {streak_len} 日（待确认）"
    elif day_pct == 0 and streak_dir == "跌":
        tone = "跌势暂停，止跌观察"
    elif chg5 is not None and abs(chg5) <= 1.5:
        tone = "横盘企稳"
    else:
        tone = "方向未明，震荡看待"

    actions = []
    if day_pct is not None and day_pct <= -3:
        actions.append(f"碳酸锂单日大跌 {day_pct:.2f}%，不在大跌日抄底，等明日确认再动。")
    if near_rate is None:
        actions.append("近月基差未核实，暂停基差触发的操作提示，待核对同日结算。")
    display_rate = round(near_rate, 2) if near_rate is not None else None
    if (display_rate is not None and display_rate >= 3 and day_pct is not None
            and day_pct >= -0.3 and not (streak_dir == "跌" and streak_len >= 2)):
        actions.append(f"近月基差 {display_rate:.2f}% 且价格止跌：可小比例锁价（≤近月用量 20%），敞口大头仍留现货。")
    if display_rate is not None and display_rate <= 1:
        actions.append(f"近月基差只有 {display_rate:.2f}%：现货定价权转强，适合压价谈长单公式。")
    if not actions or (streak_dir == "跌" and streak_len >= 2):
        actions.append("现货按需分批买，未锁敞口保持未来 1–2 个月用量的 30%–50%；不锁固定价、不建多头套保。")
    if streak_dir == "跌" and streak_len >= 4:
        actions.append(f"已连跌 {streak_len} 日：分批节奏可略加密，但不一次性锁满。")
    return f"定调：{tone}。{basis_line}。", actions[:3], basis_note


def is_current_mover(row, day):
    move = row.get("涨跌幅_pct")
    return row.get("报价日") == day and move is not None and abs(move) >= 3
