import urllib.request
import urllib.error
import gzip
import io
import csv
import os
from datetime import datetime
import re

# 目标配置：统一框架，支持 first（分类下第一个）与 exact（固定名称）两种模式
TARGET_PRODUCTS = {
    "铜": {"mode": "first"},
    "铝": {"mode": "first"},
    "铅": {"mode": "first"},
    "锌": {"mode": "first"},
    "镍": {"mode": "first"},
    "锡": {"mode": "first"},
    "电池级碳酸锂": {"mode": "exact", "name": "电池级碳酸锂"}
}

# 历史 CSV 统一字段顺序（日期在前，符合追加历史要求）
FIELD_ORDER = ['日期', '品种', '均价', '价格范围', '涨跌', '单位', '抓取时间']

def _extract_from_tds_generic(tr_html, target_name):
    """通过 <td> 单元格精确解析一行，支持任意品种名，避免 CSS 类名数字干扰"""
    tds_raw = re.findall(r'<td[^>]*>(.*?)</td>', tr_html, re.S)
    if len(tds_raw) < 6:
        return None
    tds_text = [re.sub(r'<[^>]+>', '', td).strip() for td in tds_raw]
    name_idx = -1
    for i, t in enumerate(tds_text):
        if t == target_name:
            name_idx = i
            break
    if name_idx == -1:
        for i, t in enumerate(tds_text):
            if target_name in t and t.strip() == target_name:
                name_idx = i
                break
    # 兼容 exact 名称包含（如电池级碳酸锂精确匹配，已处理；first 模式也需精确）
    if name_idx == -1:
        return None
    if name_idx + 5 >= len(tds_text):
        return None
    price_range_raw = tds_text[name_idx + 1].strip()
    average_price = tds_text[name_idx + 2].strip()
    change_raw = tds_text[name_idx + 3].strip()
    unit_raw = tds_text[name_idx + 4].strip()
    date_raw = tds_text[name_idx + 5].strip()
    if not re.match(r'^\d[\d,]*\s*[-~]\s*\d[\d,]*$', price_range_raw):
        return None
    if not re.match(r'^\d[\d,]*(\.\d+)?$', average_price):
        return None
    change = change_raw.replace(' ', '')
    if '%' in change_raw:
        change = 'N/A'
    elif not re.match(r'^[+-]?\d[\d,]*(\.\d+)?$', change):
        change = 'N/A'
    if '元/吨' in unit_raw:
        unit = '元/吨'
    elif '元' in unit_raw and '吨' in unit_raw:
        unit = unit_raw
    else:
        unit = '元/吨' if '元/吨' in tr_html else ('N/A' if not unit_raw else unit_raw)
    dm = re.search(r'(\d{4}-\d{2}-\d{2})', date_raw)
    date = dm.group(1) if dm else 'N/A'
    price_range = re.sub(r'\s*[-~]\s*', '-', price_range_raw)
    return price_range, average_price, change, unit, date

def _parse_block_generic(block, target_name):
    """备用：剥离标签后按文本顺序提取"""
    if '<td' in block:
        r = _extract_from_tds_generic(block, target_name)
        if r:
            return r
    text = re.sub(r'<[^>]+>', ' ', block)
    text = re.sub(r'\s+', ' ', text).strip()
    m = re.search(r'(\d[\d,]*)\s*[-~]\s*(\d[\d,]*)', text)
    if not m:
        return None
    price_range = f"{m.group(1)}-{m.group(2)}"
    after = text[m.end():]
    am = re.search(r'(\d[\d,]*(\.\d+)?)', after)
    if not am:
        return None
    average_price = am.group(1)
    after_avg = after[am.end():]
    unit = '元/吨' if '元/吨' in text else 'N/A'
    unit_pos = text.find('元/吨') if unit != 'N/A' else -1
    change = 'N/A'
    if unit_pos != -1:
        avg_pos = text.find(average_price, m.end())
        if avg_pos != -1:
            between = text[avg_pos + len(average_price):unit_pos]
            cm = re.search(r'[+-]?\s*\d[\d,]*(\.\d+)?', between)
            if cm:
                cand = cm.group(0).replace(' ', '')
                if '%' not in cand and re.match(r'^[+-]?\d', cand):
                    change = cand
    if change == 'N/A':
        cm2 = re.search(r'[+-]\s*\d[\d,]*', after_avg)
        if cm2 and '%' not in cm2.group(0):
            cand = cm2.group(0).replace(' ', '')
            if re.match(r'^[+-]?\d+$', cand):
                change = cand
    dm = re.search(r'(\d{4}-\d{2}-\d{2})', text)
    date = dm.group(1) if dm else 'N/A'
    return price_range, average_price, change, unit, date

