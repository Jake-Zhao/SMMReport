# -*- coding: utf-8 -*-
"""
事实包生成：lithium_daily.json + 历史库  ->  facts.json

职责边界
--------
本脚本只做**确定性计算**，不下任何判断性结论（不写"利好/利空/建议"）。
论点、建议由 agent 读取 facts.json 后写入 narrative.json；
verify_narrative.py 再用 facts.json 校验叙事里的数字与方向。

facts.json 的内容
-----------------
meta            基准日、采集时间、数据质量（跨日占比、非最新报价日品种）
items           每个品种：今日价/涨跌/涨跌幅/方向词 + 历史趋势
                （5 日、全窗口涨跌，区间分位，连涨连跌，是否反转，样本天数）
board_tally     各板块涨/跌/平家数、涨跌幅中位数
cost            碳酸锂 -> 磷酸铁锂 -> 电芯 成本传导折算、路线成本差
basis           期现基差（现货取本表，期货取采集值，日期必须对齐）
assumptions     外部假设（单耗、折算系数）

用法：
    python build_facts.py [lithium_daily.json] [facts.json]
"""
import os
import sys
import json
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 外部假设（与 generate 脚本页脚口径一致，改动需同步）
LFP_LI2CO3_INTENSITY = 0.234
LFP_TO_CELL_FACTOR = 0.26
HISTORY_DAYS = 60            # 向库里最多回溯的交易日
BASIS_THRESHOLD_PCT = 1.0    # 基差率阈值，仅作为事实字段，不下结论

# 我方不直接采购（电解液/金属锂链上游）
NOT_DIRECT = ('电池级金属锂', '六氟磷酸锂', '电池级氟化锂')

FUT_TO_SPOT = {
    '碳酸锂主连': '电池级碳酸锂',
    '沪镍主连': 'SMM 1#电解镍',
    '沪铜主连': 'SMM 1#电解铜',
    '沪铝主连': 'SMM A00铝',
    '沪锌主连': 'SMM 0#锌锭',
    '沪锡主连': 'SMM 1#锡',
    '沪铅主连': 'SMM 1#铅锭',
}


def term_fields(fname, spot, term, day, continuous_settle):
    """只使用同日、有效且顺序可确定的结算行；不以重名价格冒充合约身份。"""
    rows = (term or {}).get(fname) or []
    if not spot or spot <= 0 or not day:
        return {}
    priced = sorted(
        (r for r in rows if r.get('日期') == day and r.get('合约')
         and r.get('月份') and r.get('结算价') and r['结算价'] > 0),
        key=lambda r: r['月份'],
    )
    if not priced or len({r['合约'] for r in priced}) != len(priced):
        return {}
    near = priced[0]
    near_fields = {
        '近月合约': near['合约'], '近月结算价': near['结算价'], '近月结算日': day,
        '近月基差': r2(spot - near['结算价'], 1),
        '近月基差率_pct': r2((spot - near['结算价']) / spot * 100, 2),
    }
    candidates = [r for r in priced if r.get('主力') and r['结算价'] == continuous_settle]
    if len(candidates) != 1:
        return near_fields
    main = candidates[0]
    return {
        **near_fields,
        '主力合约': main['合约'], '主力结算价': main['结算价'], '主力结算日': day,
        '月差': r2(near['结算价'] - main['结算价'], 1),
        '月差_pct': r2((near['结算价'] - main['结算价']) / spot * 100, 2),
        '近月即主力': near['合约'] == main['合约'],
    }


def fnum(v):
    if v is None:
        return None
    try:
        s = str(v).replace(',', '').replace('+', '').strip()
        if s in ('', 'N/A', '—', '-'):
            return None
        return float(s)
    except (TypeError, ValueError):
        return None


def word(v):
    if v is None:
        return None
    return '涨' if v > 0 else ('跌' if v < 0 else '平')


def r2(v, n=2):
    return None if v is None else round(v, n)


def load_history(db_path):
    """返回 (dates, {品种: [价格或None]})，最多 HISTORY_DAYS 个交易日。"""
    os.environ['SMM_DB_PATH'] = db_path
    import collect_lithium_daily as cld     # 依赖 SMM_DB_PATH，必须先设环境变量
    if not os.path.exists(db_path):
        return [], {}
    return cld.build_history_matrix(days=HISTORY_DAYS)


def series_for(name, today_row, dates, matrix, cutoff=None):
    """取该品种按日期去重的 [(date, price)]，并用今日行补齐/覆盖最新日。
    cutoff：基准日。晚于基准日的历史一律不用，保证重建旧日期的事实包结果不变。"""
    by_date = {}
    for d, p in zip(dates, matrix.get(name, [])):
        if cutoff and str(d)[:10] > cutoff:
            continue
        if p is not None:
            by_date[d] = float(p)
    td, tp = today_row.get('日期'), fnum(today_row.get('均价'))
    if td and tp is not None:
        by_date[td] = tp
    return sorted(by_date.items())


