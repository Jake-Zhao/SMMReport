# -*- coding: utf-8 -*-
"""
叙事渲染库：narrative.json（带占位符的文字）+ facts.json  ->  可直接放进 HTML 的文字

设计原则
--------
叙事里**不允许手写数据数字**。所有数字写成占位符 {{...}}，由本库从 facts.json 取值渲染。
agent 写错的只可能是"措辞与方向"，不可能是"数字"；方向再由 verify_narrative.py 用 claims 检查。

占位符语法  {{目标|格式}}
------------------------
  目标
    cost.lfp_cost_delta_per_t           事实包根下的点路径
    li@涨跌                              品种（li 为 narrative.refs 里的别名，也可直接写品种全名）
    li@trend.percentile                  品种下的子路径
    basis:li@基差率_pct                  期现基差表中该品种的字段
  格式（缺省 n）
    [a|s]?(n | dN | pN)
      a=取绝对值  s=带正负号   n=千分位整数  dN=N 位小数  pN=N 位小数+百分号（p 缺省 2 位）
    raw  原样输出字符串（日期、方向词、单位等）
  注意：事实包里的 *_pct 字段本身已是百分数（1.07 即 1.07%），p 格式只追加 % 号，不乘 100。

claims（校验用，不渲染）
-----------------------
  {"path": "li@方向", "eq": "涨"}            等于
  {"path": "...", "ne"/"gt"/"ge"/"lt"/"le": 数值}
  {"path": "...", "eq_path": "另一路径"}      与另一个事实相等（gt_path/lt_path 同理）
"""
import html as _html
import json
import re

PH = re.compile(r'\{\{(.+?)\}\}')
FMT = re.compile(r'^(a|s)?(n|d(\d)|p(\d)?)?$')

# 叙事里允许出现的 HTML 标签
ALLOWED_TAGS = ('b', 'strong', 'br')

# 不参与渲染/数字检查的顶层键
META_KEYS = ('meta', 'refs', 'claims')


def load_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _get(obj, path):
    for k in path.split('.'):
        if isinstance(obj, dict):
            obj = obj.get(k)
        else:
            return None
        if obj is None:
            return None
    return obj


def get_value(target, facts, refs):
    """按占位符/claim 的目标语法取原始值（不格式化）。"""
    target = target.strip()
    if '@' in target:
        left, path = target.split('@', 1)
        kind = 'item'
        if left.startswith('basis:'):
            kind, left = 'basis', left[6:]
        name = refs.get(left, left)
        pool = facts['basis'] if kind == 'basis' else facts['items']
        src = next((x for x in pool if x.get('品种') == name), None)
        if src is None:
            raise ValueError(f'事实包里没有品种「{name}」（{kind}）：{target}')
        return _get(src, path)
    return _get(facts, target)


def _fmt(val, fmt, expr):
    if val is None:
        raise ValueError(f'事实缺失：{{{{{expr}}}}} 取不到值')
    if fmt == 'raw':
        return str(val)
    m = FMT.match(fmt)
    if not m:
        raise ValueError(f'未知格式：{{{{{expr}}}}}')
    mod, kind = m.group(1), (m.group(2) or 'n')
    try:
        v = float(val)
    except (TypeError, ValueError):
        raise ValueError(f'非数值字段不能用数值格式：{{{{{expr}}}}}')
    if mod == 'a':
        v = abs(v)
    sign = '+' if mod == 's' else ''
    if kind == 'n':
        return f'{v:{sign},.0f}'
    if kind.startswith('d'):
        return f'{v:{sign},.{int(m.group(3))}f}'
    dec = int(m.group(4)) if m.group(4) else 2
    return f'{v:{sign}.{dec}f}%'


def resolve(expr, facts, refs):
    target, _, fmt = expr.partition('|')
    fmt = fmt.strip() or 'n'
    return _fmt(get_value(target, facts, refs), fmt, expr)