def _fetch_html():
    """统一网络请求（urllib+gzip），返回 html 或 None"""
    url = 'https://www.smm.com.cn/price'
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
        'Accept-Encoding': 'gzip, deflate',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Connection': 'keep-alive',
    }
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as response:
            content_encoding = response.headers.get('Content-Encoding', '')
            raw_data = response.read()
            if 'gzip' in content_encoding:
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(raw_data)) as gz:
                        html = gz.read().decode('utf-8')
                except:
                    html = raw_data.decode('utf-8', errors='ignore')
            else:
                try:
                    html = raw_data.decode('utf-8')
                except UnicodeDecodeError:
                    try:
                        html = raw_data.decode('gbk')
                    except:
                        html = raw_data.decode('utf-8', errors='ignore')
            return html
    except urllib.error.URLError as e:
        print(f"网络请求失败: {e}")
        return None
    except Exception as e:
        print(f"处理响应失败: {e}")
        return None

def _build_category_map(html):
    """解析 <h3 class=...categoryTitle>X</h3> + <tbody> 结构，返回 {类别名: tbody_html}"""
    cmap = {}
    # 匹配每个分类区块
    pattern = re.compile(r'<h3[^>]*categoryTitle[^>]*>(.*?)</h3>.*?<tbody>(.*?)</tbody>', re.S)
    for m in pattern.finditer(html):
        raw_name = m.group(1)
        name = re.sub(r'<[^>]+>', '', raw_name).strip()
        tbody = m.group(2)
        if name:
            cmap[name] = tbody
    return cmap

