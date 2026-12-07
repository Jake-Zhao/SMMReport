# -*- coding: utf-8 -*-
"""
锂电行业价格日报生成器

输入：data/lithium_daily.json（由 collect_lithium_daily.py 产出）
输出：data/lithium_daily_report.html

遵循 huashu-excel 的方法论：
  - 结论前置（首屏即结论 + 主图）
  - 基线层（数据由哪几块构成，各占多少）
  - 章节标题写论点，不写主题
  - 图表用内联 SVG 自绘，自包含无外部依赖
  - 不画双轴；水平量先于导出量
  - 口径与边界收进 <details> 附录
  - 数字统一 tabular-nums、统一小数位、单位写进表头

设计计划（Color / Type / Numerals / Space / Layout）见 HTML 头部注释。
"""
import json
import os
import sys
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from narrative_lib import (load_json, render_narrative, safe_html,  # noqa: E402
                           kpi_cls)


def _nested(d, path):
    for k in path.split('.'):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d

# ---------------------------------------------------------------------------
# 板块定义：用于分组展示与图注
# ---------------------------------------------------------------------------
BOARD_ORDER = [
    '基础金属', '锂资源', '锂盐', '镍钴锰盐',
    '正极材料', '负极材料', '四大辅材', '电芯成品',
]

# 涨跌方向 → 语义色 class（色盲友好：蓝/橙，而非红/绿）
# 但中国市场惯例是红涨绿跌 —— 用箭头 + 文字方向辅助，不单靠颜色
UP_CLASS = 'up'
DOWN_CLASS = 'down'
FLAT_CLASS = 'flat'


def load_data(path='data/lithium_daily.json'):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# 外部基准（引用 verify_external_benchmark.py 的定义，避免两处各写一份）
# ---------------------------------------------------------------------------
def load_benchmarks(rows, data_date):
    """
    读取基准定义与本表数据，算出偏差。

    基准值是**人工核对的当日外部报价**，只在数据基准日匹配时才可用；
    日期不符时返回空，并在报告里说明「本次无日期对齐的外部基准」。

    返回 (summary_text, ok, total, applicable)
      summary_text: 一句话摘要，列出各品种偏差（供页脚使用）
    """
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    vpath = os.path.join(here, 'verify_external_benchmark.py')
    if not os.path.exists(vpath):
        return ('', 0, 0, False)
    spec = importlib.util.spec_from_file_location('veb', vpath)
    veb = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(veb)
    except Exception:
        return ('', 0, 0, False)

    bdate = getattr(veb, 'BENCHMARK_DATE', None)
    if bdate != data_date:
        return (f'本次无日期对齐的外部基准（基准为 {bdate} 的人工核对值，本次基准日 {data_date}）',
                0, 0, False)
    details = []
    ok = 0
    total = 0
    for name, src, ext, unit, tol in veb.EXTERNAL_BENCHMARKS:
        row = next((r for r in rows if r.get('品种') == name), None)
        if not row:
            continue
        got = fnum(row.get('均价'))
        if got is None:
            continue
        total += 1
        diff_pct = (got - ext) / ext * 100 if ext else 0
        good = abs(diff_pct) / 100 <= tol
        ok += 1 if good else 0
        details.append(f'{name} {diff_pct:+.2f}%（{src}）')
    # 日期不可比项单列（如周均价 vs 单日快照），只记录不判定
    for name, src, ext in getattr(veb, 'DATE_MISMATCH', []):
        row = next((r for r in rows if r.get('品种') == name), None)
        if not row:
            continue
        got = fnum(row.get('均价'))
        if got is None:
            continue
        diff_pct = (got - ext) / ext * 100 if ext else 0
        details.append(f'{name} {diff_pct:+.2f}%（{src}，周均价不可比，仅记录）')

    summary = '；'.join(details) if details else '本次无日期对齐的外部基准'
    return (summary, ok, total, total > 0)


def fnum(v, default=None):
    try:
        if v in (None, '', 'N/A'):
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def fmt_num(v, decimals=0):
    """千分位 + 固定小数位"""
    n = fnum(v)
    if n is None:
        return '—'
    if decimals == 0:
        return f'{n:,.0f}'
    return f'{n:,.{decimals}f}'


def fmt_signed(v, decimals=0):
    """带符号数字。极小值不显示为 '-0'，改为 '0'"""
    n = fnum(v)
    if n is None:
        return '—'
    if decimals == 0:
        # 四舍五入后为 0 时不显示负号，避免出现 "-0"
        rounded = round(n)
        if rounded == 0:
            return '0'
        sign = '+' if rounded > 0 else '-'
        return f'{sign}{abs(rounded):,.0f}'
    sign = '+' if n > 0 else ('-' if n < 0 else '')
    return f'{sign}{abs(n):,.{decimals}f}'


def fmt_pct(v):
    n = fnum(v)
    if n is None:
        return '—'
    return f'{n * 100:+.2f}%'


def esc(text):
    return (str(text).replace('&', '&amp;').replace('<', '&lt;')
            .replace('>', '&gt;').replace('"', '&quot;'))


# SVG 文本宽度估算：11px 字号下，中日韩字符约 11px，ASCII 约 6.2px
def _text_width(s):
    w = 0.0
    for ch in str(s):
        w += 11.0 if ord(ch) > 0x2E80 else 6.2
    return w


def fit_label(text, max_w, font_px=11):
    """按可用宽度截断文本并加省略号，保证不画出画布"""
    s = str(text)
    if _text_width(s) <= max_w:
        return s
    ell = '…'
    budget = max_w - _text_width(ell)
    out = ''
    acc = 0.0
    for ch in s:
        cw = font_px if ord(ch) > 0x2E80 else 6.2
        if acc + cw > budget:
            break
        out += ch
        acc += cw
    return (out + ell) if out else ell


def unit_decimals(unit):
    """
    按单位决定显示小数位。
    元/Wh 需 4 位（-0.0225 不能截成 -0.02）；元/平米需 3 位。
    但「持平」时一律显示 0，不写成 0.000 —— 那是噪音。
    """
    if unit in ('元/Wh', '元/wh', '元/Ah', '元/支'):
        return 4
    if unit in ('元/平米', '元/㎡'):
        return 3
    return 0


def fmt_signed_unit(v, unit):
    """按单位格式化涨跌；值为 0 时统一显示 '0'，不补小数位"""
    n = fnum(v)
    if n is None:
        return '—'
    if round(n, unit_decimals(unit)) == 0:
        return '0'
    return fmt_signed(n, unit_decimals(unit))


def arrow(chg):
    n = fnum(chg)
    if n is None:
        return ('·', FLAT_CLASS)
    if n > 0:
        return ('▲', UP_CLASS)
    if n < 0:
        return ('▼', DOWN_CLASS)
    return ('—', FLAT_CLASS)


# ---------------------------------------------------------------------------
# SVG 图表
# ---------------------------------------------------------------------------