def trend(series):
    """由 [(date, price)] 计算趋势事实。样本不足时对应字段为 None。"""
    n = len(series)
    out = {'sample_days': n,
           'first_date': series[0][0] if n else None,
           'last_date': series[-1][0] if n else None}
    if n < 2:
        return out
    prices = [p for _, p in series]
    last = prices[-1]

    def chg_back(k):
        if n <= k:
            return None, None, None
        base_d, base = series[-1 - k]
        return base_d, last - base, (last / base - 1) * 100 if base else None

    d5, c5, p5 = chg_back(5)
    out.update({
        'chg_5obs': r2(c5), 'chg_5obs_pct': r2(p5), 'chg_5obs_base_date': d5,
        'chg_window': r2(last - prices[0]),
        'chg_window_pct': r2((last / prices[0] - 1) * 100) if prices[0] else None,
        'window_high': max(prices), 'window_low': min(prices),
        'window_high_date': series[prices.index(max(prices))][0],
        'window_low_date': series[prices.index(min(prices))][0],
        # 分位：窗口内不高于当前价的观测占比（0=窗口最低，100=窗口最高）
        'percentile': r2(sum(1 for x in prices if x <= last) / n * 100, 0),
    })
    # 连涨/连跌（按相邻观测点，最新一步为起点向前数）
    steps = [prices[i] - prices[i - 1] for i in range(1, n)]
    last_dir = (steps[-1] > 0) - (steps[-1] < 0)
    streak = 0
    if last_dir != 0:
        for s in reversed(steps):
            if ((s > 0) - (s < 0)) == last_dir:
                streak += 1
            else:
                break
    prev_dir = 0
    if len(steps) >= 2 and streak < len(steps):
        s = steps[-1 - streak]
        prev_dir = (s > 0) - (s < 0)
    out.update({
        'streak_len': streak,
        'streak_dir': word(last_dir) if last_dir else '平',
        # 反转：最新一步方向与此前一段方向相反
        'reversal': bool(last_dir and prev_dir and last_dir != prev_dir),
        'prev_move_dir': word(prev_dir) if prev_dir else None,
    })
    return out


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else 'data/lithium_daily.json'
    dst = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.abspath(src)), 'facts.json')
    with open(src, encoding='utf-8') as f:
        data = json.load(f)
    rows = data['rows']
    cons = data.get('date_consistency') or {}
    latest = cons.get('latest') or (data['price_dates'][-1]
                                    if data.get('price_dates') else None)

    db_path = os.environ.get('SMM_DB_PATH') or os.path.join(
        os.path.dirname(os.path.abspath(src)), 'metal_prices.db')
    dates, matrix = load_history(db_path)

    # ---------- items ----------
    items = []
    idx = {}
    for r in rows:
        chg = fnum(r.get('涨跌'))
        rate = fnum(r.get('涨跌幅'))
        name = r['品种']
        role = 'output' if r['板块'] == '电芯成品' else 'input'
        it = {
            '品种': name, '板块': r['板块'], '单位': r.get('单位'),
            '报价日': r.get('日期'), '是最新报价日': bool(r.get('日期')) and latest is not None and r.get('日期') >= latest,
            '均价': fnum(r.get('均价')), '最低价': fnum(r.get('最低价')),
            '最高价': fnum(r.get('最高价')),
            '涨跌': chg, '涨跌幅_pct': r2(rate * 100, 2) if rate is not None else None,
            '方向': word(chg),
            # 我方角色：input=我方采购的投入品（涨价=成本上行）；
            # output=行业成品价（反映售价环境，涨价=售价环境改善）
            '角色': role,
            '我方直接采购': name not in NOT_DIRECT and r['板块'] != '电芯成品',
        }
        it['trend'] = trend(series_for(name, r, dates, matrix, latest))
        items.append(it)
        idx[name] = it

    # ---------- board_tally ----------
    boards = {}
    for it in items:
        boards.setdefault(it['板块'], []).append(it)
    board_tally = {}
    for b, lst in boards.items():
        rates = [x['涨跌幅_pct'] for x in lst if x['涨跌幅_pct'] is not None]
        board_tally[b] = {
            '品种数': len(lst),
            '涨': sum(1 for x in lst if (x['涨跌'] or 0) > 0),
            '跌': sum(1 for x in lst if (x['涨跌'] or 0) < 0),
            '平': sum(1 for x in lst if (x['涨跌'] or 0) == 0),
            '涨跌幅中位数_pct': r2(statistics.median(rates)) if rates else None,
            '涨品种': [x['品种'] for x in lst if (x['涨跌'] or 0) > 0],
            '跌品种': [x['品种'] for x in lst if (x['涨跌'] or 0) < 0],
            '平品种': [x['品种'] for x in lst if (x['涨跌'] or 0) == 0],
        }

    # ---------- cost ----------
    li = idx.get('电池级碳酸锂')
    lfp = idx.get('磷酸铁锂 2.50g/cm³')
    tern = idx.get('6系三元材料（单晶/动力型）')
    li_chg = li['涨跌'] if li else None
    lfp_chg = lfp['涨跌'] if lfp else None
    tern_chg = tern['涨跌'] if tern else None
    cost_delta = li_chg * LFP_LI2CO3_INTENSITY if li_chg is not None else None
    pass_rate = None
    if cost_delta and lfp_chg and (cost_delta > 0) == (lfp_chg > 0):
        pass_rate = lfp_chg / cost_delta
    cost = {
        'li_carbonate_chg': li_chg,
        'lfp_chg': lfp_chg,
        'ternary_chg': tern_chg,
        'lfp_cost_delta_per_t': r2(cost_delta, 1),
        'lfp_pass_rate_pct': r2(pass_rate * 100, 0) if pass_rate is not None else None,
        'lfp_chg_per_t_cell': r2(lfp_chg * LFP_TO_CELL_FACTOR, 1) if lfp_chg is not None else None,
        'lfp_cost_delta_per_t_cell': r2(cost_delta * LFP_TO_CELL_FACTOR, 1) if cost_delta is not None else None,
        'route_gap_abs': r2(abs(lfp_chg - tern_chg), 0) if (lfp_chg is not None and tern_chg is not None) else None,
    }

    # ---------- basis（现货取本表，期货取采集；日期不齐则不出）----------
    futures = data.get('futures') or []
    fut_date = futures[0].get('日期') if futures else None
    fut_align = futures[0].get('对齐说明', '') if futures else ''
    fut_px = {f['名称']: f for f in futures}
    term = data.get('term_structure') or {}
    basis = []
    # 逐日结算价历史：期货对齐到现货日后，接口的「昨结算」就是当日结算价，
    # 不再是前一交易日结算价，所以前一日结算价必须从自己存的历史里取。
    hist_path = os.path.join(os.path.dirname(os.path.abspath(dst)), 'futures_settle_history.json')
    try:
        with open(hist_path, encoding='utf-8') as _hf:
            settle_hist = json.load(_hf)
    except (OSError, ValueError):
        settle_hist = {}
    settlements_by_day = {}
    for fname, sname in FUT_TO_SPOT.items():
        f, s = fut_px.get(fname), idx.get(sname)
        if not f or not s or not s['均价'] or s['均价'] <= 0:
            continue
        row_date = f.get('日期')
        if not row_date or s['报价日'] != row_date:
            continue
        # 基差统一用【结算价】口径：SMM 现货与期货结算价都是日级价格，可比；
        # 收盘价是盘中最后一笔，时点与现货报价不同，只作参考字段。
        settle = f.get('结算价')
        if not settle or settle <= 0:
            print(f'[WARN] {fname} 无有效结算价（可能尚未结算），不出基差')
            continue
        close_px = f.get('最新价')
        b = s['均价'] - settle
        rate = b / s['均价'] * 100 if s['均价'] else 0.0
        settlements_by_day.setdefault(row_date, {})[fname] = settle
        if '前一日结算价' in f:
            # 日 K 线对齐：前一日结算价由接口直接给出，不依赖自存历史
            prev_settle = f.get('前一日结算价')
            if prev_settle is None:
                print(f'[WARN] {fname} 日 K 线缺前一交易日结算价，不出前一日基差与期货涨跌')
        elif f.get('对齐说明'):
            # 退路（日 K 线不可用时的昨结算推算）：昨结算 == 当日结算，前一日要从自存历史取
            prev_dates = sorted(d for d, prices in settle_hist.items() if d < row_date and fname in prices)
            prev_settle = settle_hist[prev_dates[-1]][fname] if prev_dates else None
            if prev_settle is None:
                print(f'[WARN] {fname} 缺前一交易日结算价历史，不出前一日基差与期货涨跌')
        else:
            prev_settle = f.get('昨结算')
        settle_chg = (settle - prev_settle) / prev_settle * 100 if prev_settle else None
        close_rate = (s['均价'] - close_px) / s['均价'] * 100 if (close_px and s['均价']) else None
        # 前一交易日基差：前现货价（均价-涨跌）对期货昨结算价，两者同为上一交易日【结算价】口径，
        # 与当日基差口径一致，基差率变动才可比
        prev_spot = (s['均价'] - s['涨跌']) if s.get('涨跌') is not None else None
        if prev_spot and prev_settle and s['报价日'] == row_date:
            prev_b = prev_spot - prev_settle
            prev_basis = {'前一日现货价': r2(prev_spot, 1), '期货昨结算': r2(prev_settle, 1),
                          '前一日基差': r2(prev_b, 1),
                          '前一日基差率_pct': r2(prev_b / prev_spot * 100, 2),
                          '基差率变动_pct点': r2(rate - prev_b / prev_spot * 100, 2)}
        else:
            prev_basis = {}
        basis.append({**prev_basis,
            '品种': sname, '期货名': fname, '现货价': s['均价'],
            '现货报价日': s['报价日'], '期货价': settle, '期货价口径': '结算价',
            '基差': r2(b, 1), '基差率_pct': r2(rate, 2),
            '期货涨跌幅_pct': r2(settle_chg, 2),
            '期货收盘价': close_px,
            '期货收盘涨跌幅_pct': r2(f.get('涨跌幅'), 2),
            '收盘口径基差率_pct': r2(close_rate, 2),
            '期货结算日': row_date,
            **term_fields(fname, s['均价'], term, row_date, settle),
            '现货期货同日': s['报价日'] == row_date,
            '高于阈值': abs(rate) >= BASIS_THRESHOLD_PCT,
            '基差方向': '现货升水' if b > 0 else ('现货贴水' if b < 0 else '平水'),
        })

    facts = {
        'meta': {
            'report_date': latest,
            'generated_at': data.get('generated_at'),
            'history_dates_available': len(dates),
            'history_range': [dates[0], dates[-1]] if dates else None,
            'date_consistency': {
                'total': cons.get('total', len(rows)),
                'stale': cons.get('stale', 0),
                'stale_ratio_pct': r2(cons.get('stale', 0) / max(cons.get('total', len(rows)), 1) * 100, 1),
                'warn_threshold_pct': 20,
                'stale_items': [{'品种': x['品种'], '报价日': x['报价日']}
                                for x in items if not x['是最新报价日']],
            },
            'futures_date': fut_date,
            'futures_align_note': fut_align,
            'counts': {
                '品种数': len(items),
                '涨': sum(1 for x in items if (x['涨跌'] or 0) > 0),
                '跌': sum(1 for x in items if (x['涨跌'] or 0) < 0),
                '平': sum(1 for x in items if (x['涨跌'] or 0) == 0),
            },
        },
        'assumptions': {
            'LFP_LI2CO3_INTENSITY': LFP_LI2CO3_INTENSITY,
            'LFP_TO_CELL_FACTOR': LFP_TO_CELL_FACTOR,
            'BASIS_THRESHOLD_PCT': BASIS_THRESHOLD_PCT,
            'note': '单耗与折算系数为行业通行经验值，未逐厂核对；不含成本占比与加工费，不能据此判断利润分配',
        },
        'cost': cost,
        'basis': basis,
        'board_tally': board_tally,
        'items': items,
    }
    # 指纹：叙事必须针对这一版事实包写成，事实变了指纹就变，旧叙事会被拒绝
    import hashlib
    core = {k: facts[k] for k in ('items', 'basis', 'cost', 'board_tally')}
    facts['meta']['fingerprint'] = hashlib.sha256(
        json.dumps(core, ensure_ascii=False, sort_keys=True).encode('utf-8')
    ).hexdigest()[:16]
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    if settlements_by_day:
        for day, prices in settlements_by_day.items():
            settle_hist.setdefault(day, {}).update(prices)
        keep = sorted(settle_hist)[-30:]
        try:
            with open(hist_path, 'w', encoding='utf-8') as _hf:
                json.dump({k: settle_hist[k] for k in keep}, _hf, ensure_ascii=False, indent=1)
        except OSError as e:
            print(f'[WARN] 结算价历史写入失败：{e}')
    with open(dst, 'w', encoding='utf-8') as f:
        json.dump(facts, f, ensure_ascii=False, indent=1)
    print(f'[INFO] 事实包已生成：{os.path.abspath(dst)}')
    print(f'[INFO] 品种 {len(items)}，基差 {len(basis)} 组，'
          f'历史库 {len(dates)} 个交易日 {facts["meta"]["history_range"]}，'
          f'非最新报价日占比 {facts["meta"]["date_consistency"]["stale_ratio_pct"]}%')


if __name__ == '__main__':
    main()
