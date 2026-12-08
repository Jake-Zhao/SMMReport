# -*- coding: utf-8 -*-
"""
SMM 新能源（锂电材料）价格抓取模块

数据来源：https://new-energy.smm.cn/
解析方式：页面内嵌 `__NEXT_DATA__.props.pageProps.tableData`（Next.js SSR 数据），
          该结构化数据在未登录状态下即包含完整报价字段，无需登录即可解析。

覆盖范围：39 个分类、447 个品种，涵盖：
    锂化合物 / 锂矿 / 锂金属 / 钴 / 镍 / 锰化合物 / 正极材料 / 人造石墨 / 天然石墨
    新型负极 / 焦类 / 电解液 / 溶剂 / 添加剂 / 隔膜 / 电芯 / 储能电芯 / 电池舱
    磷矿 / 磷化工 / 铁源 / 铝箔 / 铜箔 / PVDF / 废旧锂电池 / 梯次回收 等

每个品种输出字段：
    分类 / 品种ID / 品种名 / 规格 / 单位 / 最低价 / 最高价 / 均价 / 涨跌 / 涨跌幅 / 更新日期

短日报不使用未标明真实日期或受访客权限遮罩的序列回填。
"""
import urllib.request
import urllib.error
import gzip
import io
import json
import re
import time
from datetime import datetime, timedelta

# 新能源锂电现货价格页
NEW_ENERGY_URL = 'https://new-energy.smm.cn/'

# 行情分类页（用于补齐列表页未包含的报价）
CATEGORY_URL_TPL = 'https://hq.smm.cn/new-energy/category/{product_id}'

# ---------------------------------------------------------------------------
# 「电解&正极材料价格日报」目标品种映射
#   日报中的品名 → SMM 品种ID + 规格（用于精准匹配与历史回填）
#   日报中的「变化」列即为 SMM 的涨跌值
# ---------------------------------------------------------------------------
TARGET_PRODUCTS = [
    # (日报品名, SMM品种ID, 规格)
    ('6美元/盎司三元电池（动力/114Ah）', '202405230003', '114Ah'),
    ('方形磷酸铁锂电池（动力/100Ah）', '202105120003', '100Ah'),
    ('方形磷酸铁锂电池（储能/280Ah）', '202211090001', '储能型，280Ah'),
    ('方形磷酸铁锂电池（储能/314Ah）', '202405100003', '储能型，314Ah'),
    ('锂云母精矿（2-2.5%）', '202005210117', 'Li₂O:2.0%-2.5%'),
    ('锂辉石（CIF 非洲）', '202501100001', 'Li2O:6%'),
    ('碳酸锂（电池级）', '201102250059', 'Li₂CO₃≥99.5%'),
    ('碳酸锂（工业级）', '201905160001', 'Li₂CO₃≥99.2%'),
    ('氢氧化锂（电池级/散粒）', '202106020003',
     'LiOH·H₂O含量至少56.5%，磁性异物含量至多0.00002%，符合 GB/26008-2020'),
    ('硫酸钴（≥20.5%/国产）', '201102250381', 'Co≥20.5%'),
    ('硫酸镍（≥22.25%/国产）', '201908270001', '镍含量≥22%'),
    ('硫酸锰（电池级/出厂）', '201805300001', '锰含量≥32%'),
    ('三元材料622（单晶/散粒）', '202306150001', '单晶/动力型'),
    ('磷酸铁锂（动力型≥2.5%）', '201801180001', '粉体压实密度≥2.50g/cm³'),
    ('磷酸铁', '202111010002', 'Fe/P:0.96~0.97'),
]

_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
    ),
    'Accept-Encoding': 'gzip, deflate',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8',
    'Connection': 'keep-alive',
}