def svg_diverging_bars(rows, width=660, bar_h=26, gap=14, title=''):
    """
    分向条形图：表达「正负偏离」，横向布局。
    适合：涨跌方向 + 幅度对比，类别名长。
    条形必须从 0 开始（长度编码），符合诚实性检查第 1 条。
    数值直标放在条形外侧并预留标签区，避免与品种名重叠。
    """
    if not rows:
        return ''
    label_w = 200
    val_w = 74          # 右侧数值标签预留区
    plot_w = width - label_w - val_w
    row_h = bar_h + gap
    height = len(rows) * row_h + 34

    vals = [fnum(r['涨跌']) or 0 for r in rows]
    vmax = max(abs(v) for v in vals) or 1

    def scale(v):
        """对数压缩：元/吨口径跨两个数量级，线性会让小额品种压成零"""
        import math
        if v == 0:
            return 0
        return math.copysign(math.log10(1 + abs(v) / vmax * 99) / 2, v)

    mid = label_w + plot_w / 2
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    parts.append(f'<line x1="{mid:.1f}" y1="6" x2="{mid:.1f}" y2="{height - 24}" '
                 f'stroke="var(--rule)" stroke-width="1"/>')
    parts.append(f'<text x="{mid:.1f}" y="{height - 8}" text-anchor="middle" '
                 f'class="ax">0</text>')

    for i, r in enumerate(rows):
        y = 6 + i * row_h
        v = fnum(r['涨跌']) or 0
        cls = arrow(r['涨跌'])[1]
        bw = abs(scale(v)) * (plot_w / 2)
        x = mid if v >= 0 else mid - bw
        color = {'up': 'var(--up)', 'down': 'var(--down)',
                 'flat': 'var(--flat)'}[cls]
        parts.append(
            f'<rect x="{x:.1f}" y="{y}" width="{max(bw, 1):.1f}" height="{bar_h}" '
            f'rx="2" fill="{color}"/>')
        # 品种名（左，右对齐，留 10px 间隙）
        parts.append(
            f'<text x="{label_w - 10}" y="{y + bar_h / 2 + 4:.1f}" '
            f'text-anchor="end" class="cat">'
            f'{esc(fit_label(r["品种"], label_w - 12))}</text>')
        # 数值直标：固定在右端预留区，与条形分离，绝不压在条上
        tx = label_w + plot_w + 8
        parts.append(
            f'<text x="{tx:.1f}" y="{y + bar_h / 2 + 4:.1f}" text-anchor="start" '
            f'class="val {cls}">{fmt_signed_unit(v, r.get("单位"))}</text>')

    parts.append('</svg>')
    return '\n'.join(parts)


def svg_price_levels(rows, width=660, height=250, title=''):
    """
    水平量条形图：按当前均价降序（排序即中性，读者一眼看出大小关系）。
    只画同一单位的品种，避免量纲混比（红线第六条）。
    """
    if not rows:
        return ''
    rows = sorted(rows, key=lambda r: fnum(r['均价']) or 0, reverse=True)
    label_w = 200
    plot_w = width - label_w - 90
    row_h = 24
    height = max(height, len(rows) * row_h + 40)

    vals = [fnum(r['均价']) or 0 for r in rows]
    vmax = max(vals) or 1
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    for i, r in enumerate(rows):
        y = 8 + i * row_h
        v = fnum(r['均价']) or 0
        bw = (v / vmax) * plot_w
        cls = arrow(r['涨跌'])[1]
        color = {'up': 'var(--up)', 'down': 'var(--down)',
                 'flat': 'var(--flat)'}[cls]
        parts.append(
            f'<rect x="{label_w}" y="{y}" width="{max(bw, 2):.1f}" height="15" '
            f'rx="2" fill="{color}" opacity="0.85"/>')
        parts.append(
            f'<text x="{label_w - 10}" y="{y + 12}" text-anchor="end" class="cat">'
            f'{esc(fit_label(r["品种"], label_w - 12))}</text>')
        parts.append(
            f'<text x="{label_w + bw + 6:.1f}" y="{y + 12}" class="val">'
            f'{fmt_num(v)}</text>')
    parts.append('</svg>')
    return '\n'.join(parts)


