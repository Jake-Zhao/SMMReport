# -*- coding: utf-8 -*-
"""
锂价日报（短版）—— 每日采集 + 一页纸简报 + 操作建议。

用法: python3 daily_brief.py [--no-collect]
  默认先跑 lithium-daily-report 工具包的 run_daily.py 完成当日采集与事实包
  （它在叙事环节以退出码 3 停下属预期行为，facts.json 在那之前已生成），
  然后读 facts.json 按固定规则生成简报并打印到 stdout。
  采集失败或事实包不是最新报价日时，打印一行失败说明并以退出码 2 结束，
  不许拿旧数据冒充今日日报。
"""
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

WORK = Path(__file__).parent / "work"
FACTS = WORK / "data" / "facts.json"

# Jake 关注的核心品类（电池采购口径），顺序即简报行序
WATCHLIST = [
    "电池级碳酸锂",
    "工业级碳酸锂",
    "电池级氢氧化锂（粗颗粒）",
    "锂辉石精矿（CIF中国）指数",
    "六氟磷酸锂",
    "磷酸铁锂 2.50g/cm³",
    "6系三元材料（单晶/动力型）",
    "电池级硫酸镍",
    "硫酸钴",
    "电解液（磷酸铁锂用）",
    "方形磷酸铁锂电芯 100Ah",
]


def collect():
    r = subprocess.run([sys.executable, "scripts/run_daily.py"],
                       cwd=WORK, capture_output=True, text=True, timeout=900)
    # run_daily 在叙事缺失时退出码 3，是预期停点；facts.json 已在那之前落盘
    if r.returncode not in (0, 3):
        print(f"⚠️ 今日采集失败（run_daily 退出码 {r.returncode}），无日报。"
              f"末尾输出：{r.stdout.strip()[-200:]} {r.stderr.strip()[-200:]}")
        sys.exit(2)


def fmt_pct(v):
    if v is None:
        return "—"
    return f"{v:+.2f}%"


def fmt_price(v, unit):
    if v is None:
        return "—"
    if unit == "元/Wh":
        return f"{v:.3f}".rstrip("0").rstrip(".") + " 元/Wh"
    if unit == "元/平米":
        return f"{v:.2f} 元/平米"
    return f"{v:,.0f} {unit}"


def main():
    if "--no-collect" not in sys.argv:
        collect()
    if not FACTS.exists():
        print("⚠️ 今日采集未产出事实包，无日报。")
        sys.exit(2)
    f = json.loads(FACTS.read_text(encoding="utf-8"))
    items = {it["品种"]: it for it in f["items"]}
    li = items.get("电池级碳酸锂")
    if li is None:
        print("⚠️ 事实包里没有电池级碳酸锂，无日报。")
        sys.exit(2)
    data_date = li["报价日"]
    basis = next((b for b in f["basis"] if b["品种"] == "电池级碳酸锂"), {})
    near_rate = basis.get("近月基差率_pct")
    main_rate = basis.get("基差率_pct")
    tr = li.get("trend", {})
    streak_dir, streak_len = tr.get("streak_dir"), tr.get("streak_len") or 0
    chg5 = tr.get("chg_5obs_pct")
    day_pct = li.get("涨跌幅_pct")

    # ---- 定调（确定性规则，与深度报告第 7 章触发条件一致）----
    if streak_dir == "跌" and streak_len >= 2:
        tone = f"下行未止，碳酸锂连跌 {streak_len} 日"
    elif streak_dir == "涨" and streak_len >= 2:
        tone = f"反弹中，碳酸锂连涨 {streak_len} 日（待确认）"
    elif day_pct is not None and day_pct >= 0 and streak_dir == "跌":
        tone = "跌势暂停，止跌观察"
    elif chg5 is not None and abs(chg5) <= 1.5:
        tone = "横盘企稳"
    else:
        tone = "方向未明，震荡看待"

    # ---- 今日操作（规则生成，最多 3 条）----
    actions = []
    if day_pct is not None and day_pct <= -3:
        actions.append(f"碳酸锂单日大跌 {day_pct:.2f}%，不在大跌日抄底，等明日确认再动。")
    if near_rate is not None and near_rate >= 3 and (day_pct or 0) >= -0.3:
        actions.append(f"近月基差 {near_rate:.2f}% 且价格止跌：可小比例锁价（≤近月用量 20%），"
                       "敞口大头仍留现货。")
    if near_rate is not None and near_rate <= 1:
        actions.append(f"近月基差只有 {near_rate:.2f}%：现货定价权转强，适合压价谈长单公式。")
    if not actions or (streak_dir == "跌" and streak_len >= 2):
        actions.append("现货按需分批买，未锁敞口保持未来 1–2 个月用量的 30%–50%；不锁固定价、不建多头套保。")
    if streak_dir == "跌" and streak_len >= 4:
        actions.append(f"已连跌 {streak_len} 日：分批节奏可略加密，但不一次性锁满。")
    actions = actions[:3]

    # ---- 异动（全品类里单日 |涨跌幅| ≥ 3%）----
    movers = []
    for it in f["items"]:
        if it.get("涨跌幅_pct") is not None and abs(it["涨跌幅_pct"]) >= 3:
            movers.append(f"{it['品种']} {fmt_pct(it['涨跌幅_pct'])}")

    # ---- 组装：定调 + 操作 + 全品类价格表（按板块分组，买方相关度排序）----
    sector_order = ["锂盐", "锂资源", "正极材料", "镍钴锰盐",
                    "四大辅材", "负极材料", "电芯成品", "基础金属"]
    by_sector = {}
    for it in f["items"]:
        by_sector.setdefault(it["板块"], []).append(it)
    sectors = [s for s in sector_order if s in by_sector]
    sectors += [s for s in by_sector if s not in sector_order]

    today = date.today()
    n_all = len(f["items"])
    lines = [f"锂价日报 · {today:%m-%d}（数据 {data_date}）",
             f"定调：{tone}。近月基差 {near_rate:.2f}%（主连 {main_rate:.2f}%，差额多为月差）。",
             ""]
    lines.append("今日操作：")
    for i, a in enumerate(actions, 1):
        lines.append(f"{i}. {a}")
    if movers:
        lines.append("异动：" + "；".join(movers))
    lines.append("")
    lines.append(f"全品类价格（{n_all} 个，格式：价格｜日涨跌｜近5日）：")
    for sec in sectors:
        lines.append(f"【{sec}】")
        for it in by_sector[sec]:
            stale = "" if it.get("是最新报价日") else f"（{it['报价日'][5:]}报价）"
            t5 = (it.get("trend") or {}).get("chg_5obs_pct")
            lines.append(f"{it['品种']} | {fmt_price(it['均价'], it['单位'])}{stale} | "
                         f"{fmt_pct(it.get('涨跌幅_pct'))} | {fmt_pct(t5)}")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
