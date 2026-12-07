# -*- coding: utf-8 -*-
"""
独立校验：用外部公开基准核对采集数据的准确性与口径

⚠️ 校验的前提是「口径可比」。不同机构对同一品种的报价口径本就不同
   （含税与否、计价基准、报价主体），直接比对会得出「数据错误」的假结论。
   因此本表只使用**口径明确可比**的基准；口径不一致的一律单独标注为
   「口径差异」而非「不一致」。

校验源（独立于 SMM 的第三方）：
  1. 同花顺 iFinD      电池级碳酸锂 10/26 = 98300，涨 1300（+1.34%）
  2. Mysteel          硫酸钴 10/26 市场价 49000（区间 48000-50000）
  3. 华源证券周报      碳酸锂 9.70 万/吨；锂辉石精矿 1485 美元/吨
  4. 东营市发改委      铜 1# 108790；铝 A00 23680；锡 372000（10/26 10:00 采集）
  5. 找锰网/鑫椤资讯    电解铜 11.072-11.076 万/吨；电解铝 2.359-2.363 万/吨
     —— 该源为「含税、主流市场对外报价」，与 SMM 口径存在系统性差异

这一步是 huashu-excel 要求的「独立校验来源」：
verify_numbers.py 只能验算术，无法确认数据源本身是否可信。
"""
import sys
import csv
import json

sys.stdout.reconfigure(encoding='utf-8')

# 口径差异项：机构口径不同，不作对错判定，只记录差异幅度
CALIBER_DIFF = {
    '电池级硫酸镍': ('找锰网/鑫椤', 30000, 32000,
                 '鑫椤为含税主流市场对外报价，SMM 为现货均价口径'),
    '硫酸钴': ('找锰网/鑫椤', 66500, 72500,
            '鑫椤含税报价 vs SMM 现货均价；Mysteel 同口径为 49000'),
    '6系三元材料（单晶/动力型）': ('找锰网/鑫椤', 160200, 164900,
                     '鑫椤为含税区间报价，SMM 为散粒现货均价'),
}

# 上述外部基准对应的报价日。数据基准日与此不同时，外部比对整体跳过（不算通过也不算失败）
BENCHMARK_DATE = '2026-10-26'

# 口径可比项：(品种, 来源, 外部值, 单位, 容差)
# ⚠️ 每个基准必须带报价日期；日期不可比的不列入本表
EXTERNAL_BENCHMARKS = [
    ('电池级碳酸锂', '同花顺iFinD 10-26', 98300, '元/吨', 0.001),
    ('硫酸钴', 'Mysteel 10-26', 49000, '元/吨', 0.05),
    ('SMM 1#电解铜', '东营市发改委 10-26 10:00', 108790, '元/吨', 0.01),
    ('SMM A00铝', '东营市发改委 10-26 10:00', 23680, '元/吨', 0.02),
    ('SMM 1#锡', '东营市发改委 10-26 10:00', 372000, '元/吨', 0.04),
    ('磷酸铁锂 2.50g/cm³', '找锰网/鑫椤 10-26', 43200, '元/吨', 0.02),
    ('电池级氢氧化锂（微粉）', '找锰网/鑫椤 10-26', 93000, '元/吨', 0.02),
]

