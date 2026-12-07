# -*- coding: utf-8 -*-
"""
期货行情采集（新浪财经 hq.sinajs.cn）

用途：为日报的「期现操作」论点提供真实数据。
      电池厂是原材料的**买方**，期现套保的方向与期货投机相反——
      现货升水期货时，买方套保（多头）可降低采购成本。

接口返回字段（国内期货，实测）：
  0 名称  1 时间(HHMMSS)  2 开盘  3 最高  4 最低  5 昨收
  6 买价  7 卖价  8 最新价  9 结算价  10 昨结算  11 买量  12 卖量
  13 成交量  14 持仓量  15 交易所  16 品种  17 日期

注意：**涨跌要用「昨结算」(v[10]) 算**，不是「昨收」(v[5])。
      期货结算价制度下昨收常等于昨结算，用错会算出 0.00% 的假平盘。
"""
import sys
import json
import time
import urllib.request
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

SINA_FUT_URL = 'https://hq.sinajs.cn/list='
HEADERS = {
    'User-Agent': ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                   'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'),
    'Referer': 'https://finance.sina.com.cn',
}

# 需采集的合约：显示名 → 新浪代码
# 连续合约（nf_XXX0）取成交/持仓最大的月份，代码 nf_LC0 等自动指向主力连续
FUTURE_CODES = {
    '碳酸锂主连': 'nf_LC0',
    '沪镍主连': 'nf_NI0',
    '沪铜主连': 'nf_CU0',
    '沪铝主连': 'nf_AL0',
    '沪锌主连': 'nf_ZN0',
    '沪锡主连': 'nf_SN0',
    '沪铅主连': 'nf_PB0',
}

# 现货↔期货配对：用于算基差
# (期货显示名, SMM 现货品种名)
BASIS_PAIRS = [
    ('碳酸锂主连', '电池级碳酸锂'),
    ('沪镍主连', 'SMM 1#电解镍'),
    ('沪铜主连', 'SMM 1#电解铜'),
    ('沪铝主连', 'SMM A00铝'),
    ('沪锌主连', 'SMM 0#锌锭'),
    ('沪锡主连', 'SMM 1#锡'),
    ('沪铅主连', 'SMM 1#铅锭'),
]


