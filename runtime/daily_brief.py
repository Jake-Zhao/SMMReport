# -*- coding: utf-8 -*-
"""
锂价日报（短版）—— 每日采集 + 一页纸简报 + 操作建议。

用法: python3 daily_brief.py [--no-collect]
  默认先跑 lithium-daily-report 工具包的 run_daily.py 完成当日采集与事实包
  （只运行到事实包，不生成工具包的长篇叙事），
  然后读 facts.json 按固定规则生成简报并打印到 stdout。
  采集失败或事实包不是最新报价日时，打印一行失败说明并以退出码 2 结束，
  不许拿旧数据冒充今日日报。
"""
import json
import subprocess
import sys
from pathlib import Path
from brief_core import report_date, make_summary, is_current_mover, quote_coverage, coverage_line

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


def collect(out_dir=None):
    cmd = [sys.executable, "scripts/run_daily.py", "--facts-only", "--no-exact"]
    if out_dir is not None:
        cmd.extend(["--out-dir", str(Path(out_dir).resolve())])
    r = subprocess.run(cmd, cwd=WORK, capture_output=True, text=True, timeout=360)
    if r.returncode != 0:
        raise ValueError(f"当日采集未通过（退出码 {r.returncode}）："
                         f"{r.stdout.strip()[-200:]} {r.stderr.strip()[-200:]}")


def fmt_pct(v):
    if v is None:
        return "—"
    return f"{v:+.2f}%"


def fmt_price(v, unit):
    if v is None:
        return "—"
    if unit == "元/Wh":
        return f"{v:.4f}".rstrip("0").rstrip(".") + " 元/Wh"
    if unit == "元/平米":
        return f"{v:.2f} 元/平米"
    return f"{v:,.0f} {unit}"


def main():
    preview = "--no-collect" in sys.argv
    try:
        if not preview:
            collect()
        f = json.loads(FACTS.read_text(encoding="utf-8"))
        data_date = report_date(f, live=not preview)
        tone_line, actions, basis_note = make_summary(f, data_date)
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"日报生成失败：{exc}", file=sys.stderr)
        return 2

    # ---- 异动（全品类里单日 |涨跌幅| ≥ 3%）----
    movers = []
    for it in f["items"]:
        if is_current_mover(it, data_date):
            movers.append(f"{it['品种']} {fmt_pct(it['涨跌幅_pct'])}")

    # ---- 组装：定调 + 操作 + 全品类价格表（按板块分组，买方相关度排序）----
    sector_order = ["锂盐", "锂资源", "正极材料", "镍钴锰盐",
                    "四大辅材", "负极材料", "电芯成品", "基础金属"]
    by_sector = {}
    for it in f["items"]:
        by_sector.setdefault(it["板块"], []).append(it)
    sectors = [s for s in sector_order if s in by_sector]
    sectors += [s for s in by_sector if s not in sector_order]

    coverage = coverage_line(quote_coverage(f["items"], data_date)[0])
    label = "（历史预览，请勿发送）" if preview else ""
    lines = [f"锂价日报 · {data_date}{label}", tone_line, basis_note, ""]
    lines.append("今日操作：")
    for i, a in enumerate(actions, 1):
        lines.append(f"{i}. {a}")
    if movers:
        lines.append("异动：" + "；".join(movers))
    lines.append("")
    lines.append(f"报价覆盖：{coverage}。价格｜日涨跌｜近5日：")
    for sec in sectors:
        lines.append(f"【{sec}】")
        for it in by_sector[sec]:
            stale = "" if it.get("是最新报价日") else f"（{it['报价日'][5:]}报价）"
            t5 = (it.get("trend") or {}).get("chg_5obs_pct")
            lines.append(f"{it['品种']} | {fmt_price(it['均价'], it['单位'])}{stale} | "
                         f"{fmt_pct(it.get('涨跌幅_pct'))} | {fmt_pct(t5)}")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
