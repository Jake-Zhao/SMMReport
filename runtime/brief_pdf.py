# -*- coding: utf-8 -*-
"""
锂价日报 PDF 版 —— 读 facts.json 生成定版格式的 PDF 简报。

用法: python3 brief_pdf.py [--no-collect]
  默认先调 daily_brief.collect() 完成当日采集；--no-collect 沿用现有 facts.json。
  产出: ~/workspace/lithium-report/briefs/锂价日报_<数据日>.pdf
  stdout 三行：定调行 / 今日操作首条 / PDF 绝对路径（供定时任务拼消息用）。
"""
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from daily_brief import collect, fmt_pct, fmt_price, WORK, FACTS  # noqa: E402

OUTDIR = Path(__file__).parent / "briefs"

SECTOR_ORDER = ["锂盐", "锂资源", "正极材料", "镍钴锰盐",
                "四大辅材", "负极材料", "电芯成品", "基础金属"]

CSS = """
@page { size: A4; margin: 13mm 14mm 14mm; }
* { box-sizing: border-box; }
body { font-family: "PingFang SC","Hiragino Sans GB","Noto Sans CJK SC","Microsoft YaHei",sans-serif;
       color:#1a1a1a; font-size: 9.5pt; line-height: 1.5; margin:0; }
h1 { font-size: 17pt; margin: 0 0 2mm; color:#14505e; letter-spacing:.5px;}
.sub { color:#666; font-size: 8.5pt; margin-bottom: 4mm; }
.tone { font-size: 10.5pt; font-weight: 600; border-left: 3.5pt solid #14505e;
        padding: 1.2mm 0 1.2mm 3mm; margin: 0 0 3.5mm; }
.box { background: #f2f6f7; border: .5pt solid #cfdde1; border-radius: 2mm;
       padding: 2.5mm 3.5mm; margin-bottom: 3.5mm; }
.box .bt { font-weight: 700; color:#14505e; margin-bottom: 1mm; }
.box ol { margin: 0; padding-left: 5mm; }
.movers { font-size: 8.8pt; color:#7a3b12; margin-bottom: 3.5mm; }
table { width: 100%; border-collapse: collapse; font-size: 8.8pt; }
th { text-align: left; color:#14505e; border-bottom: 1pt solid #14505e; padding: 1mm 1.5mm; }
td { border-bottom: .4pt solid #e3e7e8; padding: .95mm 1.5mm; white-space: nowrap; }
td.n { text-align: right; font-variant-numeric: tabular-nums; }
tr.sec td { background: #eef3f4; font-weight: 700; color:#14505e; padding-top: 1.6mm;
            border-bottom: .6pt solid #cfdde1; }
.down { color: #1e7d46; } .up { color: #b3372f; } .flat { color:#888; }
.stale { color:#999; font-size: 7.8pt; }
.foot { margin-top: 3mm; color:#999; font-size: 7.8pt; }
"""


def cls(v):
    if v is None or v == 0:
        return "flat"
    return "up" if v > 0 else "down"


