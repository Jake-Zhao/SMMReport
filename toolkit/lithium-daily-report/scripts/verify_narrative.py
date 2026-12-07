# -*- coding: utf-8 -*-
"""
叙事校验：narrative.json 对照 facts.json

叙事由 agent 读取事实包后撰写，本脚本负责挡住 agent 最容易犯的错：

  1. 叙事不是针对当前事实包写的（指纹不一致 / 文件缺失）   -> 退出码 3
  2. 占位符取不到值、格式错误
  3. 占位符之外出现手写数字（数字必须来自事实包）
  4. 出现不在白名单内的 HTML 标签
  5. 品种名后紧跟的涨跌方向词与事实包方向相反
  6. claims（叙事对事实的断言，如“碳酸锂上涨”“基差低于阈值”）与事实不符
  7. 必填字段缺失、基差表逐行说明未覆盖全部基差品种
  8. 跨日占比超过警戒线却没有风险声明
  9. 过度确定的措辞

用法：
    python verify_narrative.py [facts.json] [narrative.json]
退出码：0 通过；1 有错误；3 叙事缺失或已过期（需要重写）
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.stdout.reconfigure(encoding='utf-8')

from narrative_lib import (PH, ALLOWED_TAGS, get_value, iter_strings,  # noqa: E402
                           load_json, render_narrative, strip_tags)

REQUIRED = [
    'h1', 'lead', 'kpi.li', 'kpi.lfp', 'kpi.tern', 'kpi.basis',
    'chain.caption', 'data_note',
    't1.title', 't1.note', 't1.fig_a', 't1.fig_b', 't1.body', 't1.advice',
    't2.title', 't2.note', 't2.fig', 't2.body', 't2.advice',
    't3.title', 't3.note', 't3.fig', 't3.body', 't3.advice',
    'basis.title', 'basis.rows', 'basis.advice',
]
MIN_CLAIMS = 12
OVERCLAIM = ('必然', '一定会', '肯定', '毫无疑问', '稳赚', '确定无疑')

UP_VERBS = ('上涨', '续涨', '连涨', '走强', '反弹', '上行', '涨')
DOWN_VERBS = ('下跌', '续跌', '连跌', '走弱', '回落', '下行', '跌')
ADV = r'(?:今日|单日|当日|再|续|继续|已|仍|小幅|大幅|明显|同步|全面|连续)*'
VERB_RE = '|'.join(sorted(UP_VERBS + DOWN_VERBS, key=len, reverse=True))


def nested(d, path):
    for k in path.split('.'):
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def name_variants(name):
    """品种名的常见简称：去括号、去 SMM 前缀、去开头“数字+系”/“数字#”、去规格。"""
    v = {name}
    n = re.sub(r'（.*?）|\(.*?\)', '', name).strip()
    v.add(n)
    n2 = n.replace('SMM ', '').strip()
    v.add(n2)
    n3 = re.sub(r'^\d+[系#]', '', n2)
    v.add(n3)
    v.add(n3.split(' ')[0])
    return {x for x in v if len(x) >= 3}


def direction_conflicts(text, facts):
    """品种名（或简称）后紧跟方向词，但方向与事实包相反。"""
    dirs = {}
    for it in facts['items']:
        if it.get('方向') in ('涨', '跌'):
            for v in name_variants(it['品种']):
                dirs.setdefault(v, set()).add(it['方向'])
    # 简称对应的品种里有“平/无数据”的，不参与判定
    out = []
    for v, ds in dirs.items():
        pat = re.compile(re.escape(v) + ADV + r'(?:\d+日)?(' + VERB_RE + ')')
        for m in pat.finditer(text):
            verb = m.group(1)
            say = '涨' if verb in UP_VERBS else '跌'
            if say not in ds:
                out.append(f'「{v}{m.group(0)[len(v):]}」写的是{say}，事实包为{"/".join(sorted(ds))}')
    return sorted(set(out))


def check_claim(c, facts, refs):
    p = c.get('path')
    try:
        v = get_value(p, facts, refs)
    except ValueError as e:
        return f'claim 取值失败：{e}'
    if v is None:
        return f'claim 取不到值：{p}'
    desc = f'{p}={v!r}'
    for op in ('eq', 'ne', 'gt', 'ge', 'lt', 'le'):
        if op in c:
            t = c[op]
            ok = {'eq': v == t, 'ne': v != t,
                  'gt': v > t, 'ge': v >= t, 'lt': v < t, 'le': v <= t}[op]
            if not ok:
                return f'claim 不成立：{desc} 应满足 {op} {t!r}'
    for op in ('eq_path', 'gt_path', 'lt_path'):
        if op in c:
            try:
                o = get_value(c[op], facts, refs)
            except ValueError as e:
                return f'claim 取值失败：{e}'
            ok = {'eq_path': v == o, 'gt_path': v > o, 'lt_path': v < o}[op]
            if not ok:
                return f'claim 不成立：{desc} 应满足 {op[:2]} {c[op]}={o!r}'
    return None


