# -*- coding: utf-8 -*-
"""
变异测试：验证「事实包 → 叙事 → 校验 → 生成」这条链是活的。

叙事不再由脚本模板写出，所以测试对象变了：

  [1] 数字跟着事实走：把涨跌额 ×7 重算事实包，用同一份叙事重新渲染，
      关键品种的 ×7 数字必须出现在正文里（说明数字来自占位符而非手写）。
  [2] 方向写反会被拦住：把碳酸锂涨跌额反号，叙事不改，
      verify_narrative 必须报错（claims / 方向词检查是活的）。
  [3] 手写数字会被拦住：往叙事里塞一个手写数字，verify_narrative 必须报错。
  [4] 旧叙事不能沿用：事实变了不重新 stamp，verify_narrative 必须退出码 3。

期望值全部从原始数据动态计算，不写死。
"""
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from narrative_lib import load_json, render_narrative, iter_strings, strip_tags  # noqa: E402

KEY_ITEMS = ['电池级碳酸锂', '磷酸铁锂 2.50g/cm³', '6系三元材料（单晶/动力型）']


def mutate_rows(src, dst, factor=7, flip=None):
    """factor：涨跌额与涨跌幅同乘；flip：把指定品种的涨跌额/涨跌幅反号。"""
    data = load_json(src)
    for r in data['rows']:
        for k in ('涨跌', '涨跌幅'):
            try:
                v = float(str(r[k]).replace('+', ''))
            except (TypeError, ValueError, KeyError):
                continue
            v = v * factor
            if flip and r['品种'] in flip:
                v = -v
            r[k] = v
        try:
            r['均价'] = float(r['均价'])
        except (TypeError, ValueError):
            pass
    with open(dst, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return data


def py(script, *args, env=None):
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, '-u', os.path.join(HERE, script), *args],
                          capture_output=True, text=True, encoding='utf-8', env=e)


def build_facts(src_json, dst_facts, db):
    r = py('build_facts.py', src_json, dst_facts, env={'SMM_DB_PATH': db})
    if r.returncode != 0:
        raise RuntimeError(f'build_facts 失败：{r.stderr[-400:]}')
    return load_json(dst_facts)


def stamp(facts_path, narr_path):
    r = py('narrative_lib.py', '--stamp', facts_path, narr_path)
    if r.returncode != 0:
        raise RuntimeError(f'stamp 失败：{r.stderr[-400:]}')


