# -*- coding: utf-8 -*-
"""
锂价日报 PDF 版 —— 读 facts.json 生成定版格式的 PDF 简报。

用法: python3 brief_pdf.py [--previous-only | --current-only | --no-collect]
  默认采集当日，未齐时仅用已核实上一交易日；--no-collect 只渲染历史预览。
  产出: ~/workspace/lithium-report/briefs/锂价日报_<数据日>.pdf
  stdout 三行：定调行 / 今日操作首条 / PDF 绝对路径（供定时任务拼消息用）。
"""
import argparse
from contextlib import closing
from copy import deepcopy
import asyncio
import os
import shutil
import sqlite3
import json
import sys
import subprocess
from html import escape
from tempfile import TemporaryDirectory
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from daily_brief import collect, fmt_pct, fmt_price, FACTS  # noqa: E402
from brief_core import report_date, make_summary, is_current_mover, quote_coverage, coverage_line, beijing_today, positive  # noqa: E402

from brief_history import Archive, complete, iso
from brief_trend import chart, weekly_delta
from work.scripts.product_catalog import WEEKLY
from work.scripts.build_facts import trend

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
tr { break-inside: avoid; }
.notice { color:#713c12; background:#fff4e7; border-left:2pt solid #c67b2e;
          padding:1.1mm 2.2mm; margin:0 0 2mm; font-size:9pt; font-weight:700; }