def fetch_first_copper_price_simple():
    """
    使用标准库抓取数据（处理gzip压缩）
    """
    url = 'https://www.smm.com.cn/price'
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36',
        'Accept-Encoding': 'gzip, deflate',  # 告诉服务器我们支持压缩
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
        'Connection': 'keep-alive',
    }
    
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as response:
            # 检查内容是否被压缩
            content_encoding = response.headers.get('Content-Encoding', '')
            
            # 读取原始数据
            raw_data = response.read()
            
            # 如果是gzip压缩，进行解压
            if 'gzip' in content_encoding:
                try:
                    # 使用gzip解压
                    with gzip.GzipFile(fileobj=io.BytesIO(raw_data)) as gz:
                        html = gz.read().decode('utf-8')
                except:
                    # 如果gzip解压失败，尝试直接解码
                    html = raw_data.decode('utf-8', errors='ignore')
            else:
                # 尝试多种编码方式
                try:
                    html = raw_data.decode('utf-8')
                except UnicodeDecodeError:
                    try:
                        html = raw_data.decode('gbk')
                    except:
                        html = raw_data.decode('utf-8', errors='ignore')
                        
    except urllib.error.URLError as e:
        print(f"网络请求失败: {e}")
        return None
    except Exception as e:
        print(f"处理响应失败: {e}")
        return None
    
    # 打印部分html内容用于调试（可选）
    # print(html[:500])
    
    # ---------- 提取铜价数据（7 字段：品种/均价/价格范围/涨跌/单位/日期/抓取时间）----------
    def extract_from_tds(tr_html):
        """通过 <td> 单元格精确解析一行，避免 CSS 类名数字干扰"""
        tds_raw = re.findall(r'<td[^>]*>(.*?)</td>', tr_html, re.S)
        if len(tds_raw) < 6:
            return None
        tds_text = [re.sub(r'<[^>]+>', '', td).strip() for td in tds_raw]
        # 定位 SMM 1#电解铜 所在列（精确匹配）
        name_idx = -1
        for i, t in enumerate(tds_text):
            if t == 'SMM 1#电解铜':
                name_idx = i
                break
        if name_idx == -1:
            for i, t in enumerate(tds_text):
                if 'SMM 1#电解铜' in t and t.strip() == 'SMM 1#电解铜':
                    name_idx = i
                    break
        if name_idx == -1 or name_idx + 5 >= len(tds_text):
            return None
        price_range_raw = tds_text[name_idx + 1].strip()
        average_price = tds_text[name_idx + 2].strip()
        change_raw = tds_text[name_idx + 3].strip()
        unit_raw = tds_text[name_idx + 4].strip()
        date_raw = tds_text[name_idx + 5].strip()
        if not re.match(r'^\d[\d,]*\s*[-~]\s*\d[\d,]*$', price_range_raw):
            return None
        if not re.match(r'^\d[\d,]*(\.\d+)?$', average_price):
            return None
        change = change_raw.replace(' ', '')
        if '%' in change_raw:
            change = 'N/A'
        elif not re.match(r'^[+-]?\d[\d,]*(\.\d+)?$', change):
            change = 'N/A'
        if '元/吨' in unit_raw:
            unit = '元/吨'
        elif '元' in unit_raw and '吨' in unit_raw:
            unit = unit_raw
        else:
            unit = '元/吨' if '元/吨' in tr_html else ('N/A' if not unit_raw else unit_raw)
        dm = re.search(r'(\d{4}-\d{2}-\d{2})', date_raw)
        date = dm.group(1) if dm else 'N/A'
        price_range = re.sub(r'\s*[-~]\s*', '-', price_range_raw)
        return price_range, average_price, change, unit, date

    def parse_copper_block(block):
        """备用：剥离标签后按文本顺序提取（用于非标准 tr 结构）"""
        if '<td' in block:
            r = extract_from_tds(block)
            if r:
                return r
        text = re.sub(r'<[^>]+>', ' ', block)
        text = re.sub(r'\s+', ' ', text).strip()
        m = re.search(r'(\d[\d,]*)\s*[-~]\s*(\d[\d,]*)', text)
        if not m:
            return None
        price_range = f"{m.group(1)}-{m.group(2)}"
        after = text[m.end():]
        am = re.search(r'(\d[\d,]*(\.\d+)?)', after)
        if not am:
            return None
        average_price = am.group(1)
        after_avg = after[am.end():]
        unit = '元/吨' if '元/吨' in text else 'N/A'
        unit_pos = text.find('元/吨') if unit != 'N/A' else -1
        change = 'N/A'
        if unit_pos != -1:
            avg_pos = text.find(average_price, m.end())
            if avg_pos != -1:
                between = text[avg_pos + len(average_price):unit_pos]
                cm = re.search(r'[+-]?\s*\d[\d,]*(\.\d+)?', between)
                if cm:
                    cand = cm.group(0).replace(' ', '')
                    if '%' not in cand and re.match(r'^[+-]?\d', cand):
                        change = cand
        if change == 'N/A':
            cm2 = re.search(r'[+-]\s*\d[\d,]*', after_avg)
            if cm2 and '%' not in cm2.group(0):
                # 确保不在日期中
                cand = cm2.group(0).replace(' ', '')
                if re.match(r'^[+-]?\d+$', cand):
                    change = cand
        dm = re.search(r'(\d{4}-\d{2}-\d{2})', text)
        date = dm.group(1) if dm else 'N/A'
        return price_range, average_price, change, unit, date

    # 1) 优先：遍历 <tr> 精确匹配
    trs = re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S)
    for tr in trs:
        if 'SMM 1#电解铜' in tr:
            parsed = extract_from_tds(tr)
            if parsed:
                price_range, average_price, change, unit, date = parsed
                return {
                    '品种': 'SMM 1#电解铜',
                    '均价': average_price,
                    '价格范围': price_range,
                    '涨跌': change,
                    '单位': unit,
                    '日期': date,
                    '抓取时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }

    # 2) 备用：逐行查找
    lines = html.split('\n')
    for i, line in enumerate(lines):
        if 'SMM 1#电解铜' in line:
            block = '\n'.join(lines[i:min(i + 10, len(lines))])
            parsed = parse_copper_block(block)
            if parsed:
                price_range, average_price, change, unit, date = parsed
                return {
                    '品种': 'SMM 1#电解铜',
                    '均价': average_price,
                    '价格范围': price_range,
                    '涨跌': change,
                    '单位': unit,
                    '日期': date,
                    '抓取时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }

    # 3) 宽松：搜索含电解铜片段
    print("未找到铜价格数据，尝试更宽松的搜索...")
    for match in re.finditer(r'[^<]*电解铜[^<]*', html):
        s = max(0, match.start() - 500)
        e = min(len(html), match.end() + 500)
        block = html[s:e]
        if 'SMM 1#电解铜' not in block:
            continue
        parsed = parse_copper_block(block)
        if parsed:
            price_range, average_price, change, unit, date = parsed
            return {
                '品种': 'SMM 1#电解铜',
                '均价': average_price,
                '价格范围': price_range,
                '涨跌': change,
                '单位': unit,
                '日期': date,
                '抓取时间': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }

    return None

def fetch_all_metal_prices():
    """抓取 TARGET_PRODUCTS 中 7 个品种，返回 list[dict]"""
    html = _fetch_html()
    if not html:
        return []
    cmap = _build_category_map(html)
    # 全量 tr 用于 exact 模式回退
    all_trs = re.findall(r'<tr[^>]*>(.*?)</tr>', html, re.S)
    results = []
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for key, cfg in TARGET_PRODUCTS.items():
        mode = cfg.get('mode', 'first')
        target_name = cfg.get('name', key) if mode == 'exact' else None
        parsed = None
        product_name = None
        if mode == 'first':
            # 类别名即 key（铜/铝/铅/锌/镍/锡）
            tbody = cmap.get(key)
            if tbody:
                # 取该类别下第一个 <tr>
                m = re.search(r'<tr[^>]*>(.*?)</tr>', tbody, re.S)
                if m:
                    tr_html = m.group(0)  # 含 <tr> 保证 _extract 正常
                    # 先取该 tr 的第一个 td 文本作为实际品种名
                    tds_tmp = re.findall(r'<td[^>]*>(.*?)</td>', m.group(1), re.S)
                    if tds_tmp:
                        first_name = re.sub(r'<[^>]+>', '', tds_tmp[0]).strip()
                        product_name = first_name
                        parsed = _extract_from_tds_generic(tr_html, first_name)
                        # 若解析失败，尝试用通用块解析
                        if not parsed:
                            parsed = _parse_block_generic(tr_html, first_name)
            # 回退：若 cmap 未命中，按顺序查找首个包含该金属关键字的 tr
            if not parsed:
                for tr in all_trs:
                    tds_raw = re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)
                    if not tds_raw:
                        continue
                    tds_text = [re.sub(r'<[^>]+>', '', x).strip() for x in tds_raw]
                    # 过滤：首列包含金属字且为合理品种
                    if tds_text and key in tds_text[0]:
                        # 确保是该类第一个（按出现顺序）
                        cand_name = tds_text[0]
                        p = _extract_from_tds_generic('<tr>' + tr + '</tr>', cand_name)
                        if p:
                            product_name = cand_name
                            parsed = p
                            break
        else:  # exact
            target_name = cfg.get('name', key)
            for tr in all_trs:
                # 精确匹配：td 文本 == target_name
                tds_raw = re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)
                if not tds_raw:
                    continue
                tds_text = [re.sub(r'<[^>]+>', '', x).strip() for x in tds_raw]
                if target_name in tds_text:
                    # 要求完全相等或包含且长度合理，避免误匹配
                    matched = None
                    for t in tds_text:
                        if t == target_name:
                            matched = t
                            break
                    if not matched:
                        continue
                    p = _extract_from_tds_generic('<tr>' + tr + '</tr>', matched)
                    if p:
                        product_name = matched
                        parsed = p
                        break
                # 兼容带前缀如 SMM 电池级碳酸锂（但当前为无前缀，所以先精确）
            if not parsed:
                # 放宽：html 中直接包含 target_name 的块
                for tr in all_trs:
                    if target_name in tr:
                        p = _parse_block_generic(tr, target_name)
                        if p:
                            product_name = target_name
                            parsed = p
                            break
        if parsed:
            price_range, average_price, change, unit, date = parsed
            results.append({
                '品种': product_name,
                '均价': average_price,
                '价格范围': price_range,
                '涨跌': change,
                '单位': unit,
                '日期': date,
                '抓取时间': now_str
            })
        else:
            # 未找到则 N/A 占位，保证 7 行完整
            fallback_name = target_name if mode == 'exact' else key
            # 对于 first 模式，若未解析到真实名，用类别名占位（但实际应已找到）
            results.append({
                '品种': fallback_name,
                '均价': 'N/A',
                '价格范围': 'N/A',
                '涨跌': 'N/A',
                '单位': 'N/A',
                '日期': 'N/A',
                '抓取时间': now_str
            })
    return results

