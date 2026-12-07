import csv
import os
from database import get_all_prices, get_all_newenergy_prices

FIELD_ORDER = ['日期', '品种', '均价', '价格范围', '涨跌', '单位', '抓取时间']

# 新能源（锂电材料）字段顺序
NE_FIELD_ORDER = ['日期', '分类', '品种名', '规格', '均价', '最低价', '最高价',
                   '涨跌', '涨跌幅', '单位', '品种ID', '抓取时间']

def export_csv(output_path="data/metal_prices.csv"):
    """从 SQLite 导出 CSV（utf-8-sig），返回行数"""
    data = get_all_prices()
    dir_name = os.path.dirname(output_path)
    if dir_name:
        os.makedirs(dir_name, exist_ok=True)
    with open(output_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=FIELD_ORDER, extrasaction='ignore')
        writer.writeheader()
        for row in data:
            writer.writerow({k: row.get(k, '') for k in FIELD_ORDER})
    return len(data)

def export_xlsx(output_path="data/metal_prices.xlsx"):
    """从 SQLite 导出 XLSX：汇总 + 按日期分表，首行冻结、自动筛选、列宽"""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("未安装 openpyxl，跳过 XLSX 生成")
        return 0

    data = get_all_prices()
    # 按日期分组
    by_date = {}
    for row in data:
        d = row.get("日期", "N/A")
        by_date.setdefault(d, []).append(row)

    wb = Workbook()
    # 汇总表
    ws_summary = wb.active
    ws_summary.title = "汇总"
    # 样式
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_align = Alignment(horizontal="center", vertical="center")
    data_align = Alignment(horizontal="center", vertical="center")
    widths = {'日期': 14, '品种': 22, '均价': 14, '价格范围': 18, '涨跌': 12, '单位': 10, '抓取时间': 22}

    def _to_number(val):
        if val is None or val == '' or val == 'N/A':
            return val
        try:
            s = str(val).replace(',', '').strip()
            if s.startswith('+'):
                s = s[1:]
            if s == '' or s == 'N/A':
                return val
            if '.' in s:
                return float(s)
            return int(s)
        except:
            return val

    def setup_sheet(ws, rows):
        ws.append(FIELD_ORDER)
        for col_idx in range(1, len(FIELD_ORDER) + 1):
            c = ws.cell(row=1, column=col_idx)
            c.font = header_font
            c.fill = header_fill
            c.alignment = header_align
        ws.row_dimensions[1].height = 20
        for row in rows:
            vals = []
            for k in FIELD_ORDER:
                v = row.get(k, '')
                if k == '均价' or k == '涨跌':
                    v = _to_number(v)
                vals.append(v)
            ws.append(vals)
        for idx, name in enumerate(FIELD_ORDER, 1):
            ws.column_dimensions[get_column_letter(idx)].width = widths.get(name, 14)
        ws.freeze_panes = 'A2'
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
            for r in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(FIELD_ORDER)):
                for cell in r:
                    cell.alignment = data_align

    setup_sheet(ws_summary, data)

    # 每日工作表
    for date_key in sorted(by_date.keys()):
        # Excel 工作表名限制31字符，日期格式安全
        sheet_name = date_key if date_key and date_key != "N/A" else "N/A"
        # 若已存在同名（汇总已占），需避免冲突，日期不会与汇总重名
        ws = wb.create_sheet(title=sheet_name)
        setup_sheet(ws, by_date[date_key])

    dir_name = os.path.dirname(output_path)
    if dir_name:
        os.makedirs(dir_name, exist_ok=True)
    wb.save(output_path)
    return len(data)


# ---------------------------------------------------------------------------
# 新能源（锂电材料）导出
# ---------------------------------------------------------------------------

NE_WIDTHS = {'日期': 12, '分类': 14, '品种名': 30, '规格': 34, '均价': 12,
             '最低价': 12, '最高价': 12, '涨跌': 11, '涨跌幅': 10,
             '单位': 10, '品种ID': 14, '抓取时间': 20}

NE_NUMERIC_FIELDS = {'均价', '最低价', '最高价', '涨跌', '涨跌幅'}


def export_ne_csv(output_path="data/newenergy_prices.csv"):
    """从 SQLite 导出新能源价格 CSV（utf-8-sig），返回行数"""
    data = get_all_newenergy_prices()
    dir_name = os.path.dirname(output_path)
    if dir_name:
        os.makedirs(dir_name, exist_ok=True)
    with open(output_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=NE_FIELD_ORDER, extrasaction='ignore')
        writer.writeheader()
        for row in data:
            writer.writerow({k: row.get(k, '') for k in NE_FIELD_ORDER})
    return len(data)


def export_ne_xlsx(output_path="data/newenergy_prices.xlsx"):
    """
    从 SQLite 导出新能源价格 XLSX：
    「汇总」表（全部历史）+ 「分类明细」表（按分类拆分，避免单表过宽）
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("未安装 openpyxl，跳过新能源 XLSX 生成")
        return 0

    data = get_all_newenergy_prices()
    header_fill = PatternFill(start_color="2F855A", end_color="2F855A", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    header_align = Alignment(horizontal="center", vertical="center")
    data_align = Alignment(horizontal="center", vertical="center")

    def _to_number(val):
        if val is None or val == '' or val == 'N/A':
            return val
        try:
            s = str(val).replace(',', '').strip()
            if s.startswith('+'):
                s = s[1:]
            if s == '' or s == 'N/A':
                return val
            return float(s) if '.' in s else int(s)
        except (ValueError, TypeError):
            return val

    def setup_sheet(ws, rows):
        ws.append(NE_FIELD_ORDER)
        for col_idx in range(1, len(NE_FIELD_ORDER) + 1):
            c = ws.cell(row=1, column=col_idx)
            c.font = header_font
            c.fill = header_fill
            c.alignment = header_align
        ws.row_dimensions[1].height = 20
        for row in rows:
            vals = []
            for k in NE_FIELD_ORDER:
                v = row.get(k, '')
                if k in NE_NUMERIC_FIELDS:
                    v = _to_number(v)
                vals.append(v)
            ws.append(vals)
        for idx, name in enumerate(NE_FIELD_ORDER, 1):
            ws.column_dimensions[get_column_letter(idx)].width = NE_WIDTHS.get(name, 14)
        ws.freeze_panes = 'A2'
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
            for r in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(NE_FIELD_ORDER)):
                for cell in r:
                    cell.alignment = data_align

    wb = Workbook()
    ws_summary = wb.active
    ws_summary.title = "汇总"
    setup_sheet(ws_summary, data)

    # 按分类分表（Excel 工作表名最长 31 字符，需截断并去重）
    by_cat = {}
    for row in data:
        by_cat.setdefault(row.get('分类') or '未分类', []).append(row)
    used = {'汇总'}
    for cat in sorted(by_cat.keys()):
        sheet_name = cat[:31] or '未分类'
        base = sheet_name
        idx = 2
        while sheet_name in used:
            suffix = f'({idx})'
            sheet_name = base[:31 - len(suffix)] + suffix
            idx += 1
        used.add(sheet_name)
        ws = wb.create_sheet(title=sheet_name)
        setup_sheet(ws, by_cat[cat])

    dir_name = os.path.dirname(output_path)
    if dir_name:
        os.makedirs(dir_name, exist_ok=True)
    wb.save(output_path)
    return len(data)