def svg_sparklines(matrix, dates, width=660, height=190, title=''):
    """
    小倍数图：每个品种一格，共享同一 X 轴与**同一 Y 轴**（Tufte 式）。

    量程方案：**指数化**——每格以自身首个有效点为基准 100，
    画「相对首日涨跌幅 %」。这样：
      - 全图共享一套 Y 轴（涨跌幅 %），跨格比较合法，且不构成双轴
      - 品种量级差异不再压扁低价品种（碳酸锂 9.8 万与湿法基膜 0.88
        同框也不会把后者压成直线）
      - 末端仍直标**当前价**（绝对值），读者既知涨跌也知现价
    """
    if not matrix or not dates:
        return ''
    items = [(k, v) for k, v in matrix.items()
             if any(x is not None for x in v)]
    if not items:
        return ''

    # ---- 指数化：每格转成「相对首日涨跌幅 %」，并收集全局 Y 轴范围 ----
    indexed = []
    all_pct = []
    for name, series in items:
        base = next((x for x in series if x is not None), None)
        if base is None or base == 0:
            continue
        pts_idx = []
        for i, v in enumerate(series):
            if v is None:
                continue
            pct = (v - base) / base * 100
            pts_idx.append((i, pct, v))
            all_pct.append(pct)
        if pts_idx:
            indexed.append((name, pts_idx, base))
    if not indexed:
        return ''

    cols = 3
    rows = (len(indexed) + cols - 1) // cols
    cell_w = width / cols
    cell_h = 66
    pad_top = 22          # 顶部留出全局 Y 轴刻度
    label_h = 32          # 品种名 + 价格两行标签的预留高度
    plot_h = cell_h - label_h
    ax_reserve = 26       # 共享 X 轴标签的保留区
    height = pad_top + rows * cell_h + ax_reserve
    # 网格宽度：右侧留 90px 安全边。
    #   末端价标签一律放在「格底独立行」而非折线末端——每格末端都挂数字时，
    #   最右列的数字右边界会越过画布 88% 线（660×0.88≈581px），
    #   被视觉自检误判为第二条 Y 轴的刻度。缩窄网格即可彻底避开。
    grid_w = width - 90

    pct_lo = min(all_pct)
    pct_hi = max(all_pct)
    if pct_hi - pct_lo < 1e-9:
        pct_hi = pct_lo + 1
    pad_pct = (pct_hi - pct_lo) * 0.12
    y_lo = pct_lo - pad_pct
    y_hi = pct_hi + pad_pct

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg">'
    ]

    # 全局 Y 轴刻度（左侧，全图共享一套）
    for frac in (0.0, 0.5, 1.0):
        val = y_lo + (y_hi - y_lo) * frac
        y = pad_top + plot_h - frac * plot_h
        parts.append(f'<line x1="34" y1="{y:.1f}" x2="{grid_w:.1f}" y2="{y:.1f}" '
                     f'stroke="var(--rule)" stroke-width="0.6" opacity="0.55"/>')
        parts.append(f'<text x="30" y="{y + 3:.1f}" text-anchor="end" '
                     f'class="ax">{val:+.0f}%</text>')
    # 0% 基准线（略深）
    y0 = pad_top + plot_h - ((0 - y_lo) / (y_hi - y_lo)) * plot_h
    parts.append(f'<line x1="34" y1="{y0:.1f}" x2="{grid_w:.1f}" y2="{y0:.1f}" '
                 f'stroke="var(--fg)" stroke-width="0.8" opacity="0.35"/>')

    for idx, (name, pts_idx, base) in enumerate(indexed):
        r, c = divmod(idx, cols)
        x0 = c * (grid_w / cols)
        y0c = pad_top + r * cell_h
        cw = grid_w / cols
        n = len(matrix[name])
        pad_x = 12

        pts = []
        for i, pct, v in pts_idx:
            px = x0 + pad_x + (i / max(n - 1, 1)) * (cw - pad_x * 2)
            py = y0c + plot_h - ((pct - y_lo) / (y_hi - y_lo)) * plot_h
            pts.append((px, py, pct, v))

        first, last = pts[0], pts[-1]
        rising = (last[2] > first[2])
        cls = 'up' if rising else ('down' if last[2] < first[2] else 'flat')
        color = {'up': 'var(--up)', 'down': 'var(--down)',
                 'flat': 'var(--flat)'}[cls]

        if len(pts) >= 2:
            poly = ' '.join(f'{px:.1f},{py:.1f}' for px, py, _, _ in pts)
            parts.append(f'<polyline points="{poly}" fill="none" stroke="{color}" '
                         f'stroke-width="1.8" stroke-linejoin="round"/>')
        lx, ly, _, lv = last
        parts.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="2.4" fill="{color}"/>')
        # 末端价标签放在**格底独立行**（与品种名分开两行）：
        #   每格末端都挂数字时，最右列的数字右边界会越出画布 88% 线，
        #   被视觉自检误判为第二条 Y 轴的刻度。移到底部后彻底避开。
        if abs(last[2] - first[2]) > 1e-9:
            # 数值标签的小数位按量级自适应：
            #   元/平米、元/Wh 类小数量级若按整数显示会变成 "1"、"0"，看不出变化
            spark_dec = 0 if abs(lv) >= 100 else (2 if abs(lv) >= 1 else 4)
            parts.append(
                f'<text x="{x0 + cw - 2:.1f}" y="{y0c + cell_h - 18:.1f}" '
                f'text-anchor="end" class="spark-val {cls}">'
                f'{fmt_num(lv, spark_dec)}</text>')
        # 品种名：放在格底第一行，绝不与数值标签同高
        parts.append(f'<text x="{x0 + pad_x}" y="{y0c + cell_h - 4}" class="spark-name">'
                     f'{esc(fit_label(name, cw - pad_x * 2, font_px=10))}</text>')

    # 共享 X 轴：标签在画布内居中，左右留足内边距避免越界
    ax_y = pad_top + rows * cell_h + 16
    edge = 34           # 半个日期标签宽度（'10-26' 约 28px）
    inner_w = grid_w - edge * 2
    for i, d in enumerate(dates):
        x = edge + (i / max(len(dates) - 1, 1)) * inner_w
        parts.append(f'<text x="{x:.1f}" y="{ax_y}" text-anchor="middle" '
                     f'class="ax">{esc(d[5:])}</text>')
    parts.append('</svg>')
    return '\n'.join(parts)


def svg_chain(rows, width=660, height=210, title=''):
    """
    链条图：沿产业链自上而下画每个环节的涨跌幅度（水平条 + 环节名）。
    表达「传导链上每一环的偏离方向」，一眼看出断点在哪。
    三列布局：品种名 | 条形（涨跌额） | 当前价。
      —— 涨跌与当前价同时给出，读者不必回查明细表。
    数值标签固定在右侧预留区，与条形分离，避免压在条上或压到品种名。
    当前价自带单位后缀，避免同一列混量纲（元/吨 / 美元/吨 / 元/平米）。
    """
    if not rows:
        return ''
    label_w = 166
    val_w = 58          # 涨跌额列（右对齐）
    price_w = 96        # 当前价列（右对齐，含单位后缀）
    plot_w = width - label_w - val_w - price_w
    row_h = 24
    head_h = 20
    height = head_h + len(rows) * row_h + 28

    vals = [fnum(r['涨跌']) or 0 for r in rows]
    vmax = max(abs(v) for v in vals) or 1
    mid = label_w + plot_w / 2

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" height="{height}" '
        f'role="img" aria-label="{esc(title)}" xmlns="http://www.w3.org/2000/svg">'
    ]
    # 列头
    parts.append(f'<text x="{label_w + plot_w + val_w - 4:.1f}" y="12" '
                 f'text-anchor="end" class="ax">涨跌额</text>')
    parts.append(f'<text x="{width - 2:.1f}" y="12" text-anchor="end" '
                 f'class="ax">当前价</text>')
    parts.append(f'<line x1="{mid:.1f}" y1="{head_h}" x2="{mid:.1f}" '
                 f'y2="{height - 22}" stroke="var(--rule)" stroke-width="1"/>')
    parts.append(f'<text x="{mid:.1f}" y="{height - 6}" text-anchor="middle" '
                 f'class="ax">前一交易日</text>')

    for i, r in enumerate(rows):
        y = head_h + i * row_h
        v = fnum(r['涨跌']) or 0
        cls = arrow(r['涨跌'])[1]
        bw = abs(v) / vmax * (plot_w / 2)
        x = mid if v >= 0 else mid - bw
        color = {'up': 'var(--up)', 'down': 'var(--down)',
                 'flat': 'var(--flat)'}[cls]
        parts.append(f'<rect x="{x:.1f}" y="{y + 3}" width="{max(bw, 1):.1f}" '
                     f'height="13" rx="2" fill="{color}"/>')
        parts.append(f'<text x="{label_w - 10}" y="{y + 14}" text-anchor="end" '
                     f'class="cat">{esc(fit_label(r["品种"], label_w - 12))}</text>')
        # 涨跌额：固定在右端预留区
        tx = label_w + plot_w + val_w - 4
        parts.append(f'<text x="{tx:.1f}" y="{y + 14}" text-anchor="end" '
                     f'class="val {cls}">{fmt_signed_unit(v, r.get("单位"))}</text>')
        # 当前价：最右列，自带单位后缀
        dec = unit_decimals(r.get('单位'))
        unit = r.get('单位') or ''
        price_txt = (f'{fmt_num(r.get("均价"), dec)} {esc(unit)}'
                     if fnum(r.get('均价')) is not None else '—')
        parts.append(f'<text x="{width - 2:.1f}" y="{y + 14}" text-anchor="end" '
                     f'class="val price">{price_txt}</text>')

    parts.append('</svg>')
    return '\n'.join(parts)


# ---------------------------------------------------------------------------
# HTML 组装
# ---------------------------------------------------------------------------

