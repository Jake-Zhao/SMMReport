# -*- coding: utf-8 -*-
"""
锂电行业价格日报 — 统一价格采集脚本

采集范围（四大板块）：
    A. 基础金属      —— 电解铜、电解铝、电解镍、电解钴、铅、锌、锡
    B. 锂电上游资源  —— 锂辉石、锂云母精矿、磷锂铝石
    C. 锂电中游材料  —— 碳酸锂、氢氧化锂、硫酸镍/钴/锰、六氟磷酸锂、
                        磷酸铁锂、三元材料/前驱体、磷酸铁、PVDF、负极石墨
    D. 锂电四大辅材  —— 电解液、隔膜、铜箔、铝箔
    E. 电芯与成品    —— 方形磷酸铁锂/三元电芯

数据来源：
    基础金属   https://www.smm.com.cn/price          （HTML 解析）
    锂电材料   https://new-energy.smm.cn/            （__NEXT_DATA__ 解析）

输出：
    data/lithium_daily.csv    宽表：每行一个「日期 × 品种」，含最新价/涨跌/区间/近5日
    data/lithium_daily.xlsx   同上 + 多 sheet（汇总 / 分板块 / 近5日走势矩阵）
    data/lithium_daily.json   结构化输出，供日报生成脚本消费

用法：
    python collect_lithium_daily.py
    python collect_lithium_daily.py --no-xlsx
"""
import os
import csv
import json
import time
import argparse
from datetime import datetime

import database
import smm_newenergy as ne