def build_html(f):
    items = {it["品种"]: it for it in f["items"]}
    li = items["电池级碳酸锂"]
    data_date = li["报价日"]
    basis = next((b for b in f["basis"] if b["品种"] == "电池级碳酸锂"), {})
    near_rate, main_rate = basis.get("近月基差率_pct"), basis.get("基差率_pct")
    tr = li.get("trend", {})
    streak_dir, streak_len = tr.get("streak_dir"), tr.get("streak_len") or 0
    chg5, day_pct = tr.get("chg_5obs_pct"), li.get("涨跌幅_pct")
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
    tone_line = (f"定调：{tone}。近月基差 {near_rate:.2f}%"
                 f"（主连 {main_rate:.2f}%，差额多为月差）。")

    actions = []
    if day_pct is not None and day_pct <= -3:
        actions.append(f"碳酸锂单日大跌 {day_pct:.2f}%，不在大跌日抄底，等明日确认再动。")
    if near_rate is not None and near_rate >= 3 and (day_pct or 0) >= -0.3:
        actions.append(f"近月基差 {near_rate:.2f}% 且价格止跌：可小比例锁价（≤近月用量 20%），敞口大头仍留现货。")
    if near_rate is not None and near_rate <= 1:
        actions.append(f"近月基差只有 {near_rate:.2f}%：现货定价权转强，适合压价谈长单公式。")
    if not actions or (streak_dir == "跌" and streak_len >= 2):
        actions.append("现货按需分批买，未锁敞口保持未来 1–2 个月用量的 30%–50%；不锁固定价、不建多头套保。")
    if streak_dir == "跌" and streak_len >= 4:
        actions.append(f"已连跌 {streak_len} 日：分批节奏可略加密，但不一次性锁满。")
    actions = actions[:3]

    movers = [f"{it['品种']} {fmt_pct(it['涨跌幅_pct'])}" for it in f["items"]
              if it.get("涨跌幅_pct") is not None and abs(it["涨跌幅_pct"]) >= 3]

    by_sector = {}
    for it in f["items"]:
        by_sector.setdefault(it["板块"], []).append(it)
    sectors = [s for s in SECTOR_ORDER if s in by_sector]
    sectors += [s for s in by_sector if s not in SECTOR_ORDER]

    rows = []
    for sec in sectors:
        rows.append(f'<tr class="sec"><td colspan="4">{sec}</td></tr>')
        for it in by_sector[sec]:
            stale = "" if it.get("是最新报价日") else f' <span class="stale">({it["报价日"][5:]}报价)</span>'
            t5 = (it.get("trend") or {}).get("chg_5obs_pct")
            d = it.get("涨跌幅_pct")
            rows.append(
                f"<tr><td>{it['品种']}{stale}</td>"
                f'<td class="n">{fmt_price(it["均价"], it["单位"])}</td>'
                f'<td class="n {cls(d)}">{fmt_pct(d)}</td>'
                f'<td class="n {cls(t5)}">{fmt_pct(t5)}</td></tr>')
    today = date.today()
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>锂价日报 {today:%Y-%m-%d}</title><style>{CSS}</style></head><body>
<h1>锂价日报 · {today:%m-%d}</h1>
<div class="sub">数据日 {data_date}｜SMM 现货报价 + 广期所期货结算（同日对齐）｜全品类 {len(f['items'])} 个</div>
<p class="tone">{tone_line}</p>
<div class="box"><div class="bt">今日操作</div><ol>{''.join(f'<li>{a}</li>' for a in actions)}</ol></div>
{f'<p class="movers">异动（单日 ≥3%）：{"；".join(movers)}</p>' if movers else ''}
<table><thead><tr><th>品类</th><th style="text-align:right">价格</th>
<th style="text-align:right">日涨跌</th><th style="text-align:right">近5日</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<p class="foot">口径：均价为 SMM 报价区间中值；基差为现货减期货结算价，近月基差对 LC2611、主连基差对 LC2701，两者差额主要为月差，不可直接当锁价窗口。周频品种标注其报价日。涨跌幅「—」表示该品种当日无涨跌数据。</p>
</body></html>"""
    return html, tone_line, actions


async def render(html, out):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        pg = await b.new_page()
        await pg.set_content(html, wait_until="networkidle")
        await pg.pdf(path=str(out), format="A4", print_background=True,
                     display_header_footer=True,
                     header_template='<div style="height:0"></div>',
                     footer_template='<div style="width:100%;font-size:7pt;color:#aaa;text-align:center">锂价日报 · <span class="pageNumber"></span> / <span class="totalPages"></span></div>',
                     margin={"top": "13mm", "bottom": "14mm", "left": "14mm", "right": "14mm"})
        await b.close()


def main():
    if "--no-collect" not in sys.argv:
        collect()
    f = json.loads(FACTS.read_text(encoding="utf-8"))
    html, tone_line, actions = build_html(f)
    data_date = f["items"][0]["报价日"]
    li = next(i for i in f["items"] if i["品种"] == "电池级碳酸锂")
    data_date = li["报价日"]
    OUTDIR.mkdir(exist_ok=True)
    out = OUTDIR / f"锂价日报_{data_date}.pdf"
    asyncio.run(render(html, out))
    print(tone_line)
    print("今日操作：" + actions[0])
    print(out)


if __name__ == "__main__":
    main()