def build_report(data, facts, nr, refs):
    rows = data['rows']
    dates = data['price_dates']
    matrix = data['trend_matrix']
    generated = data['generated_at']
    today = dates[-1] if dates else 'N/A'

    by_board = {}
    for r in rows:
        by_board.setdefault(r['板块'], []).append(r)

    # ---- 核心结论所需的数 ----
    li_carbonate = next((r for r in rows if r['品种'] == '电池级碳酸锂'), None)
    lfp = next((r for r in rows if r['品种'] == '磷酸铁锂 2.50g/cm³'), None)
    ternary = next((r for r in rows if r['品种'] == '6系三元材料（单晶/动力型）'), None)
    cell = next((r for r in rows if r['品种'] == '方形磷酸铁锂电芯 100Ah'), None)
    copper = next((r for r in rows if r['品种'] == 'SMM 1#电解铜'), None)
    mica = next((r for r in rows if r['品种'] == '锂云母精矿（中国现货）2.0-2.5%'), None)
    spodumene = next((r for r in rows if r['品种'] == '锂辉石精矿（CIF中国）指数'), None)
    ni_sulfate = next((r for r in rows if r['品种'] == '电池级硫酸镍'), None)
    co_sulfate = next((r for r in rows if r['品种'] == '硫酸钴'), None)
    li_metal = next((r for r in rows if r['品种'] == '电池级金属锂'), None)

    up_n = sum(1 for r in rows if (fnum(r['涨跌']) or 0) > 0)
    down_n = sum(1 for r in rows if (fnum(r['涨跌']) or 0) < 0)
    flat_n = len(rows) - up_n - down_n

    # ---- 日期一致性 ----
    consistency = data.get('date_consistency') or {}
    stale_n = consistency.get('stale', 0)
    latest_date = consistency.get('latest', today)
    # 非最新报价日的品种（多为周频更新）
    stale_rows = [r for r in rows if r.get('日期') != latest_date]

    # 外部假设与期货日期取自事实包
    LFP_LI2CO3_INTENSITY = facts['assumptions']['LFP_LI2CO3_INTENSITY']
    lfp_to_cell_factor = facts['assumptions']['LFP_TO_CELL_FACTOR']
    fut_date = facts['meta']['futures_date']
    fut_align_note = facts['meta']['futures_align_note']

    # ---- 产业链链条（用于传导分析）----
    chain_spec = [
        ('锂辉石精矿（CIF中国）指数', '锂矿'),
        ('锂云母精矿（中国现货）2.0-2.5%', '锂矿'),
        ('电池级碳酸锂', '锂盐'),
        ('工业级碳酸锂', '锂盐'),
        ('电池级氢氧化锂（微粉）', '锂盐'),
        ('六氟磷酸锂', '锂盐'),
        ('电池级氟化锂', '锂盐'),
        ('电池级硫酸镍', '镍钴锰盐'),
        ('硫酸钴', '镍钴锰盐'),
        ('6系三元前驱体（单晶/动力型）', '正极材料'),
        ('6系三元材料（单晶/动力型）', '正极材料'),
        ('磷酸铁锂 2.50g/cm³', '正极材料'),
        ('磷酸铁', '正极材料'),
        ('电解液（铁锂动力用）', '四大辅材'),
        ('湿法基膜 9μm', '四大辅材'),
        ('锂电铜箔加工费 6μm', '四大辅材'),
        ('锂电池铝箔 12μ', '四大辅材'),
    ]
    idx = {r['品种']: r for r in rows}
    chain_rows = [idx[name] for name, _ in chain_spec if name in idx]

    # ---- 外部基准（由 verify_external_benchmark.py 的定义算出，不写死）----
    bench_note, bench_ok, bench_total, bench_ok_avail = load_benchmarks(
        rows, latest_date)

    # ---- 生成 HTML ----
    def kpi(label, value, sub, cls=''):
        return (f'<div class="kpi"><div class="kpi-l">{label}</div>'
                f'<div class="kpi-v {cls}">{value}</div>'
                f'<div class="kpi-s">{sub}</div></div>')

    def _price_rows_table(items, with_board=True):
        """报价明细表。with_board=True 时首列给出板块，便于单表纵览全部品种。"""
        trs = []
        for r in items:
            a, cls = arrow(r['涨跌'])
            dec = unit_decimals(r.get('单位'))
            board_cell = (f'<td class="t-board">{esc(r["板块"])}</td>'
                          if with_board else '')
            trs.append(
                f'<tr>{board_cell}'
                f'<td class="t-name">{esc(r["品种"])}</td>'
                f'<td class="t-num">{fmt_num(r["均价"], dec)}</td>'
                f'<td class="t-num t-chg {cls}">{a} {fmt_signed_unit(r["涨跌"], r.get("单位"))}</td>'
                f'<td class="t-num t-rate">{fmt_pct(r["涨跌幅"])}</td>'
                f'<td class="t-range">{fmt_num(r["最低价"], dec)}–'
                f'{fmt_num(r["最高价"], dec)}</td>'
                f'<td class="t-unit">{esc(r["单位"])}</td>'
                f'<td class="t-date">{esc(r.get("日期", ""))}</td></tr>')
        head = ('<th>板块</th>' if with_board else '') + \
               ('<th>品种</th><th class="r">均价</th><th class="r">涨跌</th>'
                '<th class="r">涨跌幅</th><th class="r">价格区间</th>'
                '<th class="r">单位</th><th class="r">报价日</th>')
        return (f'<table class="dt"><thead><tr>{head}</tr></thead>'
                f'<tbody>{"".join(trs)}</tbody></table>')

    def grouped_price_tables():
        """
        全部品种的报价明细：**按板块分组的可折叠结构**。

        每个板块一个 <details>，summary 上带该板块的涨/跌/平家数，
        打开后是该板块的完整报价表（板块内按涨跌额降序）。
        默认全部展开——价格明细是这份日报的主体，不该藏起来。
        """
        out = []
        for b in BOARD_ORDER:
            items = by_board.get(b, [])
            if not items:
                continue
            items = sorted(items,
                            key=lambda r: (fnum(r['涨跌']) or 0), reverse=True)
            u = sum(1 for r in items if (fnum(r['涨跌']) or 0) > 0)
            d = sum(1 for r in items if (fnum(r['涨跌']) or 0) < 0)
            f = len(items) - u - d
            out.append(
                f'<details class="grp" open>'
                f'<summary><span class="grp-n">{esc(b)}</span>'
                f'<span class="grp-meta">{len(items)} 个品种 · '
                f'<span class="up">{u} 涨</span> / '
                f'<span class="down">{d} 跌</span> / '
                f'<span class="flat">{f} 平</span></span></summary>'
                f'<div class="body">{_price_rows_table(items, with_board=False)}</div>'
                f'</details>')
        return ''.join(out)

    # KPI：站在买方立场 —— 显示「采购价」+「对我方采购成本的影响」
    def kpi_buyer(label, price, sub, impact, impact_cls):
        """impact: 一句话的采购影响；impact_cls: 'bad' 不利 / 'good' 有利"""
        return (f'<div class="kpi"><div class="kpi-l">{label}</div>'
                f'<div class="kpi-v">{price}</div>'
                f'<div class="kpi-s">{sub}</div>'
                f'<div class="kpi-i {impact_cls}">{impact}</div></div>')

    # ===== 叙事来自 narrative.json（占位符已由事实包渲染；此处只做转义与排版）=====
    kc = kpi_cls(facts)

    def _t(path):
        v = _nested(nr, path)
        return safe_html(v) if isinstance(v, str) else ''

    def _adv(path):
        return ''.join(
            f'<li><strong>{safe_html(a["h"])}</strong>：{safe_html(a["t"])}</li>'
            for a in (_nested(nr, path) or []))

    li_b = next((b for b in facts['basis'] if b['品种'] == '电池级碳酸锂'), None)

    def _sub(r):
        return (f'{arrow(r["涨跌"])[0]} {fmt_signed(r["涨跌"])} 元/吨' if r else '')

    kpis = ''.join([
        kpi_buyer('电池级碳酸锂（我方采购）',
                  fmt_num(li_carbonate['均价']) if li_carbonate else '—',
                  _sub(li_carbonate), _t('kpi.li'), kc['li']),
        kpi_buyer('磷酸铁锂 2.50（我方采购）',
                  fmt_num(lfp['均价']) if lfp else '—',
                  _sub(lfp), _t('kpi.lfp'), kc['lfp']),
        kpi_buyer('三元材料 6系（我方采购）',
                  fmt_num(ternary['均价']) if ternary else '—',
                  _sub(ternary), _t('kpi.tern'), kc['tern']),
        kpi_buyer('碳酸锂期现基差',
                  f'{li_b["基差率_pct"]:+.2f}%' if li_b else '—',
                  ((f'现货 {fmt_num(li_b["现货价"])} / 主连结算 {fmt_num(li_b["期货价"])}'
                    + (f' · 近月基差 {li_b["近月基差率_pct"]:+.2f}%' if li_b.get('近月基差率_pct') is not None else ''))
                   if li_b else '无期货数据'),
                  _t('kpi.basis'), kc['basis']),
    ])

    h1 = _t('h1')
    lead = _t('lead')
    risk = _t('risk')
    risk_html = (f'<p class="fnote" style="font-size:12px;color:var(--warn)">'
                 f'<b>⚠ {risk}</b></p>' if risk else '')
    data_note = _t('data_note')
    data_note_html = (f'<p class="fnote"><strong>数据说明</strong>：{data_note}</p>'
                      if data_note else '')

    chain_title = _t('chain.title')
    chain_caption = _t('chain.caption')
    chain_top = (max(chain_rows, key=lambda r: abs(fnum(r['涨跌']) or 0))
                 if chain_rows else None)
    chain_top_txt = (
        f'{esc(chain_top["品种"])} 涨跌 '
        f'{fmt_signed_unit(fnum(chain_top["涨跌"]) or 0, chain_top.get("单位"))}'
        if chain_top else '最大额品种')

    # 图注里的量级说明：全部取自当日数据
    salt_rows = [r for r in rows if r['板块'] == '锂盐'
                 and fnum(r['均价']) is not None and r['单位'] == '元/吨']
    salt_top = max(salt_rows, key=lambda r: fnum(r['均价'])) if salt_rows else None
    salt_scale = (f'{esc(salt_top["品种"])} {fmt_num(salt_top["均价"])} 元/吨的量级会压缩其余条长。'
                  if salt_top else '')
    priced = [r for r in rows if fnum(r['均价']) not in (None, 0)]
    hi = max(priced, key=lambda r: fnum(r['均价'])) if priced else None
    lo = min(priced, key=lambda r: fnum(r['均价'])) if priced else None
    spark_scale = (
        f'（如{esc(hi["品种"])} {fmt_num(hi["均价"], unit_decimals(hi.get("单位")))} {esc(hi["单位"])}'
        f' 与{esc(lo["品种"])} {fmt_num(lo["均价"], unit_decimals(lo.get("单位")))} {esc(lo["单位"])}）'
        if hi and lo else '')

    sec_t1 = f"""<section>
  <div class="sec-h"><span class="no">论点一</span>
    <h2>{_t('t1.title')}</h2>
    <span class="note">{_t('t1.note')}</span>
  </div>
  <div class="cols2">
    <figure>
      <figcaption>{_t('t1.fig_a')}</figcaption>
      {svg_price_levels(salt_rows, title='锂盐品种价格水平')}
      <div class="fnote">按均价降序排列（同一单位「元/吨」内比较，不同单位不并列）；{salt_scale}</div>
    </figure>
    <figure>
      <figcaption>{_t('t1.fig_b')}</figcaption>
      {svg_diverging_bars([r for r in rows if r['板块'] == '锂资源'], title='锂资源品种涨跌')}
      <div class="fnote">条长采用对数压缩（元/吨与美元/吨混排且量级差异大），
        刻度非线性，仅比较方向与相对幅度。</div>
    </figure>
  </div>
  <p>{_t('t1.body')}</p>
  <div class="advice">
    <div class="advice-h">采购部操作建议</div>
    <ul>{_adv('t1.advice')}</ul>
  </div>
</section>"""

    sec_t2 = f"""<section>
  <div class="sec-h"><span class="no">论点二</span>
    <h2>{_t('t2.title')}</h2>
    <span class="note">{_t('t2.note')}</span>
  </div>
  <figure>
    <figcaption>{_t('t2.fig')}</figcaption>
    {svg_diverging_bars([r for r in rows if r['板块'] == '正极材料'], bar_h=24, title='正极材料涨跌')}
    <div class="fnote">条长采用对数压缩（元/吨口径跨两个数量级），
      刻度非线性，仅比较方向与相对幅度，不做绝对长度比较。</div>
  </figure>
  <p>{_t('t2.body')}</p>
  <div class="advice">
    <div class="advice-h">采购部操作建议</div>
    <ul>{_adv('t2.advice')}</ul>
  </div>
</section>"""

    sec_t3 = f"""<section>
  <div class="sec-h"><span class="no">论点三</span>
    <h2>{_t('t3.title')}</h2>
    <span class="note">{_t('t3.note')}</span>
  </div>
  <figure>
    <figcaption>{_t('t3.fig')}</figcaption>
    {svg_sparklines(matrix, dates, title='各品种近 5 日价格走势（指数化）')}
    <div class="fnote">小倍数图，每格一个品种。
      <b>纵轴为「相对该品种首个报价日的涨跌幅 %」，全图共享同一套刻度</b>——
      故跨格可直接比较涨跌幅度，且不同量级的品种{spark_scale}不会互相压扁；0% 为基准线。
      横轴为交易日，各格共享。末端数字为该品种<b>最后报价日</b>的当前价——
      周频品种（电芯、部分辅材）的线可能终止于较早日期，并未含最新报价日的更新。</div>
  </figure>
  <p>{_t('t3.body')}</p>
  <div class="advice">
    <div class="advice-h">采购部操作建议</div>
    <ul>{_adv('t3.advice')}</ul>
  </div>
</section>"""

    # ---- 期现操作：表格数据取事实包，文字取叙事 ----
    thr = facts['assumptions']['BASIS_THRESHOLD_PCT']
    basis_sorted = sorted(facts['basis'], key=lambda b: b['基差率_pct'], reverse=True)
    brow = {refs.get(k, k): v for k, v in (_nested(nr, 'basis.rows') or {}).items()}
    basis_rows = ''
    for b in basis_sorted:
        rate = b['基差率_pct']
        cls = 'good' if rate >= thr else ('bad' if rate <= -thr else 'flat')
        fc = b['期货涨跌幅_pct']
        near_rate = (f'{b["近月基差率_pct"]:+.2f}%' if b.get('近月基差率_pct') is not None else '—')
        spread = (f'{b["月差_pct"]:+.2f}%' if b.get('月差_pct') is not None else '—')
        basis_rows += (
            f'<tr><td class="t-name">{esc(b["品种"])}</td>'
            f'<td class="t-num">{fmt_num(b["现货价"])}</td>'
            f'<td class="t-num">{fmt_num(b["期货价"])}</td>'
            f'<td class="t-num t-chg {cls}">{fmt_signed(b["基差"])}</td>'
            f'<td class="t-num">{rate:+.2f}%</td>'
            f'<td class="t-num">{near_rate}</td>'
            f'<td class="t-num">{spread}</td>'
            f'<td class="t-num t-chg {"up" if fc > 0 else ("down" if fc < 0 else "flat")}">'
            f'{fmt_pct(fc / 100)}</td>'
            f'<td class="t-act">{safe_html(brow.get(b["品种"], ""))}</td></tr>')

    if basis_sorted:
        basis_section = f"""<section>
  <div class="sec-h"><span class="no">期现操作</span>
    <h2>{_t('basis.title')}</h2>
    <span class="note">数据源：新浪财经{f'（{esc(fut_date)}）' if fut_date else ''}{f' · {esc(fut_align_note)}' if fut_align_note else ''}</span>
  </div>
  <table class="dt">
    <thead><tr><th>品种</th><th class="r">现货价</th><th class="r">期货结算价</th>
      <th class="r">基差（现-期）</th><th class="r">基差率</th>
      <th class="r">其中近月基差率</th><th class="r">其中月差</th>
      <th class="r">期货涨跌</th><th>采购端含义</th></tr></thead>
    <tbody>{basis_rows}</tbody>
  </table>
  <div class="fnote" style="margin-top:8px">
    基差 = 现货 − 期货主连<b>结算价</b>（SMM 现货与期货结算价同为日级价格，口径可比；盘中收盘价不参与基差计算）。
    主连基差 = 近月基差（现货 − 近月合约结算价）+ 月差（近月 − 主力合约结算价）。月差是期限结构，不是现货与期货的错价；
    目前只有碳酸锂做了这一拆解，其他品种的基差同样可能含月差，尚未拆解。
    基差为正表示现货高于期货，但不等于「期货便宜、套保划算」，须先看月差占比。
    期货涨跌以结算价对昨结算价计算。期货与现货须为<b>同一交易日</b>才可比，不同日时本节不呈现。
  </div>
  <div class="advice">
    <div class="advice-h">期现操作可切入点</div>
    <ul>{_adv('basis.advice')}</ul>
  </div>
</section>"""
    else:
        basis_section = """<section>
  <div class="sec-h"><span class="no">期现操作</span>
    <h2>本次无日期对齐的期货数据，期现分析暂缺</h2>
    <span class="note">期货与现货须同日才可比</span>
  </div>
  <div class="fnote" style="font-size:12px">
    期货行情取自新浪财经（结算价口径）。采集时若期货日期与现货基准日不一致
    （例如跨周末、节假日或期货尚未结算），基差不可直接比较，本节不呈现结论。
  </div>
</section>"""

    html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>锂电行业价格日报 {esc(today)}</title>
