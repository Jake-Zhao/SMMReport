# -*- coding: utf-8 -*-
"""
版式自检：验证日报 HTML 的版面结构符合规范。

为什么需要它
------------
版面规范写在 SKILL.md 里，但文档不会阻止任何人改错。
这个脚本把「必须有的区块」「必须按这个顺序」「明确不许有的东西」
变成可机器检查的规则——改坏了就退出码非 0。

用法
----
    python verify_layout.py data/lithium_daily_report.html

退出码：0 = 版式合规；1 = 有违规
"""
import sys
import re
import os

sys.stdout.reconfigure(encoding='utf-8')

# ---------------------------------------------------------------------------
# 版式规范（与 SKILL.md 的「日报版面规范」一节一一对应）
# ---------------------------------------------------------------------------

# 区块顺序：<section> 出现时按 .sec-h 里的 no 标记识别
REQUIRED_ORDER = ['明细', '基线', '论点一', '论点二', '论点三', '期现操作']

# 禁止出现的东西（每个是 (说明, 正则)）
FORBIDDEN = [
    ('板块「几涨几跌几平」汇总表',
     r'<th[^>]*>\s*涨\s*</th>\s*<th[^>]*>\s*跌\s*</th>\s*<th[^>]*>\s*平\s*</th>'),
    ('长篇「口径与边界」附录章节',
     r'口径与边界'),
    ('无单位后缀的当前价列（会混量纲）',
     r'class="val price">[\d,\.]+</text>'),
]

# 必备元素：(说明, 正则)
REQUIRED_ELEMENTS = [
    ('报头标识（COE情报日报）', r'COE情报日报'),
    ('价格明细分组折叠（details.grp）', r'<details class="grp"'),
    ('明细表报价日列', r'<th class="r">报价日</th>'),
    ('链条图当前价列', r'class="val price"'),
    ('采购建议区块', r'class="advice-h">采购部操作建议'),
    ('期现操作基差表', r'基差（现-期）'),
    ('页脚口径声明', r'口径说明'),
    ('页脚校验结果', r'校验'),
]


def main():
    path = (sys.argv[1] if len(sys.argv) > 1
            else 'data/lithium_daily_report.html')
    if not os.path.exists(path):
        print(f'[ERROR] 文件不存在：{path}')
        return 1
    with open(path, encoding='utf-8') as f:
        html = f.read()

    # 只在 body 部分做检查（避免 CSS 里的内容误报）
    body = html.split('<body>', 1)[-1]
    body = re.sub(r'<script.*?</script>', ' ', body, flags=re.S)

    print('=' * 74)
    print(f'版式自检：{path}')
    print('=' * 74)

    errors = []

    # --- 1. 区块顺序 ---
    print('\n[1] 区块顺序：')
    found = re.findall(
        r'<div class="sec-h"><span class="no">([^<]+)</span>', body)
    print(f'    实际顺序：{" → ".join(found)}')
    idx = []
    ok_order = True
    for name in REQUIRED_ORDER:
        if name in found:
            idx.append((name, found.index(name)))
        else:
            print(f'    ✗ 缺少区块「{name}」')
            errors.append(f'缺少区块「{name}」')
            ok_order = False
    if ok_order:
        positions = [i for _, i in idx]
        if positions == sorted(positions):
            print('    ✓ 顺序符合规范')
        else:
            print('    ✗ 顺序与规范不符')
            print(f'      规范：{" → ".join(REQUIRED_ORDER)}')
            errors.append('区块顺序与规范不符')

    # --- 2. 必备元素 ---
    print('\n[2] 必备元素：')
    for label, pattern in REQUIRED_ELEMENTS:
        if re.search(pattern, body):
            print(f'    ✓ {label}')
        else:
            print(f'    ✗ {label}')
            errors.append(f'缺少必备元素：{label}')

    # --- 3. 禁止出现 ---
    print('\n[3] 禁止项：')
    for label, pattern in FORBIDDEN:
        hit = re.search(pattern, body)
        if hit:
            print(f'    ✗ {label}')
            print(f'      命中：{hit.group(0)[:70]}')
            errors.append(f'出现禁止内容：{label}')
        else:
            print(f'    ✓ 未出现「{label}」')

    # --- 4. 建议块是否覆盖所有论点 ---
    print('\n[4] 建议覆盖：')
    advice_count = len(re.findall(r'class="advice-h">', body))
    advice_labels = re.findall(r'class="advice-h">([^<]+)<', body)
    print(f'    建议块 {advice_count} 个：{advice_labels}')
    if advice_count < 2:
        print('    ✗ 建议块少于 2 个（论点与期现操作都应给出建议）')
        errors.append('建议块少于 2 个')
    else:
        print('    ✓ 建议块数量充足')

    # --- 5. 折叠分组数 ---
    grp = len(re.findall(r'<details class="grp"', body))
    print(f'\n[5] 明细分组：{grp} 个')
    if grp < 4:
        print('    ✗ 分组数过少，明细应按板块分组折叠')
        errors.append('明细分组数过少')
    else:
        print('    ✓ 分组数量正常')

    print('\n' + '=' * 74)
    if errors:
        print(f'✗ 版式不合规，共 {len(errors)} 项：')
        for e in errors:
            print(f'  - {e}')
        return 1
    print('★ 版式合规：区块顺序、必备元素、禁止项全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
