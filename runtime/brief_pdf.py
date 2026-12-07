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
import subprocess
from html import escape
from tempfile import TemporaryDirectory
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from daily_brief import collect, fmt_pct, fmt_price, FACTS  # noqa: E402
from brief_core import report_date, make_summary, is_current_mover, quote_coverage, coverage_line  # noqa: E402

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


def build_html(f, *, preview=False):
    data_date = report_date(f)
    tone_line, actions, basis_note = make_summary(f, data_date)
    coverage = coverage_line(quote_coverage(f["items"], data_date)[0])
    movers = [f"{it['品种']} {fmt_pct(it['涨跌幅_pct'])}" for it in f["items"]
              if is_current_mover(it, data_date)]

    by_sector = {}
    for it in f["items"]:
        by_sector.setdefault(it["板块"], []).append(it)
    sectors = [s for s in SECTOR_ORDER if s in by_sector]
    sectors += [s for s in by_sector if s not in SECTOR_ORDER]

    rows = []
    for sec in sectors:
        rows.append(f'<tr class="sec"><td colspan="4">{escape(sec)}</td></tr>')
        for it in by_sector[sec]:
            quote_day = it.get("报价日")
            stale = "" if quote_day == data_date else (
                f' <span class="stale">({escape(quote_day[5:])}报价)</span>' if quote_day
                else ' <span class="stale">(报价日未知)</span>'
            )
            t5 = (it.get("trend") or {}).get("chg_5obs_pct")
            d = it.get("涨跌幅_pct")
            rows.append(
                f"<tr><td>{escape(it['品种'])}{stale}</td>"
                f'<td class="n">{escape(fmt_price(it["均价"], it["单位"]))}</td>'
                f'<td class="n {cls(d)}">{fmt_pct(d)}</td>'
                f'<td class="n {cls(t5)}">{fmt_pct(t5)}</td></tr>')
    label = "（历史预览，请勿发送）" if preview else ""
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>锂价日报 {data_date}{label}</title><style>{CSS}</style></head><body>
<h1>锂价日报 · {data_date[5:]}{label}</h1>
<div class="sub">数据日 {data_date}｜SMM 现货报价｜{coverage}</div>
<p class="tone">{tone_line}</p>
<div class="box"><div class="bt">今日操作</div><ol>{''.join(f'<li>{a}</li>' for a in actions)}</ol></div>
{f'<p class="movers">异动（单日 ≥3%）：{escape("；".join(movers))}</p>' if movers else ''}
<table><thead><tr><th>品类</th><th style="text-align:right">价格</th>
<th style="text-align:right">日涨跌</th><th style="text-align:right">近5日</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
<p class="foot">口径：均价取 SMM 报价区间中值；基差率＝（现货－同日结算价）÷现货。{escape(basis_note)} 换月前后不可当作同一合约比较。旧报价标注报价日；「—」表示缺数据。</p>
</body></html>"""
    return html, tone_line, actions


async def render(html, out):
    from playwright.async_api import Error as BrowserError, async_playwright
    async with async_playwright() as pw:
        try:
            b = await pw.chromium.launch()
        except BrowserError as exc:
            raise RuntimeError("Chromium 无法启动，请检查 Playwright 与已安装的浏览器") from exc
        pg = await b.new_page()
        await pg.set_content(html, wait_until="load")
        await pg.pdf(path=str(out), format="A4", print_background=True,
                     display_header_footer=True,
                     header_template='<div style="height:0"></div>',
                     footer_template='<div style="width:100%;font-size:7pt;color:#aaa;text-align:center">锂价日报 · <span class="pageNumber"></span> / <span class="totalPages"></span></div>',
                     margin={"top": "13mm", "bottom": "14mm", "left": "14mm", "right": "14mm"})
        await b.close()


def main():
    preview = "--no-collect" in sys.argv
    try:
        if not preview:
            collect()
        f = json.loads(FACTS.read_text(encoding="utf-8"))
        data_date = report_date(f, live=not preview)
        html, tone_line, actions = build_html(f, preview=preview)
        OUTDIR.mkdir(parents=True, exist_ok=True)
        prefix = "预览_锂价日报" if preview else "锂价日报"
        out = (OUTDIR / f"{prefix}_{data_date}.pdf").resolve()
        with TemporaryDirectory(dir=OUTDIR) as tmp:
            draft = Path(tmp) / "brief.pdf"
            asyncio.run(render(html, draft))
            with draft.open("rb") as generated:
                if generated.read(5) != b"%PDF-":
                    raise ValueError("渲染未产出有效的 PDF 文件")
            draft.replace(out)
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"日报生成失败：{exc}", file=sys.stderr)
        return 2
    print(("历史预览｜" if preview else "") + tone_line)
    print("今日操作：" + actions[0])
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