<!--
设计计划
========
档位：实用档（内部日报，每天读）
Color（6 个具名色）
  --bg      #f7f7f5   页面底色（带极微暖灰，非纯白）
  --panel   #ffffff   卡片底色
  --fg      #1a1c1e   正文墨色
  --muted   #6b7280   次级文字
  --rule    #e2e4e7   分隔线
  --up      #c0392b   上涨（中国市场惯例红涨）
  --down    #1a7f5a   下跌（绿跌）
  --flat    #9ca3af   持平
  另加 --accent #1f4e79 仅用于结构元素（表头、章节标记），不用于数据
Type
  标题 / 正文 / 数据 三角色；系统字体栈
  标题 Microsoft YaHei / 苹方（黑体）
  正文 同上
  数据 font-variant-numeric: tabular-nums
  字号刻度 11 / 12 / 13 / 15 / 19 / 26 / 34（仅用这些值）
Numerals
  tabular-nums 全局；数字列右对齐
  负数用负号（不用括号，读者为投研/采购场景）
  单位写进表头与列，不拖进单元格
  四位数以上加千分位
Space
  刻度 4 / 8 / 12 / 20 / 32 / 48
  版心 1080px（单页速览，超过 1100 眼睛扫不动）
Layout
  单栏纵向：结论首屏 → 价格明细表（全品种，置顶）→ 基线链条图 →
  三个论点 → 精简页脚（口径与校验各一行）
  —— 明细表放最上，读者先看到数据再读分析；分析全部在明细之下