def _load_history_csv(filename='metal_prices.csv'):
    """读取已有历史 CSV，返回 list[dict]，兼容旧表头顺序"""
    if not os.path.exists(filename):
        return []
    try:
        with open(filename, 'r', encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                return []
            rows = []
            for r in reader:
                # 标准化字段，缺失补 N/A
                norm = {k: (v if v is not None else 'N/A') for k, v in r.items()}
                # 确保所有 FIELD_ORDER 字段存在
                for fk in FIELD_ORDER:
                    if fk not in norm:
                        norm[fk] = 'N/A'
                rows.append({k: norm.get(k, 'N/A') for k in FIELD_ORDER})
            return rows
    except Exception as e:
        print(f"读取历史 CSV 失败: {e}")
        return []

def _merge_history(existing, new_list):
    """按 日期+品种 去重合并：已存在则更新，否则追加。返回 (merged, added, updated)"""
    key_to_idx = {}
    for idx, row in enumerate(existing):
        key = (row.get('日期', ''), row.get('品种', ''))
        key_to_idx[key] = idx
    merged = existing[:]
    added = 0
    updated = 0
    for new_row in new_list:
        # 保证新行按 FIELD_ORDER 标准化
        norm = {k: new_row.get(k, 'N/A') for k in FIELD_ORDER}
        key = (norm.get('日期', ''), norm.get('品种', ''))
        if key in key_to_idx:
            merged[key_to_idx[key]] = norm
            updated += 1
        else:
            merged.append(norm)
            key_to_idx[key] = len(merged) - 1
            added += 1
    return merged, added, updated

def _save_history_xlsx(data_list, filename='metal_prices.xlsx'):
    """根据完整历史数据生成 XLSX（单表 价格历史，冻结首行，自动筛选，列宽充足）"""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, Alignment, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("未安装 openpyxl，跳过 XLSX 生成（请 pip install openpyxl）")
        return False
    try:
        wb = Workbook()
        ws = wb.active
        ws.title = "价格历史"
        # 表头
        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_align = Alignment(horizontal="center", vertical="center")
        ws.append(FIELD_ORDER)
        for col_idx in range(1, len(FIELD_ORDER) + 1):
            c = ws.cell(row=1, column=col_idx)
            c.font = header_font
            c.fill = header_fill
            c.alignment = header_align
        # 数据
        for row in data_list:
            ws.append([row.get(k, '') for k in FIELD_ORDER])
        # 列宽（确保抓取时间完整显示，不出现 #####）
        widths = {'日期': 14, '品种': 22, '均价': 14, '价格范围': 18, '涨跌': 12, '单位': 10, '抓取时间': 22}
        for idx, name in enumerate(FIELD_ORDER, 1):
            ws.column_dimensions[get_column_letter(idx)].width = widths.get(name, 14)
        # 行高
        ws.row_dimensions[1].height = 20
        # 冻结首行
        ws.freeze_panes = 'A2'
        # 自动筛选
        ws.auto_filter.ref = ws.dimensions
        # 数据行居中
        data_align = Alignment(horizontal="center", vertical="center")
        for row in ws.iter_rows(min_row=2, max_row=ws.max_row, max_col=len(FIELD_ORDER)):
            for cell in row:
                cell.alignment = data_align
        wb.save(filename)
        return True
    except Exception as e:
        print(f"生成 XLSX 失败: {e}")
        return False

def save_to_csv_multi(data_list, filename='metal_prices.csv'):
    """历史追加模式：读取已有 CSV -> 按 日期+品种 去重更新 -> 保存 CSV -> 同步生成 XLSX"""
    if not data_list:
        print("无数据可保存")
        return 0, 0, 0
    # 标准化新数据字段顺序
    new_norm = [{k: row.get(k, 'N/A') for k in FIELD_ORDER} for row in data_list]
    existing = _load_history_csv(filename)
    existing_count = len(existing)
    merged, added, updated = _merge_history(existing, new_norm)
    # 保存 CSV（utf-8-sig）
    try:
        with open(filename, 'w', newline='', encoding='utf-8-sig') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=FIELD_ORDER, extrasaction='ignore')
            writer.writeheader()
            for row in merged:
                writer.writerow(row)
    except Exception as e:
        print(f"保存 CSV 失败: {e}")
        return existing_count, 0, 0
    # 同步生成 XLSX
    xlsx_file = os.path.splitext(filename)[0] + '.xlsx'
    _save_history_xlsx(merged, filename=xlsx_file)
    return existing_count, added, updated