# ---------------------------------------------------------------------------
# 目标品种清单
#   分组名 → [(显示名, SMM品种ID, 规格)]
#   ID 与规格来自 new-energy.smm.cn 的 tableData，用于精确匹配
# ---------------------------------------------------------------------------
GROUPS = [
    ('基础金属', [
        ('SMM 1#电解铜', None, None),          # 来自基础金属页，按名称匹配
        ('SMM A00铝', None, None),
        ('SMM 1#电解镍', None, None),
        ('SMM 1#铅锭', None, None),
        ('SMM 0#锌锭', None, None),
        ('SMM 1#锡', None, None),
    ]),
    ('锂资源', [
        ('锂辉石精矿（CIF中国）指数', '201906260003', 'Li₂O:5.5%-6.2%'),
        ('非洲锂辉石精矿（CIF中国）指数', '202501100001', 'Li2O:6%'),
        ('锂云母精矿（中国现货）1.5-2.0%', '202005210116', 'Li₂O:1.5%-2.0%'),
        ('锂云母精矿（中国现货）2.0-2.5%', '202005210117', 'Li₂O:2.0%-2.5%'),
        ('磷锂铝石（中国现货）6-7%', '202302030003', 'Li₂O:6%-7%'),
        ('磷锂铝石（中国现货）7-8%', '202302030004', 'Li₂O:7%-8%'),
    ]),
    ('锂盐', [
        ('电池级碳酸锂', '201102250059', 'Li₂CO₃≥99.5%'),
        ('工业级碳酸锂', '201905160001', 'Li₂CO₃≥99.2%'),
        ('电池级氢氧化锂（粗颗粒）', '201102250281',
         'LiOH·H₂O含量至少56.5%，磁性异物含量至多0.00002%，符合 GB/26008-2020'),
        ('电池级氢氧化锂（微粉）', '202106020003',
         'LiOH·H₂O含量至少56.5%，磁性异物含量至多0.00002%，符合 GB/26008-2020'),
        ('工业级氢氧化锂', '202005200001',
         'LiOH·H₂O含量至少56.5%，符合 GB/T 8766-2013'),
        ('六氟磷酸锂', '202110220001', 'LiPF₆≥99.95%，中国产'),
        ('电池级氟化锂', '202307040006', 'LiF≥99.95%'),
        ('电池级金属锂', '202601050004', 'Li含量至少99.9%，符合 GB/T 4369-2015'),
    ]),
    ('镍钴锰盐', [
        ('电池级硫酸镍', '201908270001', '镍含量≥22%'),
        ('硫酸钴', '201102250381', 'Co≥20.5%'),
        ('电池级硫酸锰（出厂价）', '201805300001', '锰含量≥32%'),
        ('电解钴（99.8%）', '201102250375', 'Co≥99.8%'),
        ('钴粉（200目/国产）', '201102250186', '200目/国产'),
    ]),
    ('正极材料', [
        ('磷酸铁锂 2.50g/cm³', '201801180001', '粉体压实密度≥2.50g/cm³'),
        ('磷酸铁锂 2.55g/cm³', '202406250014', '粉体压实密度≥2.55g/cm³'),
        ('磷酸铁锂 2.60g/cm³', '202603300011', '粉体压实密度≥2.60g/cm³'),
        ('6系三元材料（单晶/动力型）', '202306150001', '单晶/动力型'),
        ('5系三元材料（单晶/动力型）', '202203280001', '单晶/动力型'),
        ('8系三元材料（多晶/动力型）', '202006100012', '多晶/动力型'),
        ('6系三元前驱体（单晶/动力型）', '202312220004', '单晶/动力型'),
        ('磷酸铁', '202111010002', 'Fe/P:0.96~0.97'),
        ('磷酸锰铁锂', '202406250011', '极片压密≥2.2g/cm³'),
    ]),
    ('负极材料', [
        ('低端动力人造石墨', '202409020004', '比容量340-349mAh/g且充电倍率0-1.5C'),
        ('中端动力人造石墨', '202409020005', '比容量349-355mAh/g且充电倍率1.5-2.5C'),
        ('高端动力人造石墨', '202409020006', '比容量≥355mAh/g且充电倍率>2.5C'),
        ('中端储能人造石墨', '202409020002', '比容量≥345mAh/g且循环≥4000次'),
        ('高端储能人造石墨', '202409020003', '比容量≥350mAh/g且循环≥8000次'),
    ]),
    ('四大辅材', [
        ('电解液（铁锂动力用）', '202401260004', '铁锂动力用'),
        ('电解液（磷酸铁锂用）', '202006100002', '磷酸铁锂用'),
        ('电解液（三元动力用）', '202006100001', '三元动力用'),
        ('湿法基膜 9μm', '202006100007', '9μm'),
        ('湿法涂覆基膜 9μm+3μm', '202006100011', '9μm+3μm'),
        ('干法涂覆基膜 12μm+4μm', '202406250016', '干法12μm基膜+4μm PVDF涂覆隔膜'),
        ('锂电池铝箔 12μ', '202302030007', '12μ'),
        ('锂电池铝箔 15μ', '202302030009', '15μ'),
        ('锂电铜箔加工费 6μm', '202106290001', '6μm，普抗，宽幅为700-1000mm'),
        ('锂电铜箔加工费 4.5μm', '202206290001', '4.5μm,普抗,宽幅为700-1000mm'),
        ('国产锂电级PVDF（铁锂正极用）', '202503310002', '用于铁锂正极材料，中国产'),
        ('国产锂电级PVDF（隔膜用）', '202503310003', '用于隔膜，中国产'),
    ]),
    ('电芯成品', [
        ('方形磷酸铁锂电芯 100Ah', '202105120003', '100Ah'),
        ('方形磷酸铁锂电池 储能280Ah', '202211090001', '储能型，280Ah'),
        ('方形磷酸铁锂电池 储能314Ah', '202405100003', '储能型，314Ah'),
        ('6系方形三元电芯 114Ah', '202405230003', '114Ah'),
    ]),
]

# 基础金属页的匹配名（SMM 名称 → 显示名）
BASE_METAL_MAP = {
    'SMM 1#电解铜': 'SMM 1#电解铜',
    'SMM A00铝': 'SMM A00铝',
    'SMM 1#电解镍': 'SMM 1#电解镍',
    'SMM 1#铅锭': 'SMM 1#铅锭',
    'SMM 0#锌锭': 'SMM 0#锌锭',
    'SMM 1#锡': 'SMM 1#锡',
}

CSV_FIELDS = [
    '日期', '板块', '品种', '规格', '均价', '最低价', '最高价',
    '涨跌', '涨跌幅', '单位', '品种ID',
]


def _num(value):
    try:
        if value in (None, '', 'N/A'):
            return None
        return float(str(value).replace(',', '').strip())
    except (TypeError, ValueError):
        return None


def _split_range(text):
    """把 "109430-109900" 拆成 (最低价, 最高价) 两个数值；失败返回 (None, None)"""
    if not text or text == 'N/A':
        return None, None
    s = str(text).replace(' ', '')
    for sep in ('-', '~'):
        if sep in s:
            a, b = s.split(sep, 1)
            lo, hi = _num(a), _num(b)
            if lo is not None and hi is not None:
                return lo, hi
    v = _num(text)
    return (v, v) if v is not None else (None, None)