.trend { width:28mm; text-align:right; }
.spark { display:inline-flex; align-items:center; justify-content:flex-end; gap:1.2mm; }
.spark svg { width:19mm; height:3.7mm; vertical-align:middle; color:#187485; }
.spark polyline { fill:none; stroke:currentColor; stroke-width:1.15; stroke-linejoin:round; }
.spark circle { fill:currentColor; }
.spark small, .nochart { font-size:6.8pt; color:#556368; min-width:6.5mm; }

th { text-align: left; color:#14505e; border-bottom: 1pt solid #14505e; padding: 1mm 1.5mm; }
td { border-bottom: .4pt solid #e3e7e8; padding: .78mm 1.5mm; white-space: nowrap; }
td.n { text-align: right; font-variant-numeric: tabular-nums; }
tr.sec td { background: #eef3f4; font-weight: 700; color:#14505e; padding-top: 1.6mm;
            border-bottom: .6pt solid #cfdde1; }
.down { color: #1e7d46; } .up { color: #b3372f; } .flat { color:#888; }
.weekly-title { color:#14505e; font-size:10.2pt; line-height:1.25; margin:2.8mm 0 .8mm;
                 break-after:avoid; }
.weekly-desc { color:#556368; margin:0 0 1mm; font-size:7.4pt; break-after:avoid; }
.weekly th { background:#eff6f7; }
.weekly td { padding-top:.85mm; padding-bottom:.85mm; }
.weekly td small { display:inline; margin-left:1.1mm; font-size:6.8pt; color:#556368; }
.weekly-block { break-inside:avoid; }
.stale { color:#999; font-size: 7.8pt; }
.foot { margin-top: 3mm; color:#999; font-size: 7.8pt; }
"""


def cls(v):
    if v is None or v == 0:
        return "flat"
    return "up" if v > 0 else "down"


def build_html(f, *, preview=False, window=None, fallback=False, run_day=None, weekly_bases=None):
    data_date = report_date(f)
    if window:
        f = deepcopy(f)
        _, _, obs, sessions = window
        for item in f["items"]:
            if item["品种"] in WEEKLY:
                continue
            points = dict(obs.get((item["品种"], item.get("单位")), {}))
            if item.get("报价日") == data_date and positive(item.get("均价")):
                points[data_date] = item["均价"]
            # A missing known session stops a streak or comparison; never
            # retain an earlier summary computed from a wider/uncertain history.
            tail = []
            for stamp in sorted(set(sessions) | {data_date}, reverse=True):
                if stamp not in points:
                    break
                tail.append((stamp, points[stamp]))
            item["trend"] = trend(list(reversed(tail)))
    tone_line, actions, basis_note = make_summary(f, data_date)
    action_title = "历史行情参考" if preview else ("上交易日报价解读" if fallback else "今日操作")
    if preview:
        actions = ["仅供核对历史数据和版式，不作当前采购建议。"]
    elif fallback:
        actions = ["当日报价尚未确认齐全。以下为上一交易日行情，仅作参考，待当日报价与结算核实后再作采购决定。"]
    origin = f"｜{escape(f.get('meta', {}).get('source_note', ''))}" if f.get('meta', {}).get('source_note') else ""
    notice = (f'<p class="notice">上一交易日版｜生成日 {run_day}｜全部日频报价取自 {data_date}，不是今日行情</p>'
              if fallback else "")
    window_note = (f"趋势窗口：{window[0]:%m-%d} 至 {window[1]:%m-%d}（30 个自然日）。"
                   "日频 X/Y 为实际点数/档案内已知交易日；缺日断线。周频按实际报价日打点，不补齐。"
                   if window else "无历史价格存档。")
    coverage = coverage_line(quote_coverage(f["items"], data_date)[0])
    movers = sorted((it for it in f["items"]
                     if it["品种"] not in WEEKLY and is_current_mover(it, data_date)),
                    key=lambda it:(-abs(it["涨跌幅_pct"]), it["品种"]))
    mover_names = "；".join(f"{it['品种']} {fmt_pct(it['涨跌幅_pct'])}" for it in movers[:3])
    if len(movers) > 3:
        mover_names += f"；其余 {len(movers)-3} 项见日频表"


    by_sector = {}
    weeklies = []
    for it in f["items"]:
        if it["品种"] in WEEKLY:
            weeklies.append(it)
        else:
            by_sector.setdefault(it["板块"], []).append(it)
    sectors = [s for s in SECTOR_ORDER if s in by_sector]
    sectors += [s for s in by_sector if s not in SECTOR_ORDER]

    rows = []
    for sec in sectors:
        rows.append(f'<tr class="sec"><td colspan="5">{escape(sec)}</td></tr>')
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
                f'<td class="n {cls(t5)}">{fmt_pct(t5)}</td>'
                f'<td class="trend">{chart(it, window, data_date)}</td></tr>')
    weekly_rows = []
    for group in SECTOR_ORDER:
        for it in weeklies:
            if it["板块"] != group:
                continue
            delta, baseline = weekly_delta(it, (weekly_bases or {}).get(it["品种"]))
            base_label = baseline[5:] if baseline and baseline[:4] == data_date[:4] else baseline
            baseline_label = f"<small>对比 {escape(base_label)}</small>" if baseline else ""
            quoted = it.get("报价日")
            valid = bool(quoted and positive(it.get("均价")) and quoted <= data_date)
            weekly_rows.append(
                f"<tr><td>{escape(it['品种'])}</td>"
                f"<td>{escape(quoted[5:]) if valid else '—'}</td>"
                f'<td class="n">{escape(fmt_price(it["均价"], it["单位"])) if valid else "—"}</td>'
                f'<td class="n {cls(delta)}">{fmt_pct(delta) if valid else "—"}{baseline_label if valid else ""}</td>'
                f'<td class="trend">{chart(it, window, data_date)}</td></tr>')
    weekly_table = (f'<section class="weekly-block"><h2 class="weekly-title">周更报价 · {len(weeklies)} 项</h2>'
                    '<p class="weekly-desc">最新价和对比只用已核实的同品种、同单位报价；旧库数据仅作趋势参考。</p>'
                    '<table class="weekly"><thead><tr><th>品类</th><th>报价日</th>'
                    '<th class="n" style="text-align:right">最新报价</th>'
                    '<th style="text-align:right">较上次</th><th class="trend">30 天实报点</th></tr></thead>'
                    f'<tbody>{"".join(weekly_rows)}</tbody></table></section>') if weekly_rows else ""
    label = "（历史预览，请勿发送）" if preview else ("（上一交易日版）" if fallback else "")
    html = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>锂价日报 {data_date}{label}</title><style>{CSS}</style></head><body>
<h1>锂价日报 · {data_date[5:]}{label}</h1>
<div class="sub">数据日 {data_date}｜SMM 现货报价｜{coverage}{origin}</div>
{notice}<p class="tone">{tone_line}</p>
<div class="box"><div class="bt">{action_title}</div><ol>{''.join(f'<li>{a}</li>' for a in actions)}</ol></div>
{f'<p class="movers">异动（单日 ≥3%）：{escape(mover_names)}</p>' if movers else ''}
<table><thead><tr><th>品类</th><th style="text-align:right">价格</th>
<th style="text-align:right">日涨跌</th><th style="text-align:right">近5日</th><th class="trend">30 天价格趋势</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
{weekly_table}
<p class="foot">口径：均价取 SMM 报价区间中值；基差率＝（现货－同日结算价）÷现货。{escape(basis_note)} 换月前后不可当作同一合约比较。周频单列实际报价日；「—」表示缺数据。{window_note}</p>
</body></html>"""
    return html, tone_line, actions


async def render(html, out):
    from playwright.async_api import Error as BrowserError, async_playwright
    async with async_playwright() as pw:
        try:
            b = await pw.chromium.launch(executable_path=os.getenv("SMM_CHROMIUM_EXECUTABLE") or None)
        except BrowserError as exc:
            raise RuntimeError("Chromium 无法启动，请检查 Playwright 与已安装的浏览器") from exc
        pg = await b.new_page()
        await pg.set_content(html, wait_until="load")
        title = await pg.title()
        await pg.pdf(path=str(out), format="A4", print_background=True,
                     display_header_footer=True,
                     header_template='<div style="height:0"></div>',
                     footer_template=f'<div style="width:100%;font-size:7pt;color:#777;text-align:center">{escape(title)} · <span class="pageNumber"></span> / <span class="totalPages"></span></div>',
                     margin={"top": "13mm", "bottom": "14mm", "left": "14mm", "right": "14mm"})
        await b.close()
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        with out.open("rb") as stream:
            pages = PdfReader(stream).pages
            if len(pages) != 2 or any(abs(float(p.mediabox.width)-595.28) > 2
                                      or abs(float(p.mediabox.height)-841.89) > 2 for p in pages):
                raise ValueError("版式校验未通过：日报必须是 2 页 A4，不发布草稿")
    except PdfReadError as exc:
        raise ValueError("版式校验未通过：PDF 无法完整读取") from exc


def collect_candidate(folder):
    """Keep source writes separate from certified archive and last-known facts."""
    folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".smm-attempt-", dir=folder) as staging:
        staging = Path(staging)
        # The historical DB is never passed to the collector as a write target.
        legacy = folder / "metal_prices.db"
        if legacy.is_file():
            try:
                with closing(sqlite3.connect(legacy.as_uri()+"?mode=ro", uri=True)) as old, \
                     closing(sqlite3.connect(staging / "metal_prices.db")) as new:
                    old.backup(new)
            except sqlite3.Error as exc:
                print(f"旧库无法读取，隔离后仅采当日报价：{exc}", file=sys.stderr)
                (staging / "metal_prices.db").unlink(missing_ok=True)
        # Settlement history is versioned separately from the raw spot DB.
        # Copy into staging for date-aligned prior sessions; copy back only after
        # the candidate passes the live report gate.
        settled = folder / "futures_settle_history.json"
        stage_settled = staging / settled.name
        if settled.is_file():
            shutil.copyfile(settled, stage_settled)
        collect(staging)
        facts = json.loads((staging / "facts.json").read_text(encoding="utf-8"))
        settle_history = json.loads(stage_settled.read_text(encoding="utf-8")) if stage_settled.is_file() else None
        return facts, settle_history


def save_json(value, target):
    with TemporaryDirectory(prefix=".smm-publish-", dir=target.parent) as temp:
        draft = Path(temp) / target.name
        draft.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        draft.replace(target)


def main():
    parser = argparse.ArgumentParser(description="锂价日报：当日齐全版 / 上一交易日版 / 历史预览")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--no-collect", action="store_true", help="只预览工作目录已有事实包")
    modes.add_argument("--previous-only", action="store_true", help="直接读上个交易日完整快照，不联网")
    modes.add_argument("--current-only", action="store_true", help="只生成当天齐全版（正式分发入口）")
    parser.add_argument("--previous-trading-date", help="已核实的上一交易日，用于节假日等特殊日历")
    parser.add_argument("--data-dir", type=Path, help="持久化数据目录（默认 runtime/work/data）")
    parser.add_argument("--output-dir", type=Path, help="PDF 输出目录（默认 runtime/briefs）")
    args = parser.parse_args()
    output_dir = args.output_dir.resolve() if args.output_dir else OUTDIR
    preview = args.no_collect
    run_day = beijing_today()
    folder = args.data_dir.resolve() if args.data_dir else FACTS.parent
    facts_path = folder / "facts.json"
    archive = None
    fallback = args.previous_only
    try:
        if preview:
            f = json.loads(facts_path.read_text(encoding="utf-8"))
            if (folder / "brief_archive.sqlite3").is_file():
                archive = Archive(folder / "brief_archive.sqlite3")
        else:
            archive = Archive(folder / "brief_archive.sqlite3")
            if not args.previous_only:
                try:
                    f, settled = collect_candidate(folder)
                    archive.add_facts(f, source="collection", receipt="当前隔离采集事实包",
                                      ceiling=run_day)
                    report_date(f, live=True)
                    complete(f)
                    if settled is not None:
                        save_json(settled, folder / "futures_settle_history.json")
                    save_json(f, facts_path)
                except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
                    if args.current_only:
                        raise
                    fallback = True
                    print(f"当日未齐，尝试上一交易日：{error}", file=sys.stderr)
            if fallback:
                f = archive.previous(run_day, args.previous_trading_date)
        data_date = complete(f) if fallback else report_date(f, live=not (preview or fallback))
        window = archive.window(data_date) if archive else None
        weekly_bases = None
        if archive:
            updated, weekly_bases = archive.weekly_quotes(f["items"], data_date)
            f = {**f, "items": updated}
        html, tone_line, actions = build_html(f, preview=preview, window=window,
                                               fallback=fallback, run_day=run_day, weekly_bases=weekly_bases)
        output_dir.mkdir(parents=True, exist_ok=True)
        prefix = "预览_锂价日报" if preview else ("上交易日版_锂价日报" if fallback else "锂价日报")
        out = (output_dir / f"{prefix}_{data_date}.pdf").resolve()
        with TemporaryDirectory(dir=output_dir) as tmp:
            draft = Path(tmp) / "brief.pdf"
            asyncio.run(render(html, draft))
            with draft.open("rb") as generated:
                if generated.read(5) != b"%PDF-":
                    raise ValueError("渲染未产出有效的 PDF 文件")
            draft.replace(out)
    except (OSError, ValueError, KeyError, TypeError, ImportError, RuntimeError, subprocess.TimeoutExpired, sqlite3.Error) as exc:
        print(f"日报生成失败：{exc}", file=sys.stderr)
        return 2
    print(("历史预览｜" if preview else (f"上一交易日版（数据日 {data_date}）｜" if fallback else "")) + tone_line)
    print(("历史参考：" if preview else ("行情参考：" if fallback else "今日操作：")) + actions[0])
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