def save_to_csv_simple(data, filename='copper_price_simple.csv'):
    """
    使用csv模块保存数据（兼容单条，字段顺序与历史一致）
    """
    if not data:
        print("无数据可保存")
        return
    
    try:
        with open(filename, 'w', newline='', encoding='utf-8-sig') as csvfile:
            fieldnames = FIELD_ORDER
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()
            # 标准化单条数据
            norm = {k: data.get(k, 'N/A') for k in FIELD_ORDER}
            writer.writerow(norm)
        print(f"数据已保存至 {filename}")
        # 显示保存的内容
        print("\n保存的数据内容：")
        for key, value in data.items():
            print(f"{key}: {value}")
    except Exception as e:
        print(f"保存文件失败: {e}")

def test_connection():
    """测试网络连接和页面访问"""
    print("正在测试网络连接...")
    try:
        import socket
        socket.gethostbyname('www.smm.com.cn')
        print("DNS解析成功")
    except:
        print("DNS解析失败，请检查网络")
        return False
    
    print("正在访问页面...")
    try:
        import urllib.request
        req = urllib.request.Request('https://www.smm.com.cn', headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=5) as response:
            print(f"HTTP状态码: {response.status}")
            if response.status == 200:
                print("页面访问成功")
                return True
            else:
                print(f"页面访问异常，状态码: {response.status}")
                return False
    except Exception as e:
        print(f"页面访问失败: {e}")
        return False