def main():
    facts_path = sys.argv[1] if len(sys.argv) > 1 else 'data/facts.json'
    narr_path = sys.argv[2] if len(sys.argv) > 2 else 'data/narrative.json'
    print('=' * 74)
    print(f'叙事校验：{narr_path}')
    print('=' * 74)

    if not os.path.exists(facts_path):
        print(f'[ERROR] 事实包不存在：{facts_path}（先运行 build_facts.py）')
        return 3
    facts = load_json(facts_path)
    if not os.path.exists(narr_path):
        print('[STALE] 叙事文件不存在。需要 agent 读取 facts.json 撰写 narrative.json，'
              '再运行 narrative_lib.py --stamp 绑定后重跑。')
        return 3
    narr = load_json(narr_path)
    fp_now = facts['meta']['fingerprint']
    fp_narr = (narr.get('meta') or {}).get('facts_fingerprint')
    if fp_narr != fp_now:
        print(f'[STALE] 叙事针对的事实包指纹为 {fp_narr}，当前为 {fp_now}。'
              f'数据已变化，旧叙事不得沿用，需按当前 facts.json 重写。')
        return 3
    print(f'  ✓ 指纹一致 {fp_now}（基准日 {facts["meta"]["report_date"]}）')

    errors, warns = [], []
    refs = narr.get('refs', {})

    # --- 必填字段 ---
    for path in REQUIRED:
        v = nested(narr, path)
        if v in (None, '', [], {}):
            errors.append(f'缺少必填字段：{path}')
    for t in ('t1', 't2', 't3', 'basis'):
        adv = nested(narr, f'{t}.advice')
        if isinstance(adv, list):
            if len(adv) < 2:
                errors.append(f'{t}.advice 少于 2 条')
            for i, a in enumerate(adv):
                if not (isinstance(a, dict) and a.get('h') and a.get('t')):
                    errors.append(f'{t}.advice[{i}] 须为 {{"h":标题,"t":正文}}')

    # --- 占位符能否解析（整体渲染一遍）---
    rendered = None
    try:
        rendered = render_narrative(narr, facts)
        print('  ✓ 全部占位符可解析')
    except ValueError as e:
        errors.append(f'占位符错误：{e}')

    # --- 基差逐行说明覆盖 ---
    rows = nested(narr, 'basis.rows') or {}
    covered = {refs.get(k, k) for k in rows}
    for b in facts['basis']:
        if b['品种'] not in covered:
            errors.append(f'basis.rows 未覆盖基差品种：{b["品种"]}')

    # --- 手写数字 / 标签白名单 / 过度确定措辞 ---
    names = sorted({i['品种'] for i in facts['items']}, key=len, reverse=True)
    for path, text in iter_strings(narr):
        bare = PH.sub('', text)
        for n in names:                       # 品种名自带的数字（6系、A00、2.50g/cm³）放行
            bare = bare.replace(n, '')
        plain = re.sub(r'<[^>]+>', '', bare)
        m = re.search(r'\d+(?:[.,]\d+)*', plain)
        if m:
            errors.append(f'{path} 出现手写数字「{m.group(0)}」——数字必须用占位符取自事实包')
        for tag in re.findall(r'</?\s*([A-Za-z][A-Za-z0-9]*)', bare):
            if tag.lower() not in ALLOWED_TAGS:
                errors.append(f'{path} 出现不允许的标签 <{tag}>')
        for w in OVERCLAIM:
            if w in text:
                errors.append(f'{path} 含过度确定措辞「{w}」')

    # --- 方向词与事实包一致 ---
    if rendered is not None:
        for path, text in iter_strings(rendered):
            for msg in direction_conflicts(strip_tags(text), facts):
                errors.append(f'{path} 方向与事实矛盾：{msg}')
        print('  ✓ 品种名后的方向词检查完成' if not any('方向与事实矛盾' in e for e in errors)
              else '  ✗ 方向词检查发现矛盾')

    # --- claims ---
    claims = narr.get('claims') or []
    if len(claims) < MIN_CLAIMS:
        errors.append(f'claims 只有 {len(claims)} 条，少于 {MIN_CLAIMS} 条——叙事里每个方向性断言都应有对应 claim')
    bad = 0
    for c in claims:
        msg = check_claim(c, facts, refs)
        if msg:
            errors.append(msg)
            bad += 1
    print(f'  {"✓" if not bad else "✗"} claims {len(claims) - bad}/{len(claims)} 成立')

    # --- 跨日风险 ---
    dc = facts['meta']['date_consistency']
    if dc['stale_ratio_pct'] > dc['warn_threshold_pct']:
        risk = narr.get('risk') or ''
        if '跨日' not in risk:
            errors.append(f'更早报价日占比 {dc["stale_ratio_pct"]}% 超过 {dc["warn_threshold_pct"]}% 警戒线，'
                          f'narrative.risk 必须含「跨日」风险声明')

    # --- 篇幅（首屏可读性）---
    if rendered is not None:
        h1_len = len(strip_tags(rendered.get('h1', '')))
        lead_len = len(strip_tags(rendered.get('lead', '')))
        if h1_len > 70:
            warns.append(f'h1 渲染后 {h1_len} 字，偏长')
        if lead_len > 700:
            warns.append(f'lead 渲染后 {lead_len} 字，偏长（首屏 10 秒读不完）')

    print()
    for w in warns:
        print(f'  ⚠ {w}')
    if errors:
        print(f'✗ 叙事校验未通过，共 {len(errors)} 项：')
        for e in errors:
            print(f'  - {e}')
        return 1
    print('★ 叙事校验通过：数字全部来自事实包，方向与 claims 与事实一致')
    return 0


if __name__ == '__main__':
    sys.exit(main())