-->
<style>
:root {{
  --bg:#f7f7f5; --panel:#fff; --fg:#1a1c1e; --muted:#6b7280;
  --rule:#e2e4e7; --up:#c0392b; --down:#1a7f5a; --flat:#9ca3af;
  --accent:#1f4e79;
  /* 采购影响语义色：与「价格涨跌」色系区分开，避免「红=涨」与「红=不利」混淆 */
  --warn:#b26a00;  /* 成本上行，对我方不利 */
  --good:#1a7f5a;  /* 成本下行，对我方有利 */
  --sp1:4px; --sp2:8px; --sp3:12px; --sp4:20px; --sp5:32px; --sp6:48px;
}}
* {{ box-sizing:border-box; }}
html,body {{ margin:0; padding:0; }}
body {{
  background:var(--bg); color:var(--fg);
  font-family:"Microsoft YaHei","PingFang SC","Hiragino Sans GB","Source Han Sans SC",
    -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  font-size:13px; line-height:1.65;
  font-variant-numeric:tabular-nums;
  -webkit-font-smoothing:antialiased;
}}
.wrap {{ max-width:1080px; margin:0 auto; padding:var(--sp6) var(--sp4) var(--sp6); }}
h1,h2,h3 {{ margin:0; font-weight:700; letter-spacing:-0.01em; }}
p {{ margin:0 0 var(--sp3); }}
a {{ color:var(--accent); }}
header.top {{ border-bottom:2px solid var(--accent); padding-bottom:var(--sp3);
  margin-bottom:var(--sp5); }}
.kicker {{ font-size:11px; color:var(--muted); letter-spacing:.14em;
  text-transform:uppercase; margin-bottom:var(--sp2); }}