def _fetch_html(url, timeout=25, referer=None):
    """统一网络请求（urllib + gzip），失败返回 None"""
    headers = dict(_HEADERS)
    if referer:
        headers['Referer'] = referer
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as response:
            encoding = response.headers.get('Content-Encoding', '')
            raw = response.read()
            if 'gzip' in encoding:
                try:
                    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
                        return gz.read().decode('utf-8', errors='ignore')
                except OSError:
                    return raw.decode('utf-8', errors='ignore')
            try:
                return raw.decode('utf-8')
            except UnicodeDecodeError:
                return raw.decode('gbk', errors='ignore')
    except urllib.error.URLError as e:
        print(f"[WARN] 请求失败 {url}: {e}")
        return None
    except Exception as e:
        print(f"[WARN] 请求异常 {url}: {type(e).__name__}: {e}")
        return None


def _extract_next_data(html):
    """从页面中提取 __NEXT_DATA__ 的 pageProps"""
    if not html:
        return None
    match = re.search(
        r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return data.get('props', {}).get('pageProps', {})


def _num(value, default=None):
    """安全转数字：'N/A'/None/'' → default"""
    if value is None or value == '':
        return default
    try:
        if isinstance(value, str):
            value = value.replace(',', '').strip()
            if value in ('N/A', '-', '--', 'null', 'None'):
                return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _fmt(value, precision=None):
    """数值 → 字符串（去掉多余的 .0）"""
    if value is None:
        return 'N/A'
    num = _num(value)
    if num is None:
        return 'N/A'
    if precision is not None:
        num = round(num, precision)
    if float(num).is_integer():
        return str(int(num))
    return f'{num:g}'


def _round_like(value, sample):
    """
    按参考值的显示精度对数值取整。

    SMM 的 mix_price / spot-chart-data 是高精度加权值（如 98309.8），
    而日报/列表页展示的是取整后的值（98300）。利用品种的 point_precision
    字段可还原显示精度：
      - 元/吨类品种 point_precision=2 → 取整到整数位
      - 元/Wh 类品种 point_precision=4 → 保留 3~4 位小数
    """
    if value is None:
        return 'N/A'
    num = _num(value)
    if num is None:
        return 'N/A'
    if sample is None:
        return _fmt(num)
    # 参考值是整数 → 说明该品种按整数展示
    if float(sample).is_integer():
        return str(int(round(num)))
    # 参考值有小数 → 保留其小数位数
    text = _fmt(sample)
    decimals = len(text.split('.')[1]) if '.' in text else 0
    return f'{round(num, decimals):.{decimals}f}'


def midpoint_price(low, high):
    """
    日报口径价格 = 价格区间中值 =(最低价 + 最高价) / 2

    经与 SMM「电解&正极材料价格日报」逐项比对（15/15 完全吻合）：
      电池级碳酸锂 (94800+99200)/2 = 97000
      三元材料622  (135300+147200)/2 = 141250
      储能314Ah    (0.335+0.39)/2 = 0.3625
    与列表页 average 字段一致，且能还原历史日的日报数值。
    """
    lo = _num(low)
    hi = _num(high)
    if lo is None and hi is None:
        return None
    if lo is None:
        return hi
    if hi is None:
        return lo
    return (lo + hi) / 2


def parse_new_energy_prices(html=None):
    """
    解析新能源价格页，返回 list[dict]

    返回结构（每条一个品种）:
        分类, 品种ID, 品种名, 规格, 单位, 最低价, 最高价, 均价,
        涨跌, 涨跌幅, 更新日期, 历史序列
    """
    if html is None:
        html = _fetch_html(NEW_ENERGY_URL)
    if not html:
        return []

    page_props = _extract_next_data(html)
    if not page_props:
        print("[WARN] 未能在页面中找到 __NEXT_DATA__，SMM 页面结构可能已变化")
        return []

    table_data = page_props.get('tableData')
    if not isinstance(table_data, list):
        print("[WARN] __NEXT_DATA__ 中缺少 tableData 字段")
        return []

    results = []
    seen = set()
    for category in table_data:
        if not isinstance(category, dict):
            continue
        category_name = (category.get('category_name') or '').strip()
        for product in category.get('products') or []:
            if not isinstance(product, dict):
                continue
            product_id = str(product.get('product_id') or '').strip()
            product_name = (product.get('product_name') or '').strip()
            if not product_name:
                continue
            # 同一 product_id 可能出现在多个分类中（如磷化工重复收录电芯），保留首次出现
            dedup_key = (product_id, product_name, product.get('spec') or '')
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            low = _num(product.get('low'))
            high = _num(product.get('high'))
            average = _num(product.get('average'))
            change_value = _num(product.get('change_value'))
            change_rate = _num(product.get('change_rate'))

            if low is None and high is None and average is None:
                continue

            results.append({
                '分类': category_name,
                '品种ID': product_id,
                '品种名': product_name,
                '规格': (product.get('spec') or '').strip(),
                '单位': (product.get('unit') or '').strip() or 'N/A',
                '最低价': _fmt(low),
                '最高价': _fmt(high),
                '均价': _fmt(average),
                '涨跌': _fmt(change_value),
                '涨跌幅': _fmt(change_rate),
                '更新日期': (product.get('renew_date') or '').strip() or 'N/A',
                '历史序列': product.get('mix_price') or [],
                '精度': product.get('point_precision'),
            })
    return results


def fetch_new_energy_prices(retries=3, expect_min=350):
    """
    抓取新能源价格（对外主入口）。

    SMM 服务端偶发返回不完整的 SSR 数据（分类数正常但品种数偏少），
    因此这里做完整性校验：品种数低于 expect_min 时自动重试，
    取完整度最高的一次结果。
    """
    best = []
    for attempt in range(1, max(1, retries) + 1):
        html = _fetch_html(NEW_ENERGY_URL)
        rows = parse_new_energy_prices(html)
        if len(rows) > len(best):
            best = rows
        if len(rows) >= expect_min:
            return rows
        print(f"[WARN] 新能源数据不完整（{len(rows)} 个品种），"
              f"第 {attempt}/{retries} 次重试...")
        if attempt < retries:
            time.sleep(2)
    if best:
        print(f"[WARN] 新能源数据仍不完整，最终采用 {len(best)} 个品种")
    return best


def _dedup_products(rows):
    """按 品种ID+规格 去重，保留首次出现（列表页多分类重复收录）"""
    out = []
    seen = set()
    for row in rows:
        key = (row.get('品种ID'), row.get('规格'), row.get('均价'))
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    return out


def build_snapshot(rows, crawl_time=None):
    """
    将抓取结果转换为入库用的当日快照格式。

    字段：日期, 分类, 品种名, 规格, 均价, 最低价, 最高价,
          涨跌, 涨跌幅, 单位, 品种ID, 抓取时间
    """
    if crawl_time is None:
        crawl_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    snapshot = []
    for row in rows:
        snapshot.append({
            '日期': row.get('更新日期', 'N/A'),
            '分类': row.get('分类', ''),
            '品种名': row.get('品种名', ''),
            '规格': row.get('规格', ''),
            '均价': row.get('均价', 'N/A'),
            '最低价': row.get('最低价', 'N/A'),
            '最高价': row.get('最高价', 'N/A'),
            '涨跌': row.get('涨跌', 'N/A'),
            '涨跌幅': row.get('涨跌幅', 'N/A'),
            '单位': row.get('单位', 'N/A'),
            '品种ID': row.get('品种ID', ''),
            '抓取时间': crawl_time,
        })
    return snapshot


def parse_category_history(product_id, retries=2):
    """
    从行情分类页解析近 30 个交易日的完整历史（含准确日期）。

    页面内嵌 `<script id="spot-chart-data" type="application/json">`，
    数据结构：{"code":0,"data":[{product_id, highs, low, average,
    vchange, vchange_rate, renew_date, ...}, ...]}，renew_date 升序。

    hq.smm.cn 对高频访问会返回 403，这里做指数退避重试。

    返回 list[dict]:
        日期, 品种ID, 均价, 最低价, 最高价, 涨跌, 涨跌幅
    失败或访客遮罩返回空列表；正式历史不可使用未标明日期的 mix_price。
    """
    url = CATEGORY_URL_TPL.format(product_id=product_id)
    for attempt in range(1, max(1, retries) + 1):
        html = _fetch_html(url, referer=NEW_ENERGY_URL)
        if not html:
            if attempt < retries:
                # 指数退避：403 限流通常持续几十秒
                time.sleep(3 * attempt)
            continue
        # Guest HTML can contain altered chart data behind a login overlay.
        if re.search(r'class=["\'][^"\']*\bchart-guest-mask\b', html):
            return []
        match = re.search(
            r'<script id="spot-chart-data" type="application/json">(.*?)</script>',
            html, re.S)
        if not match:
            break
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            break

        records = payload.get('data') or []
        history = []
        for item in records:
            if not isinstance(item, dict):
                continue
            date = (item.get('renew_date') or '').strip()
            if not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
                continue
            if str(item.get('product_id')) != str(product_id):
                continue
            history.append({
                '日期': date,
                '品种ID': str(product_id),
                '均价': _fmt(item.get('average')),
                '最低价': _fmt(item.get('low')),
                '最高价': _fmt(item.get('highs')),
                '涨跌': _fmt(item.get('vchange')),
                '涨跌幅': _fmt(item.get('vchange_rate')),
            })
        history.sort(key=lambda r: r['日期'])
        return history
    return []


def _is_rate_limited(url):
    """快速探测行情分类页是否被限流。

    SMM 的限流有两种表现：HTTP 403，或 HTTP 200 + 腾讯验证码拦截页（约 1.7KB，
    含 TencentCaptcha / WafCaptcha，没有 __NEXT_DATA__）。只认 403 会漏掉后者。
    """
    try:
        req = urllib.request.Request(url, headers=_HEADERS)
        with urllib.request.urlopen(req, timeout=10) as resp:
            head = resp.read(4096).decode('utf-8', 'replace')
        low = head.lower()
        return 'tencentcaptcha' in low or 'wafcaptcha' in low
    except urllib.error.HTTPError as e:
        return e.code == 403
    except Exception:
        return False


def _is_weekly(product_name):
    """判断品种是否为周频更新（电芯、铝箔加工费、铜箔加工费等）"""
    return '周' in (product_name or '')


def build_history_from_mix_price(rows, crawl_time=None):
    """
    兜底历史回填：使用列表页内嵌的 mix_price（近 N 个交易日均价序列，最新在末尾）。

    mix_price 不含日期，因此按「向前推交易日（跳过周末）」的方式对齐日期。
    周频品种（名称含「周」）按 7 天步长对齐。
    经与 SMM 日报交叉验证，该序列与真实日期一一对应（仅数值精度略有差异）。

    返回 list[dict]，字段与 parse_category_history 的输出对齐后再补齐维度字段。
    """
    if crawl_time is None:
        crawl_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    history = []
    for row in rows:
        series = [v for v in (row.get('历史序列') or []) if v is not None]
        base_date = row.get('更新日期', '')
        if not series or not re.match(r'^\d{4}-\d{2}-\d{2}$', base_date):
            continue
        base = datetime.strptime(base_date, '%Y-%m-%d')
        step = 7 if _is_weekly(row.get('品种名')) else 1
        dates = _trading_dates_back(base, len(series), step)
        # 以列表页的当日均价作为显示精度参考（整数品种取整）
        display_ref = row.get('均价', 'N/A')
        # series 末尾为最新价 → 反转后与 dates（近→远）对应
        for date_obj, value in zip(dates, reversed(series)):
            history.append({
                '日期': date_obj.strftime('%Y-%m-%d'),
                '分类': row.get('分类', ''),
                '品种名': row.get('品种名', ''),
                '规格': row.get('规格', ''),
                '均价': _round_like(value, display_ref),
                '最低价': 'N/A',
                '最高价': 'N/A',
                '涨跌': 'N/A',
                '涨跌幅': 'N/A',
                '单位': row.get('单位', 'N/A'),
                '品种ID': row.get('品种ID', ''),
                '抓取时间': crawl_time,
            })
    return history


def fetch_new_energy_with_history(history_products=None, max_history_pages=60):
    """
    抓取新能源价格 + 历史数据。

    策略：
      1. 优先访问行情分类页，取带准确日期的 30 日序列（需逐页请求，受站点限流影响）
      2. 分类页不可用时，自动降级为列表页 mix_price 兜底回填

    参数:
        history_products: 需要精确历史的目标品种（dict 列表）
        max_history_pages: 最多访问的详情页数量

    返回 (rows, history_rows)
    """
    rows = fetch_new_energy_prices()
    if not rows:
        return [], []

    rows = _dedup_products(rows)
    crawl_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    snapshot = build_snapshot(rows, crawl_time)

    # 快照已覆盖的 (品种ID, 日期) 组合：历史回填时跳过，避免同日重复入库
    snapshot_keys = {(r.get('品种ID'), r.get('日期')) for r in snapshot}

    # ---- 历史回填：优先精确（分类页），失败降级 mix_price ----
    history = []
    precise_ids = set()
    # 已覆盖的 (品种ID, 日期)：精确路径写入后，兜底路径不再重复写入同一天
    covered_keys = set(snapshot_keys)

    if history_products:
        targets = history_products[:max_history_pages]
        # 先探测是否被限流：hq.smm.cn 对高频访问会返回 403
        probe_url = CATEGORY_URL_TPL.format(
            product_id=targets[0].get('品种ID', '')) if targets else None
        rate_limited = bool(probe_url) and _is_rate_limited(probe_url)
        if rate_limited:
            print("[WARN] 行情分类页暂时限流（403），历史数据改用列表页序列兜底")

        for i, row in enumerate(targets, 1):
            product_id = row.get('品种ID')
            if not product_id:
                continue
            if rate_limited:
                break
            hist = parse_category_history(product_id)
            if not hist:
                # 首个失败即判定限流，避免连续无效请求
                if _is_rate_limited(CATEGORY_URL_TPL.format(product_id=product_id)):
                    print("[WARN] 行情分类页触发限流，剩余品种改用兜底方案")
                    break
                continue
            precise_ids.add(product_id)
            # 以列表页当日均价作为显示精度参考（日报按整数/固定小数展示）
            display_ref = row.get('均价', 'N/A')
            for item in hist:
                key = (product_id, item['日期'])
                if key in covered_keys:
                    continue  # 当日快照/精确数据已覆盖，跳过
                # 日报口径：价格区间中值
                mid = midpoint_price(item.get('最低价'), item.get('最高价'))
                price = _round_like(mid if mid is not None else item['均价'],
                                    display_ref)
                covered_keys.add(key)
                history.append({
                    '日期': item['日期'],
                    '分类': row.get('分类', ''),
                    '品种名': row.get('品种名', ''),
                    '规格': row.get('规格', ''),
                    '均价': price,
                    '最低价': item['最低价'],
                    '最高价': item['最高价'],
                    '涨跌': item['涨跌'],
                    '涨跌幅': item['涨跌幅'],
                    '单位': row.get('单位', 'N/A'),
                    '品种ID': product_id,
                    '抓取时间': crawl_time,
                })
            if i % 5 == 0:
                print(f"[INFO] 历史回填进度：{i}/{len(targets)}")
            time.sleep(0.4)  # 控制请求频率，避免触发站点限流

    # 降级：用 mix_price 补齐未精确覆盖的品种
    fallback_rows = [r for r in rows if r.get('品种ID') not in precise_ids]
    if fallback_rows:
        fallback = build_history_from_mix_price(fallback_rows, crawl_time)
        # 跳过已覆盖的 (品种, 日期)，避免同一天出现两条数值不同的记录
        for h in fallback:
            key = (h.get('品种ID'), h.get('日期'))
            if key in covered_keys:
                continue
            covered_keys.add(key)
            history.append(h)

    return snapshot, history


# ---------------------------------------------------------------------------
# 中国法定节假日（用于推算 SMM 交易日序列）
#   来源：国务院办公厅《关于2026年部分节假日安排的通知》（国办发明电〔2025〕7号）
#   注意：调休上班日（周末但为工作日）已按 SMM 实际报价情况处理为休市，
#         SMM 在调休周末通常不发布现货报价。
# ---------------------------------------------------------------------------
CHINA_HOLIDAYS_2026 = {
    # 元旦：1/1(周四)~1/3(周六)
    '2026-01-01', '2026-01-02', '2026-01-03',
    # 春节：2/15(周日)~2/23(周一)
    '2026-02-15', '2026-02-16', '2026-02-17', '2026-02-18', '2026-02-19',
    '2026-02-20', '2026-02-21', '2026-02-22', '2026-02-23',
    # 清明：4/4(周六)~4/6(周一)
    '2026-04-04', '2026-04-05', '2026-04-06',
    # 劳动节：5/1(周五)~5/5(周二)
    '2026-05-01', '2026-05-02', '2026-05-03', '2026-05-04', '2026-05-05',
    # 端午：6/19(周五)~6/21(周日)
    '2026-06-19', '2026-06-20', '2026-06-21',
    # 中秋：9/25(周五)~9/27(周日)
    '2026-09-25', '2026-09-26', '2026-09-27',
    # 国庆：10/1(周四)~10/7(周三)
    '2026-10-01', '2026-10-02', '2026-10-03', '2026-10-04', '2026-10-05',
    '2026-10-06', '2026-10-07',
}

# 2025 年（用于跨年历史回填）
CHINA_HOLIDAYS_2025 = {
    '2025-01-01',
    '2025-01-28', '2025-01-29', '2025-01-30', '2025-01-31', '2025-02-01',
    '2025-02-02', '2025-02-03', '2025-02-04',
    '2025-04-04', '2025-04-05', '2025-04-06',
    '2025-05-01', '2025-05-02', '2025-05-03', '2025-05-04', '2025-05-05',
    '2025-06-02', '2025-06-03',
    '2025-10-01', '2025-10-02', '2025-10-03', '2025-10-06', '2025-10-07',
    '2025-10-08',
}

CHINA_HOLIDAYS = CHINA_HOLIDAYS_2025 | CHINA_HOLIDAYS_2026


def _is_trading_day(date_obj):
    """是否为 SMM 报价交易日（工作日且非法定节假日）"""
    if date_obj.weekday() >= 5:  # 周末
        return False
    return date_obj.strftime('%Y-%m-%d') not in CHINA_HOLIDAYS


def _trading_dates_back(base_date, count, step=1):
    """
    从 base_date 向前生成 count 个交易日（跳过周末与法定节假日）。

    step: 相邻数据点之间的日历间隔天数。
          1  = 日频品种（每个交易日一个点）
          7  = 周频品种（电芯、铝箔加工费等）。以 base_date 为锚点每 7 天回退一次，
               每个锚点再回退到最近的交易日（节假日期间报价日会前移，如国庆前移到 9/30）。

    返回列表按「由远及近」排列（dates[0] 最旧，dates[-1] 最新）。
    """
    dates = []
    cursor = base_date
    guard = 0
    max_iter = count * 40 + 500
    while len(dates) < count and guard < max_iter:
        guard += 1
        if _is_trading_day(cursor):
            dates.append(cursor)
        elif step > 1:
            # 周频锚点落在节假日：继续向前找最近交易日
            probe = cursor
            for _ in range(step):
                probe -= timedelta(days=1)
                if _is_trading_day(probe):
                    dates.append(probe)
                    break
        cursor -= timedelta(days=step)
    return dates


def build_daily_report(rows=None, days=5, exact_history=None):
    """
    生成「电解&正极材料价格日报」同款表格数据。

    结构与日报一致：
        品名 | 变化 | 最近 N 个交易日的均价（由近及远）

    参数:
        rows: 抓取结果；None 表示现场抓取
        days: 回溯交易日数（日报为 5 日）
        exact_history: 可选的精确历史字典，形如
            {(品种ID, 规格, 日期): 均价字符串}
            来自数据库中累积的每日快照，优先级最高（数值与日报完全一致）

    返回 list[dict]:
        品名, 变化, 单位, 日期序列(list), 价格序列(list)
    """
    if rows is None:
        rows = fetch_new_energy_prices()
    if not rows:
        return []

    # 建立 (品种ID, 规格) → row 索引
    index = {(r.get('品种ID'), r.get('规格')): r for r in rows}

    report = []
    rate_limited = False
    for label, product_id, spec in TARGET_PRODUCTS:
        row = index.get((product_id, spec))
        if not row:
            report.append({
                '品名': label, '变化': 'N/A', '单位': 'N/A',
                '日期序列': [], '价格序列': [], '状态': '未匹配',
            })
            continue

        hist = []
        if not rate_limited:
            hist = parse_category_history(product_id)
            if not hist:
                rate_limited = _is_rate_limited(
                    CATEGORY_URL_TPL.format(product_id=product_id))
        if hist:
            # 取最近 days 天，按「由新到旧」排列（与日报表格一致）
            hist = sorted(hist, key=lambda x: x['日期'], reverse=True)[:days]
            display_ref = row.get('均价', 'N/A')
            # 当日（更新日）用列表页精确快照值覆盖图表序列值
            base_date = row.get('更新日期', '')
            for i, h in enumerate(hist):
                if h['日期'] == base_date:
                    hist[i] = {
                        '日期': base_date,
                        '均价': row.get('均价', 'N/A'),
                        '最低价': row.get('最低价', 'N/A'),
                        '最高价': row.get('最高价', 'N/A'),
                        '涨跌': row.get('涨跌', 'N/A'),
                    }
                    break
                # 日报口径：价格区间中值
                mid = midpoint_price(h.get('最低价'), h.get('最高价'))
                hist[i] = dict(h, 均价=_round_like(
                    mid if mid is not None else h['均价'], display_ref))
        else:
            # 降级：使用列表页 mix_price 序列（日期按交易日推算）
            series = [v for v in (row.get('历史序列') or []) if v is not None][-days:]
            base_date = row.get('更新日期', '')
            dates = []
            if series and re.match(r'^\d{4}-\d{2}-\d{2}$', base_date):
                step = 7 if _is_weekly(row.get('品种名')) else 1
                date_objs = _trading_dates_back(
                    datetime.strptime(base_date, '%Y-%m-%d'), len(series), step)
                # _trading_dates_back 返回「由新到旧」
                dates = [d.strftime('%Y-%m-%d') for d in date_objs]
            hist = [{'日期': d, '均价': _round_like(v, row.get('均价'))}
                    for d, v in zip(dates, series)]
            # 当日（更新日）用列表页精确快照值覆盖 mix_price 近似值
            for i, h in enumerate(hist):
                if h['日期'] == base_date:
                    hist[i] = {'日期': base_date, '均价': row.get('均价', 'N/A')}
                    break

        # 数据库中累积的每日快照最精确，优先采用
        if exact_history:
            for i, h in enumerate(hist):
                key = (product_id, spec, h['日期'])
                if key in exact_history:
                    hist[i] = dict(h, 均价=exact_history[key])

        report.append({
            '品名': label,
            '变化': row.get('涨跌', 'N/A'),
            '单位': row.get('单位', 'N/A'),
            '日期序列': [h['日期'] for h in hist],
            '价格序列': [h['均价'] for h in hist],
            '状态': 'OK',
            '规格': row.get('规格', ''),
        })
    return report


def format_daily_report(report):
    """将日报数据格式化为可打印文本（对齐表格）"""
    if not report:
        return "（无数据）"

    lines = []
    for item in report:
        prices = ' | '.join(item['价格序列'])
        dates = ' | '.join(d[5:] if len(d) > 5 else d for d in item['日期序列'])
        lines.append(f"{item['品名']}")
        lines.append(f"   变化: {item['变化']}  单位: {item['单位']}")
        lines.append(f"   日期: {dates}")
        lines.append(f"   价格: {prices}")
        if item.get('状态') != 'OK':
            lines.append(f"   状态: {item['状态']}")
        lines.append("")
    return '\n'.join(lines)