# 日期不可比项：仅记录，不作对错判定
DATE_MISMATCH = [
    ('锂辉石精矿（CIF中国）指数', '华源证券周报（周均价，非当日）', 1485),
]


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else 'data/lithium_daily.csv'
    with open(src, encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    index = {r['品种']: r for r in rows}

    print('=' * 78)
    print('独立校验 A：口径可比项 —— 采集值 vs 外部公开基准')
    print('=' * 78)
    ok = mismatch = 0
    data_date = max((r.get('日期') or '') for r in rows) if rows else ''
    bench_applicable = (data_date == BENCHMARK_DATE)
    if not bench_applicable:
        print(f'  [跳过] 外部基准为 {BENCHMARK_DATE} 的人工核对值，本次数据基准日 {data_date}，'
              f'日期不对齐，不比对（需要新日期的外部基准时更新 BENCHMARK_DATE 与基准值）')
    for name, src, ext, unit, tol in (EXTERNAL_BENCHMARKS if bench_applicable else []):
        row = index.get(name)
        if not row:
            print(f'  ✗ {name:26s} 采集数据中缺失')
            mismatch += 1
            continue
        try:
            got = float(row['均价'])
        except (TypeError, ValueError):
            print(f'  ✗ {name:26s} 采集值非数值: {row["均价"]!r}')
            mismatch += 1
            continue
        diff = got - ext
        diff_pct = abs(diff) / ext if ext else 0
        good = diff_pct <= tol
        ok += good
        mismatch += (not good)
        flag = '✓' if good else '✗'
        print(f'  {flag} {name:26s} 采集={got:>10,.1f}  外部={ext:>10,.1f}  '
              f'偏差={diff_pct * 100:>5.2f}%  容差{tol * 100:.1f}%  [{src}]')

    print(f'\n  口径可比项结果：一致 {ok} / 不一致 {mismatch}')

    print()
    print('=' * 78)
    print('日期不可比项 —— 记录差异，不作对错判定')
    print('=' * 78)
    for name, src, ext in DATE_MISMATCH:
        row = index.get(name)
        if not row:
            print(f'  · {name:26s} 采集数据中缺失')
            continue
        try:
            got = float(row['均价'])
        except (TypeError, ValueError):
            continue
        diff_pct = (got - ext) / ext * 100 if ext else 0
        print(f'  · {name:26s} 采集={got:>10,.1f}  外部={ext:>10,.1f}  '
              f'差异={diff_pct:>+6.2f}%')
        print(f'      原因：{src}（报价时点与本表基准日不同，不可直接比对）')

    print()
    print('=' * 78)
    print('独立校验 B：口径差异项 —— 记录差异幅度，不作对错判定')
    print('=' * 78)
    for name, (src, lo, hi, note) in CALIBER_DIFF.items():
        row = index.get(name)
        if not row:
            print(f'  · {name:26s} 采集数据中缺失')
            continue
        try:
            got = float(row['均价'])
        except (TypeError, ValueError):
            continue
        ext = (lo + hi) / 2
        diff_pct = (got - ext) / ext * 100 if ext else 0
        print(f'  · {name:26s} 采集={got:>10,.1f}  外部[{lo:,}-{hi:,}]均值={ext:>10,.1f}  '
              f'差异={diff_pct:>+6.2f}%')
        print(f'      原因：{note}')

    # 内部一致性检查：均价必须落在 [最低价, 最高价] 内
    print()
    print('=' * 78)
    print('内部一致性：均价 ∈ [最低价, 最高价]')
    print('=' * 78)
    bad = 0
    for r in rows:
        try:
            avg = float(r['均价'])
            lo = float(r['最低价'])
            hi = float(r['最高价'])
        except (TypeError, ValueError):
            continue
        if not (lo - 1e-6 <= avg <= hi + 1e-6):
            print(f'  ✗ {r["品种"]:26s} 均价={avg} 不在 [{lo}, {hi}] 内')
            bad += 1
    if bad == 0:
        print('  ✓ 全部通过：每个品种的均价都落在其价格区间内')

    # 涨跌幅一致性
    print()
    print('=' * 78)
    print('内部一致性：涨跌 ÷ 前收盘 ≈ 涨跌幅')
    print('=' * 78)
    bad2 = 0
    checked = 0
    for r in rows:
        try:
            chg = float(str(r['涨跌']).replace('+', ''))
            rate = float(r['涨跌幅'])
        except (TypeError, ValueError):
            continue
        prev = float(r['均价']) - chg
        if prev <= 0:
            continue
        implied = chg / prev
        checked += 1
        if abs(implied - rate) > 0.002:
            print(f'  ✗ {r["品种"]:26s} 隐含={implied:+.4%} 表内={rate:+.4%}')
            bad2 += 1
    if bad2 == 0:
        print(f'  ✓ 全部通过（{checked} 个品种，容差 0.2pct）')

    print()
    total_bad = mismatch + bad + bad2
    if total_bad == 0:
        print('★ 校验通过：口径可比项全部一致，内部一致性全部通过。')
    else:
        print(f'⚠ 存在 {total_bad} 项待查。')
    if total_bad:
        return 1
    if not bench_applicable:
        # 外部比对被整体跳过：不是通过。用独立退出码 4，让流水线汇总如实显示「未比对」
        print('◇ 外部基准未比对（日期不对齐），上面的“通过”只代表内部一致性。')
        return 4
    return 0


if __name__ == '__main__':
    sys.exit(main())