def main():
    src = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else 'data/lithium_daily.json')
    base_dir = os.path.dirname(src)
    facts_path = os.path.join(base_dir, 'facts.json')
    narr_path = os.path.join(base_dir, 'narrative.json')
    # 历史库：环境变量 > 同目录 > 归档目录的上两级（data/archive/<日期>/ -> data/）
    db = os.environ.get('SMM_DB_PATH')
    if not db:
        for cand in (os.path.join(base_dir, 'metal_prices.db'),
                     os.path.join(base_dir, '..', '..', 'metal_prices.db')):
            if os.path.exists(cand):
                db = os.path.abspath(cand)
                break
        else:
            db = os.path.join(base_dir, 'metal_prices.db')
    for p in (src, facts_path, narr_path):
        if not os.path.exists(p):
            print(f'[ERROR] 缺少 {p}，先跑到叙事校验通过')
            return 2

    tmp = tempfile.mkdtemp(prefix='lithium_mut_')
    # build_facts 从自己输出目录读「前一日期货结算价」历史；临时目录里没有就会缺期货涨跌幅
    for _cand in (os.path.join(base_dir, 'futures_settle_history.json'),
                  os.path.join(base_dir, '..', '..', 'futures_settle_history.json')):
        if os.path.exists(_cand):
            shutil.copy2(_cand, os.path.join(tmp, 'futures_settle_history.json'))
            break
    base_facts = load_json(facts_path)
    narr = load_json(narr_path)
    results = []

    print('=' * 70)
    print('变异测试：事实包 → 叙事 → 校验 链路')
    print('=' * 70)

    # ---- [1] 涨跌额 ×7：数字必须跟着事实变 ----
    m_json = os.path.join(tmp, 'm7.json')
    m_facts_p = os.path.join(tmp, 'm7_facts.json')
    mutate_rows(src, m_json, factor=7)
    m_facts = build_facts(m_json, m_facts_p, db)
    base_txt = strip_tags(' '.join(t for _, t in iter_strings(render_narrative(narr, base_facts))))
    mut_txt = strip_tags(' '.join(t for _, t in iter_strings(render_narrative(narr, m_facts))))
    base_items = {i['品种']: i for i in base_facts['items']}
    hit, tot = 0, 0
    print('\n[1] 涨跌额 ×7 后，叙事渲染出的数字是否随之变化')
    for n in KEY_ITEMS:
        chg = (base_items.get(n) or {}).get('涨跌')
        if chg in (None, 0):
            continue
        want = f'{abs(chg) * 7:,.0f}'
        # 叙事不一定逐品种都引用；引用了则必须是变异后的数
        used = re.search(re.escape(f'{abs(chg):,.0f}'), base_txt) is not None
        if not used:
            print(f'    · {n}: 叙事未引用其涨跌额，跳过')
            continue
        tot += 1
        ok = want in mut_txt
        hit += ok
        print(f'    {"✓" if ok else "✗"} {n}: 变异后应含 {want}')
    ok1 = (base_txt != mut_txt) and tot >= 2 and hit == tot
    results.append(('数字随事实变化', ok1))

    # ---- [2] 碳酸锂方向写反：校验必须拦住 ----
    f_json = os.path.join(tmp, 'flip.json')
    f_facts_p = os.path.join(tmp, 'flip_facts.json')
    f_narr_p = os.path.join(tmp, 'flip_narr.json')
    mutate_rows(src, f_json, factor=1, flip={'电池级碳酸锂'})
    build_facts(f_json, f_facts_p, db)
    with open(f_narr_p, 'w', encoding='utf-8') as f:
        json.dump(narr, f, ensure_ascii=False)
    stamp(f_facts_p, f_narr_p)          # 绑定指纹后，只剩「方向与事实不符」这一类错误
    r = py('verify_narrative.py', f_facts_p, f_narr_p)
    ok2 = (r.returncode == 1)
    print(f'\n[2] 碳酸锂涨跌反号、叙事不改：verify_narrative 退出码 {r.returncode}'
          f'（期望 1）  {"✓" if ok2 else "✗"}')
    results.append(('方向写反被拦住', ok2))

    # ---- [3] 手写数字：校验必须拦住 ----
    h_narr = copy.deepcopy(narr)
    h_narr['lead'] = h_narr['lead'] + ' 手写测试涨了12345元。'
    h_narr_p = os.path.join(tmp, 'hand_narr.json')
    with open(h_narr_p, 'w', encoding='utf-8') as f:
        json.dump(h_narr, f, ensure_ascii=False)
    stamp(facts_path, h_narr_p)
    r = py('verify_narrative.py', facts_path, h_narr_p)
    ok3 = (r.returncode == 1 and '手写数字' in r.stdout)
    print(f'[3] 叙事塞入手写数字：verify_narrative 退出码 {r.returncode}'
          f'（期望 1 且报「手写数字」）  {"✓" if ok3 else "✗"}')
    results.append(('手写数字被拦住', ok3))

    # ---- [4] 事实变了、叙事未重新绑定：必须判过期 ----
    r = py('verify_narrative.py', m_facts_p, narr_path)
    ok4 = (r.returncode == 3)
    print(f'[4] 事实包变化后沿用旧叙事：verify_narrative 退出码 {r.returncode}'
          f'（期望 3）  {"✓" if ok4 else "✗"}')
    results.append(('旧叙事被判过期', ok4))

    print()
    all_ok = all(ok for _, ok in results)
    print('★ 变异测试通过：数字取自事实包，方向写反、手写数字、沿用旧叙事都会被拦住'
          if all_ok else
          '✗ 变异测试未通过：' + '、'.join(n for n, ok in results if not ok))
    return 0 if all_ok else 1


if __name__ == '__main__':
    sys.exit(main())