def render_text(text, facts, refs):
    return PH.sub(lambda m: resolve(m.group(1), facts, refs), text)


def render_obj(obj, facts, refs):
    if isinstance(obj, str):
        return render_text(obj, facts, refs)
    if isinstance(obj, list):
        return [render_obj(x, facts, refs) for x in obj]
    if isinstance(obj, dict):
        return {k: render_obj(v, facts, refs) for k, v in obj.items()}
    return obj


def render_narrative(narr, facts):
    refs = narr.get('refs', {})
    return {k: render_obj(v, facts, refs)
            for k, v in narr.items() if k not in META_KEYS}


def iter_strings(obj, path=''):
    """遍历叙事中所有 (路径, 文本)，跳过元信息键。"""
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, list):
        for i, x in enumerate(obj):
            yield from iter_strings(x, f'{path}[{i}]')
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if not path and k in META_KEYS:
                continue
            yield from iter_strings(v, f'{path}.{k}' if path else k)


def safe_html(text):
    """转义全部 HTML，仅放行 ALLOWED_TAGS。"""
    s = _html.escape(text, quote=False)
    for t in ALLOWED_TAGS:
        s = s.replace(f'&lt;{t}&gt;', f'<{t}>').replace(f'&lt;/{t}&gt;', f'</{t}>')
    return s


def to_html(obj):
    """把渲染后的叙事整体转成安全 HTML（仅放行 ALLOWED_TAGS）。"""
    if isinstance(obj, str):
        return safe_html(obj)
    if isinstance(obj, list):
        return [to_html(x) for x in obj]
    if isinstance(obj, dict):
        return {k: to_html(v) for k, v in obj.items()}
    return obj


def strip_tags(text):
    return re.sub(r'<[^>]+>', '', text)


def kpi_cls(facts):
    """KPI 卡片的利弊颜色由数据决定（买方：涨=不利，跌=有利）。叙事文字不能决定颜色。"""
    items = {i['品种']: i for i in facts['items']}

    def by_chg(name):
        v = (items.get(name) or {}).get('涨跌')
        return '' if not v else ('bad' if v > 0 else 'good')

    thr = facts['assumptions']['BASIS_THRESHOLD_PCT']
    b = next((x for x in facts['basis'] if x['品种'] == '电池级碳酸锂'), None)
    if b is None:
        basis_cls = ''
    else:
        # 有期限结构拆解时，以「近月基差率」判断利弊（月差不是套保机会）；没有拆解就不亮灯
        near = b.get('近月基差率_pct')
        if near is None:
            basis_cls = ''
        elif near >= thr:
            basis_cls = 'good'
        elif near <= -thr:
            basis_cls = 'bad'
        else:
            basis_cls = ''
    return {
        'li': by_chg('电池级碳酸锂'),
        'lfp': by_chg('磷酸铁锂 2.50g/cm³'),
        'tern': by_chg('6系三元材料（单晶/动力型）'),
        'basis': basis_cls,
    }


def stamp(facts_path, narr_path):
    """agent 写完叙事后调用：把叙事绑定到当前事实包（指纹 + 基准日）。"""
    facts, narr = load_json(facts_path), load_json(narr_path)
    narr.setdefault('meta', {})
    narr['meta']['facts_fingerprint'] = facts['meta']['fingerprint']
    narr['meta']['report_date'] = facts['meta']['report_date']
    with open(narr_path, 'w', encoding='utf-8') as f:
        json.dump(narr, f, ensure_ascii=False, indent=1)
    print(f"[INFO] 叙事已绑定事实包 {facts['meta']['fingerprint']}"
          f"（基准日 {facts['meta']['report_date']}）")


if __name__ == '__main__':
    import sys
    sys.stdout.reconfigure(encoding='utf-8')
    if len(sys.argv) == 4 and sys.argv[1] == '--stamp':
        stamp(sys.argv[2], sys.argv[3])
    else:
        print('用法：python narrative_lib.py --stamp facts.json narrative.json')