def _fetch_raw(codes):
    """一次请求取多个合约，返回 {代码: 原始字段列表}"""
    url = SINA_FUT_URL + ','.join(codes)
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=25) as resp:
        raw = resp.read()
    text = None
    for enc in ('utf-8', 'gbk'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return {}

    out = {}
    for line in text.strip().split('\n'):
        if '"' not in line:
            continue
        code = line.split('=')[0].strip().replace('var hq_str_', '')
        body = line.split('"')[1]
        fields = body.split(',')
        if len(fields) < 18 or not fields[0]:
            continue
        out[code] = fields
    return out


def _f(fields, idx, default=None):
    try:
        return float(fields[idx])
    except (ValueError, IndexError, TypeError):
        return default


def fetch_futures(codes=None):
    """
    取期货行情。

    返回 list[dict]:
      名称, 合约代码, 最新价, 昨结算, 结算价, 开盘, 最高, 最低,
      涨跌幅(%), 成交量, 持仓量, 合约月份, 日期
    """
    codes = codes or list(FUTURE_CODES.values())
    raw = _fetch_raw(codes)
    out = []
    for disp, code in FUTURE_CODES.items():
        if code not in raw:
            continue
        f = raw[code]
        last = _f(f, 8)
        prev_settle = _f(f, 10)
        if last is None or not prev_settle:
            continue
        out.append({
            '名称': disp,
            '合约代码': code,
            '最新价': last,
            '昨结算': prev_settle,
            '结算价': _f(f, 9),
            '开盘': _f(f, 2),
            '最高': _f(f, 3),
            '最低': _f(f, 4),
            '涨跌幅': (last - prev_settle) / prev_settle * 100,
            '成交量': _f(f, 13, 0),
            '持仓量': _f(f, 14, 0),
            '合约月份': f[0].replace(disp.split('主连')[0], '').strip(),
            '日期': f[17],
        })
    return out


def _is_next_gap(gap, spot_d):
    """日历日差 gap 是否等于「现货日的下一个交易日」：次日，或周五→下周一（中间只有周末）。
    法定节假日无日历可查，不处理（节后首日会被判为不可对齐，宁缺毋滥）。"""
    return gap == 1 or (gap == 3 and spot_d.weekday() == 4)


def _is_next_trading_day(spot_d, fut_d):
    return _is_next_gap((fut_d - spot_d).days, spot_d)

# 日 K 线接口：逐日结算价（s）、收盘价（c）、成交量（v），历史任意一天都能取到，
# 因此不依赖「昨结算」推算，也不需要自己存结算价历史；周末、节假日同样适用。
KLINE_URL = ('https://stock2.finance.sina.com.cn/futures/api/json.php/'
             'InnerFuturesNewService.getDailyKLine?symbol=')
_KLINE_CACHE = {}


def _pos(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if x > 0 else None


def fetch_daily_bars(symbol, retries=2):
    """取日 K 线，返回按日期升序的 [{'d','settle','close','volume'}]。
    settle 是交易所逐日结算价；当天尚未结算（盘中）时为 None。网络失败返回 []。"""
    if symbol in _KLINE_CACHE:
        return _KLINE_CACHE[symbol]
    for _ in range(max(1, retries)):
        try:
            req = urllib.request.Request(KLINE_URL + symbol, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode('utf-8', 'replace'))
        except Exception:
            time.sleep(1)
            continue
        bars = []
        for x in data or []:
            if not isinstance(x, dict) or not x.get('d'):
                continue
            bars.append({'d': x['d'], 'settle': _pos(x.get('s')),
                         'close': _pos(x.get('c')), 'volume': _pos(x.get('v')) or 0.0})
        bars.sort(key=lambda b: b['d'])
        _KLINE_CACHE[symbol] = bars
        return bars
    return []


def _bars_at(bars, date):
    """返回 (date 当天的 K 线, date 之前最近一个有结算价的 K 线)"""
    cur = next((b for b in bars if b['d'] == date), None)
    prev = next((b for b in reversed(bars) if b['d'] < date and b['settle']), None)
    return cur, prev


def align_futures_to_spot(futures, spot_date):
    """
    把期货对齐到现货基准日：结算价、前一日结算价都取自日 K 线。

    返回 (期货列表, 是否取自日 K 线)：
      - 基准日有结算价的合约会被保留，日期改为基准日；
      - 基准日尚无结算价（盘中、尚未结算）→ ([], False)，不猜；
      - 日 K 线接口整体不可用 → 退回旧的「昨结算」推算（只认下一交易日）。
    """
    if not futures or not spot_date:
        return futures, False
    out, any_bars = [], False
    for f in futures:
        live_date = f.get('日期')
        sym = FUTURE_CODES.get(f['名称'], '').replace('nf_', '')
        bars = fetch_daily_bars(sym) if sym else []
        any_bars = any_bars or bool(bars)
        cur, prev = _bars_at(bars, spot_date)
        if (not cur or not cur['settle']) and live_date == spot_date \
                and f.get('结算价') and f.get('昨结算'):
            # 日 K 线滞后（如碳酸锂 LC0 晚一天更新），但实时行情已是基准日且已出结算价：
            # 此时实时行情的「昨结算」才是真正的前一交易日结算价，可直接用
            cur = {'settle': f['结算价'], 'close': f.get('最新价')}
            prev = {'settle': f['昨结算']}
        if not cur or not cur['settle']:
            continue
        settle = cur['settle']
        prev_settle = prev['settle'] if prev else None
        close = cur['close'] or settle
        g = dict(f)
        g.update({
            '结算价': settle, '最新价': close, '昨结算': prev_settle,
            '前一日结算价': prev_settle,
            '涨跌幅': (close - prev_settle) / prev_settle * 100 if prev_settle else None,
            '日期': spot_date,
        })
        if live_date != spot_date:
            g['对齐说明'] = f'期货 {live_date} 行情，结算价取自 {spot_date} 的日 K 线（与现货同日）'
        out.append(g)
    if out:
        if len(out) < len(futures):
            miss = [f['名称'] for f in futures if f['名称'] not in {o['名称'] for o in out}]
            print(f'[WARN] 以下期货在 {spot_date} 无结算价，已剔除：{miss}')
        return out, True
    if any_bars:
        return [], False
    return _align_legacy(futures, spot_date)


def _align_legacy(futures, spot_date):
    """
    （日 K 线不可用时的退路）把期货行情对齐到现货基准日。

    **为什么要这一步**：早上开盘后（期货已交易、现货尚未刷新），
    期货接口返回的是**新交易日**的价格，而 SMM 现货仍是**上一交易日**的。
    两者日期不同，基差不可比 —— 硬算出来的基差是假的。

    解法：期货接口的「昨结算价」就是上一交易日的收盘价，
    当期货日期比现货晚一天时，用昨结算价与现货对齐。

    返回 (对齐后的期货列表, 是否发生对齐)
    """
    if not futures or not spot_date:
        return futures, False

    fut_date = futures[0].get('日期')
    if not fut_date or fut_date == spot_date:
        return futures, False

    # 期货日期比现货晚 → 用昨结算价（上一交易日收盘）对齐
    try:
        fut_d = datetime.strptime(fut_date, '%Y-%m-%d')
        spot_d = datetime.strptime(spot_date, '%Y-%m-%d')
    except (ValueError, TypeError):
        return futures, False

    if _is_next_trading_day(spot_d, fut_d):
        aligned = []
        for f in futures:
            if f.get('日期') != fut_date or not f.get('昨结算'):
                continue
            g = dict(f)
            g['最新价'] = f['昨结算']
            g['结算价'] = f['昨结算']      # 对齐后的「结算价」就是现货基准日的结算价
            g['涨跌幅'] = None
            g['日期'] = spot_date
            g['对齐说明'] = f'期货 {fut_date} 的昨结算价（与现货 {spot_date} 同日）'
            aligned.append(g)
        return aligned, True

    # 相差超过一天，无法用昨结算对齐
    return [], False


def compute_basis(futures, spot_index):
    """
    计算基差 = 现货 - 期货。

    spot_index: {SMM 品种名: 现货均价(float)}

    返回 list[dict]:
      品种, 现货价, 期货名, 期货价, 基差, 基差率(%), 期货涨跌幅(%)
    """
    fut_idx = {f['名称']: f for f in futures}
    out = []
    for fut_name, spot_name in BASIS_PAIRS:
        f = fut_idx.get(fut_name)
        s = spot_index.get(spot_name)
        if not f or s is None:
            continue
        # 基差用结算价（日级价格，与 SMM 现货口径可比）；盘中最新价不参与
        settle = f.get('结算价')
        if not settle or settle <= 0:
            continue
        basis = s - settle
        prev = f.get('前一日结算价') if '前一日结算价' in f else f.get('昨结算')
        out.append({
            '品种': spot_name,
            '现货价': s,
            '期货名': fut_name,
            '期货价': settle,
            '基差': basis,
            '基差率': basis / s * 100,
            '期货涨跌幅': (settle - prev) / prev * 100 if prev else None,
        })
    return out


# 期限结构：逐合约取结算价，把「现货对主连」的基差拆成「现期基差」和「月差」
TERM_ROOTS = {'碳酸锂主连': ('LC', 'nf_LC0')}


def _mark_continuous_match(candidates):
    """Match the vendor continuous settlement, not a new market-wide ranking."""
    if not candidates:
        return
    top = max(r['成交量'] for r in candidates)
    winners = [r for r in candidates if r['成交量'] == top]
    if len(winners) == 1:
        winners[0]['主力'] = True


def fetch_term_structure(spot_date, months=18):
    """
    取各交割月合约在现货基准日的结算价（取自各合约日 K 线，周末/节假日同样适用）。
    主连对应合约按同日结算价匹配；多个匹配项以成交量区分，仍并列则不标识。
    日 K 线接口整体不可用时退回 _fetch_term_structure_live。
    """
    if not spot_date:
        return {}
    try:
        spot_d = datetime.strptime(spot_date, '%Y-%m-%d')
    except (ValueError, TypeError):
        return {}
    out = {}
    for disp, (root, cont_code) in TERM_ROOTS.items():
        cont_bars = fetch_daily_bars(cont_code.replace('nf_', ''))
        if not cont_bars:
            return _fetch_term_structure_live(spot_date, months)
        cur, _ = _bars_at(cont_bars, spot_date)
        cont_settle = cur['settle'] if cur else None
        if not cont_settle:
            continue
        rows = []
        y, m = spot_d.year, spot_d.month
        for _ in range(months):
            ym = f'{y % 100:02d}{m:02d}'
            m += 1
            if m > 12:
                y, m = y + 1, 1
            c, p = _bars_at(fetch_daily_bars(f'{root}{ym}'), spot_date)
            if not c or not c['settle']:
                continue
            rows.append({'合约': f'{root}{ym}', '月份': ym, '日期': spot_date,
                         '结算价': c['settle'], '昨结算': p['settle'] if p else None,
                         '成交量': c['volume'], '主力': False})
        cands = [r for r in rows if r['结算价'] == cont_settle]
        _mark_continuous_match(cands)
        if rows:
            out[disp] = rows
    return out


def _fetch_term_structure_live(spot_date, months=18):
    """
    （日 K 线不可用时的退路）取各交割月合约在现货基准日的结算价。

    返回 {期货显示名: [ {合约, 月份, 日期, 结算价, 昨结算, 成交量, 主力} ... ]}，按月份升序。
    结算价口径与 align_futures_to_spot 一致：
      合约日期 == 基准日 且结算价>0 → 用当日结算价；
      合约日期 == 基准日+1 天       → 用昨结算（即基准日结算价）；
      其他                          → 结算价置 None（不猜）。
    只用实际同日结算和成交量标识主连；跨日退路不猜主连身份。
    """
    if not spot_date:
        return {}
    try:
        spot_d = datetime.strptime(spot_date, '%Y-%m-%d')
    except (ValueError, TypeError):
        return {}
    out = {}
    for disp, (root, cont_code) in TERM_ROOTS.items():
        yms = []
        y, m = spot_d.year, spot_d.month
        for _ in range(months):
            yms.append(f'{y % 100:02d}{m:02d}')
            m += 1
            if m > 12:
                y, m = y + 1, 1
        codes = [cont_code] + [f'nf_{root}{ym}' for ym in yms]
        raw = _fetch_raw(codes)
        cont = raw.get(cont_code)
        cont_same = _f(cont, 9) if cont and cont[17] == spot_date else None
        rows = []
        for ym in yms:
            f = raw.get(f'nf_{root}{ym}')
            if not f:
                continue
            fut_date = f[17]
            settle, prev = _f(f, 9), _f(f, 10)
            try:
                gap = (datetime.strptime(fut_date, '%Y-%m-%d') - spot_d).days
            except (ValueError, TypeError):
                gap = None
            if gap == 0 and settle and settle > 0:
                px = settle
            elif prev and _is_next_gap(gap, spot_d):
                px = prev
            else:
                px = None
            rows.append({'合约': f'{root}{ym}', '月份': ym, '日期': fut_date,
                         '结算价': px, '昨结算': prev, '成交量': _f(f, 13, 0),
                         '主力': False})
        cands = [r for r in rows if cont_same and r['日期'] == spot_date
                 and r['结算价'] == cont_same]
        _mark_continuous_match(cands)
        if rows:
            out[disp] = rows
    return out


if __name__ == '__main__':
    futs = fetch_futures()
    print('=' * 76)
    print('期货行情（新浪财经）')
    print('=' * 76)
    for f in futs:
        print(f"  {f['名称']:10s} {f['日期']} 最新={f['最新价']:>10,.0f} "
              f"昨结={f['昨结算']:>10,.0f} 涨跌={f['涨跌幅']:+6.2f}% "
              f"成交={f['成交量']:>10,.0f} 持仓={f['持仓量']:>10,.0f}")