def collect_base_metals():
    """采集基础金属价格（来自 www.smm.com.cn/price）"""
    import a1
    rows = a1.fetch_all_metal_prices()
    out = []
    for r in rows:
        name = r.get('品种')
        if name not in BASE_METAL_MAP:
            continue
        # 基础金属页的价格范围形如 "109430-109900"，拆成数值列
        low, high = _split_range(r.get('价格范围'))
        avg = _num(r.get('均价'))
        chg = _num(r.get('涨跌'))
        # 基础金属页只给绝对涨跌额，涨跌幅需由「前收盘 = 均价 - 涨跌」反推
        rate = None
        if avg is not None and chg is not None:
            prev = avg - chg
            if prev > 0:
                rate = chg / prev
        out.append({
            '日期': r.get('日期'),
            '板块': '基础金属',
            '品种': BASE_METAL_MAP[name],
            '规格': '',
            '均价': r.get('均价'),
            '最低价': low,
            '最高价': high,
            '涨跌': r.get('涨跌'),
            '涨跌幅': rate,
            '单位': r.get('单位'),
            '品种ID': '',
        })
    return out


def collect_new_energy(use_exact=True, max_detail=80):
    """
    采集锂电材料价格（来自 new-energy.smm.cn）

    ⚠️ 关键设计：列表页的 renew_date / change_value 是**分批刷新**的。
       抓取当天上午，SMM 只刷新了部分品种的报价日期，其余仍停留在上一个交易日。
       若直接取列表页的 change_value，会把不同日期的涨跌额混在一张「当日快照」里，
       得出不存在的横截面背离。

       因此：默认对每个目标品种访问行情分类页（spot-chart-data），
       取该品种**最新报价日**的精确值（均价按日报口径 =(low+high)/2 还原）。
       列表页仅作为分类/规格/单位等元信息来源。
    """
    rows = ne._dedup_products(ne.fetch_new_energy_prices())
    index = {(r.get('品种ID'), r.get('规格')): r for r in rows}

    # 收集所有目标品种（用于精确取数）
    targets = []
    for group, items in GROUPS:
        if group == '基础金属':
            continue
        for display, product_id, spec in items:
            targets.append((group, display, product_id, spec))

    # ---- 精确取数：逐品种取行情分类页最新报价日 ----
    exact = {}
    if use_exact:
        import os as _os
        wait_sec = int(_os.environ.get('SMM_RATE_WAIT_SEC', '330'))
        wait_max = int(_os.environ.get('SMM_RATE_WAIT_MAX', '2'))
        waits = 0
        done = 0
        recent_fail = []          # 最近连续失败的品种，等限流解除后要重试
        queue = list(targets)
        while queue:
            item = queue.pop(0)
            group, display, product_id, spec = item
            hist = ne.parse_category_history(product_id)
            if hist:
                exact[(product_id, spec)] = hist[-1]
                recent_fail = []
            else:
                recent_fail.append(item)
                # 连续失败说明触发了站点限流（验证码页），继续请求只会加重限流
                if len(recent_fail) >= 5:
                    limited = ne._is_rate_limited(
                        ne.CATEGORY_URL_TPL.format(product_id=product_id))
                    if limited and waits < wait_max:
                        waits += 1
                        print(f'[WARN] 行情分类页触发验证码限流，等待 {wait_sec} 秒后'
                              f'继续（第 {waits}/{wait_max} 次），'
                              f'已取 {len(exact)}/{len(targets)}')
                        time.sleep(wait_sec)
                        queue = recent_fail + queue   # 失败的这几个重新排队
                        recent_fail = []
                        continue
                    print('[WARN] 行情分类页连续失败，判定为限流，'
                          '停止精确取数并降级到列表页')
                    print('[WARN] ⚠ 降级后可能存在跨日数据，请查看日期一致性检查')
                    break
            done += 1
            if done % 10 == 0:
                print(f'[INFO]   精确取数进度：{done}/{len(targets)}')
            time.sleep(1.0)  # 控制请求频率（过快会触发验证码限流）

    out = []
    for group, display, product_id, spec in targets:
        row = index.get((product_id, spec))
        if not row:
            out.append({
                '日期': 'N/A', '板块': group, '品种': display,
                '规格': spec or '', '均价': 'N/A', '最低价': 'N/A',
                '最高价': 'N/A', '涨跌': 'N/A', '涨跌幅': 'N/A',
                '单位': 'N/A', '品种ID': product_id,
            })
            continue

        item = exact.get((product_id, spec))
        if item:
            # 日报口径：均价 =(最低价+最高价)/2，与 SMM 日报一致
            mid = ne.midpoint_price(item.get('最低价'), item.get('最高价'))
            out.append({
                '日期': item['日期'],
                '板块': group,
                '品种': display,
                '规格': row.get('规格', ''),
                '均价': ne._round_like(mid if mid is not None else item['均价'],
                                       row.get('均价')),
                '最低价': item.get('最低价', 'N/A'),
                '最高价': item.get('最高价', 'N/A'),
                '涨跌': item.get('涨跌', 'N/A'),
                '涨跌幅': item.get('涨跌幅', 'N/A'),
                '单位': row.get('单位', 'N/A'),
                '品种ID': product_id,
            })
        else:
            # 降级：列表页（注意其 renew_date 可能是上一交易日）
            out.append({
                '日期': row.get('更新日期', 'N/A'),
                '板块': group,
                '品种': display,
                '规格': row.get('规格', ''),
                '均价': row.get('均价', 'N/A'),
                '最低价': row.get('最低价', 'N/A'),
                '最高价': row.get('最高价', 'N/A'),
                '涨跌': row.get('涨跌', 'N/A'),
                '涨跌幅': row.get('涨跌幅', 'N/A'),
                '单位': row.get('单位', 'N/A'),
                '品种ID': product_id,
            })
    return out


