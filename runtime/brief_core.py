"""Short daily brief: validated evidence and shared text/PDF presentation rules."""
import math
import re
from datetime import date, datetime, timezone, timedelta

BEIJING = timezone(timedelta(hours=8))
LITHIUM = "电池级碳酸锂"
CONTRACT = re.compile(r"LC[0-9]{2}(?:0[1-9]|1[0-2])\Z")


def beijing_today():
    return datetime.now(BEIJING).date()


def positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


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
    names = [row.get("品种") for row in facts["items"]]
    if live and (len(names) != 55 or not all(names) or len(set(names)) != 55):
        raise ValueError("当日采集未覆盖约定的 55 个不同品种")
    if live and day != beijing_today():
        raise ValueError(f"现货数据日 {raw} 不是今日（北京时间），不生成待发送日报")
    return raw


def basis_summary(facts, day, spot):
    """Render ratios from the same contract records printed to the reader."""
    records = [r for r in facts.get("basis", []) if r.get("品种") == LITHIUM]
    if len(records) != 1 or not positive(spot):
        return None, "基差未核实", "缺少可唯一核验的基差记录。"
    b = records[0]
    if (b.get("现货期货同日") is not True or b.get("现货报价日") != day
            or b.get("期货结算日", facts.get("meta", {}).get("futures_date")) != day
            or b.get("期货价口径") != "结算价" or b.get("现货价") != spot):
        return None, "基差未核实", "现货与期货结算未同日对齐，或价格口径不一致。"

    def leg(prefix):
        code = b.get(f"{prefix}合约")
        settlement = b.get(f"{prefix}结算价")
        if (not isinstance(code, str) or not CONTRACT.fullmatch(code)
                or not positive(settlement)
                or b.get(f"{prefix}结算日", day) != day
                or code[2:] < day[2:4] + day[5:7]):
            return None
        return code, settlement, (spot - settlement) / spot * 100

    near, main = leg("近月"), leg("主力")
    if main and main[1] != b.get("期货价"):
        main = None
    near_text = f"近月基差 {near[2]:.2f}%（{near[0]}）" if near else "近月基差未核实"
    main_text = f"主连基差 {main[2]:.2f}%（对应 {main[0]}）" if main else "主连对应合约未核实"
    detail = "；".join(
        f"{label} {leg_value[0]} 结算 {leg_value[1]:,g} 元/吨"
        for label, leg_value in (("近月", near), ("主连对应", main)) if leg_value
    )
    footer = f"结算日 {day}：{detail}。" if detail else "无可核验的同日合约结算记录。"
    if near and main and near[0] == main[0] and near[1] != main[1]:
        return None, "基差未核实", "同一合约出现两种结算价。"
    return near[2] if near else None, f"{near_text}；{main_text}", footer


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