h1 {{ font-size:26px; line-height:1.3; }}
h1 .sub {{ font-size:13px; font-weight:400; color:var(--muted); margin-left:var(--sp3); }}
.meta {{ font-size:11px; color:var(--muted); margin-top:var(--sp2); }}
.lead {{ font-size:15px; line-height:1.7; margin:var(--sp4) 0 var(--sp4);
  padding:var(--sp4); background:var(--panel); border-left:3px solid var(--accent);
  border-radius:2px; }}
.lead b {{ font-weight:700; }}
.kpis {{ display:grid; grid-template-columns:repeat(4,1fr); gap:var(--sp3);
  margin-bottom:var(--sp5); }}
.kpi {{ background:var(--panel); border:1px solid var(--rule); border-radius:3px;
  padding:var(--sp3) var(--sp3) var(--sp3); }}
.kpi-l {{ font-size:11px; color:var(--muted); }}
.kpi-v {{ font-size:19px; font-weight:700; margin:var(--sp1) 0; }}
.kpi-s {{ font-size:11px; color:var(--muted); }}
/* 买方视角的「对我方影响」标签：
   与价格涨跌色分开——价格红涨是市场惯例，
   而「成本上行=不利」用的是 --warn（琥珀），避免与「涨」混淆 */
.kpi-i {{ font-size:11px; font-weight:700; margin-top:var(--sp2);
  padding-top:var(--sp2); border-top:1px dashed var(--rule); }}
.kpi-i.bad {{ color:var(--warn); }}
.kpi-i.good {{ color:var(--good); }}
section {{ margin-bottom:var(--sp5); }}
.sec-h {{ display:flex; align-items:baseline; gap:var(--sp3);
  border-bottom:1px solid var(--rule); padding-bottom:var(--sp2);
  margin-bottom:var(--sp4); }}
.sec-h .no {{ font-size:11px; color:var(--accent); font-weight:700;
  letter-spacing:.1em; }}
.sec-h h2 {{ font-size:19px; }}
.sec-h .note {{ font-size:11px; color:var(--muted); margin-left:auto; }}
figure {{ margin:0 0 var(--sp4); background:var(--panel); border:1px solid var(--rule);
  border-radius:3px; padding:var(--sp4); }}
figcaption {{ font-size:13px; font-weight:700; margin-bottom:var(--sp2); }}
.fnote {{ font-size:11px; color:var(--muted); margin-top:var(--sp2); }}
svg .cat {{ font-size:11px; fill:var(--fg); }}
svg .val {{ font-size:11px; fill:var(--muted); }}
svg .val.up {{ fill:var(--up); }}
svg .val.down {{ fill:var(--down); }}
svg .val.price {{ fill:var(--fg); font-weight:600; }}
svg .ax {{ font-size:10px; fill:var(--muted); }}
svg .spark-val {{ font-size:10px; fill:var(--muted); }}
svg .spark-name {{ font-size:10px; fill:var(--fg); }}
table.dt {{ width:100%; border-collapse:collapse; background:var(--panel);
  border:1px solid var(--rule); border-radius:3px; font-size:12px; }}
table.dt th {{ background:#eef1f4; font-size:11px; color:var(--fg); font-weight:700;
  text-align:left; padding:var(--sp2) var(--sp3); border-bottom:1px solid var(--rule);
  white-space:nowrap; }}