def build_history_matrix(days=5):
    """
    从 SQLite 取近 N 个交易日的均价矩阵，用于走势对比。

    返回 (dates, {品种: [价格...]})
    """
    rows = database.get_all_newenergy_prices()
    base_rows = database.get_all_prices()

    # 品种ID → 显示名
    id_to_display = {}
    for group, items in GROUPS:
        for display, product_id, spec in items:
            if product_id:
                id_to_display[(product_id, spec)] = display

    series = {}
    all_dates = set()

    for r in rows:
        key = (r.get('品种ID', ''), r.get('规格', ''))
        display = id_to_display.get(key)
        if not display:
            continue
        price = _num(r.get('均价'))
        if price is None:
            continue
        series.setdefault(display, {})[r['日期']] = price
        all_dates.add(r['日期'])

    # 基础金属：按名称匹配
    for r in base_rows:
        name = r.get('品种')
        if name not in BASE_METAL_MAP:
            continue
        price = _num(r.get('均价'))
        if price is None:
            continue
        series.setdefault(BASE_METAL_MAP[name], {})[r['日期']] = price
        all_dates.add(r['日期'])

    dates = sorted(all_dates)[-days:]
    matrix = {}
    for display, by_date in series.items():
        matrix[display] = [by_date.get(d) for d in dates]
    return dates, matrix


def export_csv(rows, path='data/lithium_daily.csv'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction='ignore')
        writer.writeheader()
        for r in rows:
            writer.writerow({k: _csv_val(r.get(k)) for k in CSV_FIELDS})
    return len(rows)


def _csv_val(v):
    """
    单元格值规范化：
      - 涨跌幅保留 4 位小数（比例，如 0.0134），避免浮点尾数污染 CSV
      - None → 'N/A'（与锂电材料行保持一致）
      - 其余原样
    """
    if v is None:
        return 'N/A'
    if isinstance(v, float):
        return f'{v:.4f}'
    return v