if __name__ == "__main__":
    print("[INFO] 开始抓取金属价格...")
    # 先测试网络连接
    if not test_connection():
        print("网络连接测试失败，请检查网络后重试")
        exit(1)
    
    print("[INFO] 正在抓取 7 个品种数据...")
    results = fetch_all_metal_prices()
    success = sum(1 for r in results if r.get('均价') != 'N/A' and r.get('日期') != 'N/A')
    failed = len(results) - success if results else 7
    print(f"[INFO] 抓取成功：{success} 条")
    if failed:
        print(f"[INFO] 抓取失败：{failed} 条")

    # SQLite 为主数据源
    try:
        from database import init_db, insert_prices, get_all_prices
        from export_excel import export_csv, export_xlsx
    except ImportError as e:
        print(f"[ERROR] 导入数据库模块失败: {e}")
        exit(1)

    init_db()

    # ------------------------------------------------------------------
    # 新能源（锂电材料）价格抓取：与 SMM「电解&正极材料价格日报」同源
    #   1) 列表页 → 当日快照（全部 400+ 品种）
    #   2) 行情分类页 → 日报目标品种的 30 日精确历史（含准确日期）
    # ------------------------------------------------------------------
    ne_snapshot, ne_history, ne_report = [], [], []
    try:
        import smm_newenergy as ne
        print("[INFO] 正在抓取 SMM 新能源（锂电材料）价格...")
        ne_rows = ne.fetch_new_energy_prices()
        if ne_rows:
            ne_rows = ne._dedup_products(ne_rows)
            ne_snapshot = ne.build_snapshot(ne_rows)
            print(f"[INFO] 新能源抓取成功：{len(ne_rows)} 个品种")

            # 日报目标品种 → 历史回填
            index = {(r.get('品种ID'), r.get('规格')): r for r in ne_rows}
            history_targets = []
            for label, product_id, spec in ne.TARGET_PRODUCTS:
                row = index.get((product_id, spec))
                if row:
                    history_targets.append(row)
            if history_targets:
                print(f"[INFO] 正在回填日报目标品种历史（{len(history_targets)} 个）...")
                _, ne_history = ne.fetch_new_energy_with_history(
                    history_products=history_targets)

            # 生成日报同款表格（优先采用库中累积的精确快照）
            exact_history = {}
            try:
                from database import get_all_newenergy_prices
                for rec in get_all_newenergy_prices():
                    key = (rec.get('品种ID', ''), rec.get('规格', ''),
                           rec.get('日期', ''))
                    # 同一天可能有多个来源，取当日快照口径（均价为整数显示值）
                    if key not in exact_history or rec.get('涨跌') != 'N/A':
                        exact_history[key] = rec.get('均价', 'N/A')
            except Exception:
                pass
            ne_report = ne.build_daily_report(ne_rows, exact_history=exact_history)
        else:
            print("[WARN] 新能源价格抓取失败或无数据")
    except Exception as e:
        print(f"[WARN] 新能源价格抓取异常：{type(e).__name__}: {e}")

    # 迁移旧历史 CSV 到 SQLite（仅当 DB 为空且旧文件存在时）
    try:
        from database import get_table_info
        _, _, cnt = get_table_info()
        if cnt == 0:
            for old_path in ["metal_prices.csv", "data/metal_prices.csv"]:
                if os.path.exists(old_path):
                    try:
                        import csv as _csv
                        with open(old_path, 'r', encoding='utf-8-sig', newline='') as f:
                            reader = _csv.DictReader(f)
                            if reader.fieldnames and '品种' in reader.fieldnames:
                                old_rows = list(reader)
                                if old_rows:
                                    # 标准化为 FIELD_ORDER 兼容旧表头 品种在前
                                    migrated = []
                                    for r in old_rows:
                                        migrated.append({
                                            "日期": r.get("日期", "N/A"),
                                            "品种": r.get("品种", "N/A"),
                                            "均价": r.get("均价", "N/A"),
                                            "价格范围": r.get("价格范围", "N/A"),
                                            "涨跌": r.get("涨跌", "N/A"),
                                            "单位": r.get("单位", "N/A"),
                                            "抓取时间": r.get("抓取时间", datetime.now().strftime('%Y-%m-%d %H:%M:%S')),
                                        })
                                    ins, _ = insert_prices(migrated)
                                    if ins:
                                        print(f"[INFO] 已迁移旧数据 {ins} 条从 {old_path}")
                                    break
                    except Exception:
                        pass
    except Exception:
        pass

    inserted, skipped = insert_prices(results) if results else (0, 0)
    print(f"[INFO] SQLite 写入：{inserted} 条")
    print(f"[INFO] 跳过重复：{skipped} 条")

    # ------------------------------------------------------------------
    # 新能源数据入库（快照 + 30 日历史回填）
    # ------------------------------------------------------------------
    if ne_snapshot or ne_history:
        try:
            from database import insert_newenergy_prices
            # 先写历史回填，再写当日快照 —— 后者精度更高，会覆盖同一天的回填值
            if ne_history:
                h_ins, h_skip = insert_newenergy_prices(ne_history)
                print(f"[INFO] 新能源 SQLite 写入（历史回填）：{h_ins} 条，跳过重复：{h_skip} 条")
            if ne_snapshot:
                ne_ins, ne_skip = insert_newenergy_prices(ne_snapshot)
                print(f"[INFO] 新能源 SQLite 写入（当日快照）：{ne_ins} 条，跳过重复：{ne_skip} 条")
        except Exception as e:
            print(f"[WARN] 新能源数据入库失败：{type(e).__name__}: {e}")

    # 从 SQLite 导出
    csv_count = export_csv("data/metal_prices.csv")
    xlsx_count = export_xlsx("data/metal_prices.xlsx")
    print(f"[INFO] CSV 导出完成：{csv_count} 条 -> data/metal_prices.csv")
    print(f"[INFO] XLSX 导出完成：{xlsx_count} 条 -> data/metal_prices.xlsx")
    # 同时兼容旧路径（根目录）便于对比
    try:
        export_csv("metal_prices.csv")
        export_xlsx("metal_prices.xlsx")
    except Exception:
        pass

    # 新能源导出
    try:
        from export_excel import export_ne_csv, export_ne_xlsx
        ne_csv = export_ne_csv("data/newenergy_prices.csv")
        ne_xlsx = export_ne_xlsx("data/newenergy_prices.xlsx")
        print(f"[INFO] 新能源 CSV 导出完成：{ne_csv} 条 -> data/newenergy_prices.csv")
        print(f"[INFO] 新能源 XLSX 导出完成：{ne_xlsx} 条 -> data/newenergy_prices.xlsx")
    except Exception as e:
        print(f"[WARN] 新能源导出失败：{type(e).__name__}: {e}")

    if results:
        dates = sorted(set(r.get('日期', 'N/A') for r in results if r.get('日期') != 'N/A'))
        print(f"[INFO] 数据日期：{', '.join(dates) if dates else 'N/A'}")
        print("\n详细数据：")
        for row in results:
            print(f"品种: {row.get('品种', 'N/A')}")
            print(f"均价: {row.get('均价', 'N/A')} 元/吨")
            print(f"价格范围: {row.get('价格范围', 'N/A')}")
            print(f"涨跌: {row.get('涨跌', 'N/A')}")
            print(f"单位: {row.get('单位', 'N/A')}")
            print(f"日期: {row.get('日期', 'N/A')}")
            print(f"抓取时间: {row.get('抓取时间', 'N/A')}")
            print("---")
    else:
        print("\n[失败] 抓取失败！")
        print("可能的原因：")
        print("1. 网页结构发生变化")
        print("2. 需要登录或验证")
        print("3. 网络连接问题")
        print("\n建议：")
        print("1. 尝试在浏览器中访问 https://www.smm.com.cn/price 确认数据是否存在")
        print("2. 检查是否需要特殊的请求头或Cookie")
        print("3. 考虑使用更强大的爬虫工具如Selenium")
    # 新能源数据概览
    if ne_snapshot:
        print("\n" + "=" * 60)
        print("SMM 新能源（锂电材料）价格概览")
        print("=" * 60)
        ne_dates = sorted({r['日期'] for r in ne_snapshot if r.get('日期', 'N/A') != 'N/A'})
        print(f"数据日期：{', '.join(ne_dates) if ne_dates else 'N/A'}")
        cats = {}
        for r in ne_snapshot:
            cats[r['分类']] = cats.get(r['分类'], 0) + 1
        print(f"品种总数：{len(ne_snapshot)}，覆盖分类 {len(cats)} 个")
        for cat, cnt in sorted(cats.items(), key=lambda x: -x[1]):
            print(f"  - {cat}: {cnt} 项")

    # 日报同款表格
    if ne_report:
        print("\n" + "=" * 60)
        print("电解&正极材料价格日报（同源数据复现）")
        print("=" * 60)
        try:
            import smm_newenergy as ne
            print(ne.format_daily_report(ne_report))
        except Exception as e:
            print(f"[WARN] 日报格式化失败：{type(e).__name__}: {e}")

    print("[INFO] 任务完成")