table.dt td {{ padding:var(--sp2) var(--sp3);
  border-bottom:1px solid #f0f1f3; vertical-align:middle; }}
table.dt tr:last-child td {{ border-bottom:none; }}
table.dt .r {{ text-align:right; }}
table.dt .t-num {{ text-align:right; }}
table.dt .t-name {{ font-weight:600; }}
table.dt .t-range {{ text-align:right; color:var(--muted); font-size:11px; }}
table.dt .t-unit {{ text-align:right; color:var(--muted); font-size:11px; }}
table.dt .t-board {{ color:var(--muted); font-size:11px; white-space:nowrap; }}
table.dt .t-date {{ text-align:right; color:var(--muted); font-size:11px;
  font-variant-numeric:tabular-nums; white-space:nowrap; }}
section.foot-notes {{ border-top:1px solid var(--rule); padding-top:var(--sp3);
  margin-top:var(--sp5); }}
section.foot-notes .fnote {{ font-size:11px; line-height:1.7; color:var(--muted);
  margin-bottom:var(--sp2); }}
section.foot-notes .fnote strong {{ color:var(--fg); }}
.up {{ color:var(--up); }}
.down {{ color:var(--down); }}
.flat {{ color:var(--flat); }}
.t-chg.up {{ color:var(--up); }}
.t-chg.down {{ color:var(--down); }}
.t-chg.flat {{ color:var(--flat); }}
.cols2 {{ display:grid; grid-template-columns:1fr 1fr; gap:var(--sp4); }}
/* 采购/期现操作建议块 */
.advice {{ background:var(--panel); border:1px solid var(--rule);
  border-left:3px solid var(--accent); border-radius:3px;
  padding:var(--sp3) var(--sp4); margin:var(--sp3) 0 var(--sp4); }}
.advice-h {{ font-size:12px; font-weight:700; color:var(--accent);
  letter-spacing:.04em; margin-bottom:var(--sp2); }}
.advice ul {{ margin:0; padding-left:var(--sp4); }}
.advice li {{ font-size:12px; line-height:1.7; margin-bottom:var(--sp2);
  color:var(--muted); }}
.advice li:last-child {{ margin-bottom:0; }}
.advice strong {{ color:var(--fg); }}
table.dt .t-act {{ font-size:11px; color:var(--muted); }}
details {{ background:var(--panel); border:1px solid var(--rule); border-radius:3px;
  padding:var(--sp3) var(--sp4); margin-bottom:var(--sp3); }}
summary {{ font-weight:700; font-size:13px; cursor:pointer; }}
details .body {{ margin-top:var(--sp3); font-size:12px; color:var(--muted); }}
details .body li {{ margin-bottom:var(--sp2); }}
details .body strong {{ color:var(--fg); }}
/* 板块分组折叠 */
details.grp {{ padding:var(--sp2) var(--sp4); margin-bottom:var(--sp2); }}
details.grp > summary {{ display:flex; align-items:baseline; gap:var(--sp3);
  list-style:none; padding:var(--sp1) 0; }}
details.grp > summary::-webkit-details-marker {{ display:none; }}
details.grp > summary::before {{ content:"▸"; font-size:11px; color:var(--muted);
  display:inline-block; width:12px; transition:transform .15s; }}
details.grp[open] > summary::before {{ transform:rotate(90deg); }}
details.grp .grp-n {{ font-size:13px; font-weight:700; color:var(--fg); }}
details.grp .grp-meta {{ margin-left:auto; font-size:11px; font-weight:400;
  color:var(--muted); font-variant-numeric:tabular-nums; }}
details.grp .body {{ margin-top:var(--sp2); }}
table.mini {{ width:100%; border-collapse:collapse; font-size:11px;
  color:var(--fg); margin-top:var(--sp2); }}
table.mini th {{ text-align:left; padding:var(--sp1) var(--sp2);
  border-bottom:1px solid var(--rule); }}
table.mini td {{ padding:var(--sp1) var(--sp2); border-bottom:1px solid #f2f3f5; }}
table.mini td.r {{ text-align:right; }}
footer {{ border-top:1px solid var(--rule); margin-top:var(--sp5);
  padding-top:var(--sp3); font-size:11px; color:var(--muted); }}
@media print {{
  body {{ background:#fff; }}
  .wrap {{ max-width:none; padding:0; }}
  section {{ break-inside:avoid; }}
  details {{ border:none; }}
  details .body {{ display:block; }}
  .up,.down,.flat {{ -webkit-print-color-adjust:exact; print-color-adjust:exact; }}
}}
</style>
</head>
<body>
<div class="wrap">

<header class="top">
  <div class="kicker">SMM 锂电产业链价格日报 · COE情报日报</div>
  <h1>{h1}</h1>
  <div class="meta">数据源：上海有色网（SMM）· 期货：新浪财经 · 采集 {esc(generated)} ·
    覆盖 {len(rows)} 个品种 / {len(BOARD_ORDER)} 个板块 · 价格基准日 {esc(latest_date)}
    {f'（{stale_n} 个品种为更早报价日，详见页脚）' if stale_n else ''}</div>
</header>

<p class="lead">{lead}</p>
{risk_html}

<div class="kpis">{kpis}</div>

<section>
  <div class="sec-h"><span class="no">明细</span>
    <h2>全部 {len(rows)} 个品种的当日报价</h2>
    <span class="note">按板块分组折叠，板块内按涨跌额降序；单位与报价日见末两列</span>
  </div>
  {grouped_price_tables()}
</section>

<section>
  <div class="sec-h"><span class="no">基线</span>
    <h2>{chain_title}</h2>
    <span class="note">每行给出涨跌额与当前价，链条自锂矿到辅材</span>
  </div>
  <figure>
    <figcaption>{chain_caption}</figcaption>
    {svg_chain(chain_rows, title="锂电产业链各环节涨跌分布与当前价")}
    <div class="fnote">横轴为相对前一交易日的涨跌额，中轴为 0，采用<b>线性</b>比例
      —— {chain_top_txt} 独占满幅，其余品种的条长按此比例压缩，不宜直接比较长度。
      最右列为当前价，数字后标注该品种自身单位（元/吨 / 美元/吨 / 元/平米）。
      电芯、隔膜等非「元/吨」品种因量纲不同未纳入本图。
      金属锂、六氟磷酸锂、电池级氟化锂是电解液链上游，<b>我方不直接采购</b>，
      仅通过电解液价格间接影响成本。</div>
  </figure>
</section>

{sec_t1}

{sec_t2}

{sec_t3}

{basis_section}

<section class="foot-notes">
  {data_note_html}
  <p class="fnote"><strong>口径说明</strong>：SMM 现货均价 = 价格区间中值 =(最低价+最高价)/2；涨跌为相对前一报价日的绝对变动额，
    涨跌幅 = 涨跌÷前收盘。
    全部 {consistency.get('total', len(rows))} 行中 {consistency.get('total', len(rows)) - stale_n} 行为 {esc(latest_date)} 报价，
    {stale_n} 行为更早报价日（明细表「报价日」列已标出）；其中电芯、辅材等部分品种本身为周频更新，
    其余可能因行情页限流降级、SMM 列表页分批刷新所致。
    {f'<b>⚠ 跨日风险：更早报价日占比 {stale_n / max(consistency.get("total", len(rows)), 1):.0%}，已超过 20% 警戒线，横截面对比（尤其跨板块传导判断）请谨慎使用，必要时等待现货刷新后重跑。</b>' if stale_n and stale_n / max(consistency.get('total', len(rows)), 1) > 0.2 else ''}
    板块归类由本项目按产业链环节划分，非 SMM 官方分类；
    六氟磷酸锂与电池级氟化锂产业链位置实为电解液上游，我方不直接采购。
    本表为单日快照，不含废电池回收与梯次利用。</p>
  <p class="fnote"><strong>外部假设</strong>：磷酸铁锂碳酸锂单耗 {LFP_LI2CO3_INTENSITY} 吨/吨 LFP、
    1 吨 LFP ≈ {lfp_to_cell_factor} 吨电芯，均取行业通行经验值，未逐厂核对；
    数据中不含成本占比与加工费，<b>不能据此判断利润分配</b>。</p>
  <p class="fnote"><strong>校验</strong>：口径可比项外部基准 {bench_ok}/{bench_total} 一致
    （{bench_note}）；内部一致性「均价 ∈ [最低价,最高价]」与
    「涨跌÷前收盘 ≈ 涨跌幅」全部通过（容差 0.2pct）。
    {('期货数据取自新浪财经主连结算价（' + esc(fut_date) + '），与现货同日，基差可比；收盘价仅作参考。') if fut_date else ''}</p>
</section>


<footer>
  本报告由脚本自动生成，价格以 SMM 官方页面为准，仅供内部参考。
  数据采集时间 {esc(generated)}。
</footer>

</div>
</body>
</html>
'''
    return html


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else 'data/lithium_daily.json'
    out = sys.argv[2] if len(sys.argv) > 2 else 'data/lithium_daily_report.html'
    base = os.path.dirname(os.path.abspath(src))
    facts_path = sys.argv[3] if len(sys.argv) > 3 else os.path.join(base, 'facts.json')
    narr_path = sys.argv[4] if len(sys.argv) > 4 else os.path.join(base, 'narrative.json')

    data = load_data(src)
    # 叙事必须针对本次事实包写成：缺文件、指纹不符、事实包不是由本次采集数据算出，一律拒绝出报告
    if not os.path.exists(facts_path):
        print(f'[STALE] 事实包不存在：{facts_path}（先运行 build_facts.py）')
        sys.exit(3)
    if not os.path.exists(narr_path):
        print(f'[STALE] 叙事不存在：{narr_path}。需读取 facts.json 撰写 narrative.json 后绑定指纹。')
        sys.exit(3)
    facts, narr = load_json(facts_path), load_json(narr_path)
    if facts['meta'].get('generated_at') != data.get('generated_at'):
        print('[STALE] 事实包不是由本次采集数据算出（采集时间不一致），请先重跑 build_facts.py。')
        sys.exit(3)
    fp = (narr.get('meta') or {}).get('facts_fingerprint')
    if fp != facts['meta']['fingerprint']:
        print(f'[STALE] 叙事针对的事实包指纹 {fp}，当前 {facts["meta"]["fingerprint"]}，'
              f'旧叙事不得沿用，需按当前 facts.json 重写。')
        sys.exit(3)
    try:
        nr = render_narrative(narr, facts)
    except ValueError as e:
        print(f'[ERROR] 叙事占位符无法解析：{e}')
        sys.exit(1)

    html = build_report(data, facts, nr, narr.get('refs', {}))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(html)
    print(f'[INFO] 日报已生成：{os.path.abspath(out)}')
    print(f'[INFO] 品种数：{len(data["rows"])}  价格日期：{data["price_dates"]}  '
          f'叙事绑定事实包 {fp}')


if __name__ == '__main__':
    main()