def export_xlsx(rows, dates, matrix, path='data/lithium_daily.xlsx'):
    """生成 Excel：汇总 sheet + 分板块 sheet + 近5日走势矩阵 sheet"""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("[WARN] 未安装 openpyxl，跳过 XLSX 生成")
        return 0

    wb = Workbook()
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79",
                              fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    head_align = Alignment(horizontal="center", vertical="center")
    data_align = Alignment(horizontal="center", vertical="center")
    thin = Side(style="thin", color="BFBFBF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    widths = {'日期': 12, '板块': 12, '品种': 26, '规格': 32, '均价': 12,
              '最低价': 12, '最高价': 12, '涨跌': 11, '涨跌幅': 10,
              '单位': 10, '品种ID': 14}

    def setup(ws, header, data_rows, numeric_cols=()):
        ws.append(header)
        for i in range(1, len(header) + 1):
            c = ws.cell(row=1, column=i)
            c.font = header_font
            c.fill = header_fill
            c.alignment = head_align
            c.border = border
        ws.row_dimensions[1].height = 22
        for r in data_rows:
            vals = []
            for k in header:
                v = r.get(k, '')
                if k in numeric_cols:
                    n = _num(v)
                    v = n if n is not None else v
                vals.append(v)
            ws.append(vals)
        for i, name in enumerate(header, 1):
            ws.column_dimensions[get_column_letter(i)].width = widths.get(name, 14)
        for r in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(header)):
            for cell in r:
                cell.alignment = data_align
                cell.border = border
        ws.freeze_panes = 'A2'
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions

    # 汇总
    ws = wb.active
    ws.title = '汇总'
    setup(ws, CSV_FIELDS, rows,
          numeric_cols=('均价', '最低价', '最高价', '涨跌', '涨跌幅'))

    # 分板块
    groups = []
    for group, _ in GROUPS:
        if group not in groups:
            groups.append(group)
    for group in groups:
        sub = [r for r in rows if r.get('板块') == group]
        if not sub:
            continue
        name = group[:31]
        if name in wb.sheetnames:
            continue
        setup(wb.create_sheet(title=name), CSV_FIELDS, sub,
              numeric_cols=('均价', '最低价', '最高价', '涨跌', '涨跌幅'))

    # 走势矩阵
    ws_m = wb.create_sheet(title='近5日走势')
    ws_m.append(['板块', '品种'] + dates)
    for i in range(1, 3 + len(dates)):
        c = ws_m.cell(row=1, column=i)
        c.font = header_font
        c.fill = header_fill
        c.alignment = head_align
        c.border = border
    ws_m.row_dimensions[1].height = 22
    name_to_group = {}
    for r in rows:
        name_to_group.setdefault(r['品种'], r.get('板块', ''))
    for display, values in matrix.items():
        ws_m.append([name_to_group.get(display, ''), display] + values)
    ws_m.column_dimensions['A'].width = 12
    ws_m.column_dimensions['B'].width = 26
    for i in range(3, 3 + len(dates)):
        ws_m.column_dimensions[get_column_letter(i)].width = 14
    for r in ws_m.iter_rows(min_row=2, max_row=ws_m.max_row,
                            max_col=2 + len(dates)):
        for cell in r:
            cell.alignment = data_align
            cell.border = border
    ws_m.freeze_panes = 'C2'

    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)
    return len(rows)


def export_json(rows, dates, matrix, path='data/lithium_daily.json',
                consistency=None, futures=None, basis=None, term=None):
    """结构化输出，供日报生成脚本消费"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    payload = {
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'price_dates': dates,
        'rows': rows,
        'trend_matrix': matrix,
        'date_consistency': consistency or {},
        'futures': futures or [],
        'basis': basis or [],
        'term_structure': term or {},
        'groups': [{'name': g, 'items': [
            {'display': d, 'product_id': p, 'spec': s}
            for d, p, s in items]} for g, items in GROUPS],
    }
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return len(rows)


def collect_futures(rows):
    """
    采集期货行情并计算基差。

    电池厂是原材料买方，期现操作的依据是**基差**（现货 - 期货）：
      - 现货升水期货（基差 > 0）→ 期货便宜，买方可用多头套保锁定成本
      - 现货贴水期货（基差 < 0）→ 期货贵，采购端应减少套保敞口
    期货数据来自新浪财经收盘行情，与 SMM 现货同为当日才有可比性。
    """
    try:
        import smm_futures
    except ImportError:
        print('[WARN] 未找到 smm_futures.py，跳过期货采集')
        return [], []
    try:
        futs = smm_futures.fetch_futures()
    except Exception as e:
        print(f'[WARN] 期货行情获取失败：{type(e).__name__}: {e}')
        return [], []
    if not futs:
        print('[WARN] 期货行情为空，跳过期现分析')
        return [], []

    spot_index = {}
    for r in rows:
        try:
            if r.get('均价') not in (None, '', 'N/A'):
                spot_index[r['品种']] = float(r['均价'])
        except (TypeError, ValueError):
            continue

    basis = smm_futures.compute_basis(futs, spot_index)
    print(f'[INFO] 期货行情：{len(futs)} 个品种（{futs[0]["日期"]}），'
          f'可算基差 {len(basis)} 组')
    for b in basis:
        print(f"       {b['品种']:16s} 现货={b['现货价']:>10,.0f} "
              f"期货={b['期货价']:>10,.0f} 基差={b['基差']:>+8,.0f} "
              f"({b['基差率']:+.2f}%)")
    return futs, basis


def check_date_consistency(rows, warn_ratio=0.2):
    """
    体检：检查各品种报价日期是否一致。

    SMM 各品种的报价刷新节奏不同（部分品种当日不更新），
    若把它们混在一张表里当作同一时点的横截面，会得出不存在的对比结论。
    这里统计非最新日期的占比，超过阈值则明确告警。
    """
    from collections import Counter
    counts = Counter(r.get('日期') for r in rows if r.get('日期') not in (None, 'N/A'))
    if not counts:
        return {}
    total = sum(counts.values())
    # 基准日 = 覆盖 >=30% 品种的【最新】报价日。
    # 只取多数派会把「已更新到新一天的那批品种」误判成非最新（早上 SMM 分批刷新时常见）；
    # 但取绝对最新日又会被个别异常行带偏，所以要求至少覆盖 30% 的品种。
    newest_covered = [d for d, n in counts.items() if n / total >= 0.30]
    latest = max(newest_covered) if newest_covered else counts.most_common(1)[0][0]
    if latest != counts.most_common(1)[0][0]:
        print(f'[INFO] 基准日取覆盖 >=30% 品种的最新报价日 {latest}'
              f'（并非品种数最多的日期 {counts.most_common(1)[0][0]}）')
    # 只有早于基准日的才算「滞后」；晚于基准日的是已提前刷新（早盘分批更新），不是滞后
    stale = sum(n for d, n in counts.items() if d < latest)
    ahead = sum(n for d, n in counts.items() if d > latest)
    ratio = stale / total if total else 0
    if ahead:
        print(f'[INFO] {ahead}/{total} 行的报价日晚于基准日 ({latest})，已提前刷新，不计入滞后')

    print(f'[INFO] 报价日期分布：' + '、'.join(
        f'{d}×{n}' for d, n in counts.most_common()))
    if ratio > warn_ratio:
        print(f'[WARN] ⚠ {stale}/{total} 行（{ratio:.0%}）的报价日期不是最新日 '
              f'({latest})，横截面对比存在跨日风险')
    else:
        print(f'[INFO] 日期一致性检查通过：'
              f'{total - stale}/{total} 行为最新报价日 ({latest})')
    return {'latest': latest, 'total': total, 'stale': stale, 'ahead': ahead, 'ratio': ratio}


def main():
    parser = argparse.ArgumentParser(description='锂电行业价格日报 — 统一采集')
    parser.add_argument('--no-xlsx', action='store_true', help='跳过 XLSX 生成')
    parser.add_argument('--days', type=int, default=5, help='走势回溯交易日数')
    parser.add_argument('--no-exact', action='store_true',
                        help='不做逐品种精确取数（更快，但会有跨日风险）')
    parser.add_argument('--out-dir', default='data',
                        help='输出目录（默认 data）')
    args = parser.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    print('[INFO] 采集基础金属价格...')
    base = collect_base_metals()
    print(f'[INFO]   基础金属 {len(base)} 个品种')

    print('[INFO] 采集锂电材料价格...')
    new_en = collect_new_energy(use_exact=not args.no_exact)
    ok = sum(1 for r in new_en if r.get('均价') != 'N/A')
    print(f'[INFO]   锂电材料 {ok}/{len(new_en)} 个品种匹配成功')

    rows = base + new_en

    # ---- 日期一致性体检（防止跨日横截面）----
    consistency = check_date_consistency(rows)

    # 先落库，保证走势矩阵有历史
    try:
        from database import insert_newenergy_prices
        snap = [{
            '日期': r['日期'], '分类': r['板块'], '品种名': r['品种'],
            '规格': r['规格'], '均价': r['均价'], '最低价': r['最低价'],
            '最高价': r['最高价'], '涨跌': r['涨跌'], '涨跌幅': r['涨跌幅'],
            '单位': r['单位'], '品种ID': r['品种ID'],
            '抓取时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        } for r in new_en if r.get('均价') != 'N/A']
        if snap:
            ins, _ = insert_newenergy_prices(snap)
            print(f'[INFO]   写入 SQLite：{ins} 条')
    except Exception as e:
        print(f'[WARN] 写库失败：{type(e).__name__}: {e}')

    # 基础金属同样必须落库，否则历史矩阵缺日，连涨连跌会跨日误算
    try:
        from database import insert_prices
        msnap = [{
            '日期': r['日期'], '品种': r['品种'], '均价': r['均价'],
            '价格范围': f"{r['最低价']}-{r['最高价']}",
            '涨跌': r['涨跌'], '单位': r['单位'],
            '抓取时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        } for r in base if r.get('均价') not in (None, 'N/A')]
        if msnap:
            ins, _ = insert_prices(msnap, source='SMM-LD')
            print(f'[INFO]   基础金属写入 SQLite：{ins} 条')
    except Exception as e:
        print(f'[WARN] 基础金属写库失败：{type(e).__name__}: {e}')

    dates, matrix = build_history_matrix(args.days)

    # ---- 期货行情 + 基差（期现操作用）----
    print('[INFO] 采集期货行情...')
    futures, basis = collect_futures(rows)
    # 期货与现货必须同日才有基差可比性。
    # 期货行情日期可能与现货基准日不同（早上开盘后、周末、节后）→
    # 按现货基准日从日 K 线取当天结算价；日 K 线滞后时用实时行情的结算价。
    if futures:
        spot_date = consistency.get('latest')
        aligned, did = (None, False)
        try:
            import smm_futures
            aligned, did = smm_futures.align_futures_to_spot(futures, spot_date)
        except ImportError:
            pass
        if did and aligned:
            print(f'[INFO] 期货已对齐到现货基准日 {spot_date}'
                  f'（取该日的期货结算价）')
            futures = aligned
            # 重算基差
            spot_index = {}
            for r in rows:
                try:
                    if r.get('均价') not in (None, '', 'N/A'):
                        spot_index[r['品种']] = float(r['均价'])
                except (TypeError, ValueError):
                    continue
            basis = smm_futures.compute_basis(futures, spot_index)
            for b in basis:
                print(f"       {b['品种']:16s} 现货={b['现货价']:>10,.0f} "
                      f"期货={b['期货价']:>10,.0f} 基差={b['基差']:>+8,.0f} "
                      f"({b['基差率']:+.2f}%)")
        else:
            fut_date = futures[0].get('日期')
            if fut_date and spot_date and fut_date != spot_date:
                print(f'[WARN] ⚠ 期货日期 {fut_date} 与现货基准日 {spot_date} 不一致'
                      f'（基准日当天没有可用的期货结算价，无法对齐），'
                      f'基差不可直接比较，本次不做期现分析')
                futures, basis = [], []

    # 期限结构（逐合约结算价）：把现货对主连的基差拆成现期基差 + 月差
    term = {}
    if futures:
        try:
            import smm_futures
            term = smm_futures.fetch_term_structure(consistency.get('latest'))
            for k, v in term.items():
                got = [f"{r['合约']}={r['结算价']:,.0f}{'*' if r['主力'] else ''}" for r in v if r['结算价']]
                print(f'[INFO] 期限结构 {k}（*为主力）：{" ".join(got)}')
        except Exception as e:
            print(f'[WARN] 期限结构获取失败：{type(e).__name__}: {e}')

    out = args.out_dir
    csv_path = os.path.join(out, 'lithium_daily.csv')
    xlsx_path = os.path.join(out, 'lithium_daily.xlsx')
    json_path = os.path.join(out, 'lithium_daily.json')

    n = export_csv(rows, csv_path)
    print(f'[INFO] CSV 导出：{n} 条 -> {csv_path}')
    if not args.no_xlsx:
        n = export_xlsx(rows, dates, matrix, xlsx_path)
        print(f'[INFO] XLSX 导出：{n} 条 -> {xlsx_path}')
    export_json(rows, dates, matrix, json_path, consistency=consistency,
                futures=futures, basis=basis, term=term)
    print(f'[INFO] JSON 导出 -> {json_path}')
    print(f'[INFO] 走势日期：{", ".join(dates) if dates else "N/A"}')
    print('[INFO] 采集完成')


if __name__ == '__main__':
    main()
