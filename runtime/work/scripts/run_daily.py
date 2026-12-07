# -*- coding: utf-8 -*-
"""
锂电行业价格日报 —— 一键流水线

依次执行：
  1. 采集价格（collect_lithium_daily.py）→ CSV / XLSX / JSON（含期货与基差）
  2. 外部基准交叉校验（verify_external_benchmark.py）
  3. 事实包（build_facts.py）→ facts.json，只做确定性计算
  4. 叙事校验（verify_narrative.py）—— narrative.json 由 agent 读 facts.json 撰写；
     缺失/过期则退出码 3 停下
  5. 生成日报（generate_lithium_daily_report.py）→ lithium_daily_report_YYYY-MM-DD.html
  6. 变异测试（mutation_test.py）—— 数字取自事实包、方向写反/手写数字/旧叙事会被拦
  7. 版式自检（verify_layout.py）—— 验证区块顺序与必备元素
  8. 视觉自检（verify_visual.py）—— 验证图表无越界/重叠
  9. 归档：当天全部产物复制到 data/archive/YYYY-MM-DD/

日期取数据的最新报价日（不是运行日），日报文件名形如 lithium_daily_report_2026-10-28.html，
每天一份，不会互相覆盖。

叙事写完后用 --skip-collect 重跑，避免重新采集使事实包指纹变化、叙事作废。

用法：
    python run_daily.py                 # 完整流程
    python run_daily.py --skip-collect  # 沿用已采集数据（写完叙事后重跑用）
    python run_daily.py --no-visual     # 跳过视觉自检（无 playwright 时用）
    python run_daily.py --out-dir D:/reports/lithium   # 指定输出目录
    python run_daily.py --demo          # 离线冒烟测试：用随包样例数据跑完整条链路，不联网

跨机器使用说明
--------------
本脚本不依赖任何固定路径，输出目录默认当前目录下的 data/（--demo 默认 demo_out/）。
视觉自检脚本使用本包内的 vendor/verify_visual.py（需要 playwright + chromium，
缺失时跳过，不视为失败，但仍建议人工看图）。
所有子进程强制 UTF-8 输出，避免中文 Windows（GBK 控制台）下的编码报错。
"""
import os
import sys
import shutil
import subprocess

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except AttributeError:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 视觉自检脚本的候选位置（相对本包，随包分发时用第一个）
VENDOR_DIR = os.path.abspath(os.path.join(HERE, '..', 'vendor'))


def _run(script, args, cwd, env_extra=None):
    """执行一个子脚本，返回退出码（继承 stdout/stderr，不缓冲）"""
    path = os.path.join(HERE, script)
    cmd = [sys.executable, '-u', path] + args
    print(f'\n{"=" * 70}\n▶ {script} {" ".join(args)}\n{"=" * 70}', flush=True)
    env = _child_env(env_extra)
    result = subprocess.run(cmd, cwd=cwd, env=env)
    return result.returncode


def _child_env(env_extra=None):
    """子进程环境：强制 UTF-8，避免 GBK 控制台下打印 ✓ ▶ 等符号时报 UnicodeEncodeError"""
    env = dict(os.environ)
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    if env_extra:
        env.update(env_extra)
    return env


def _find_visual_script():
    """视觉自检脚本：只用随包分发的 vendor/verify_visual.py（自包含）"""
    p = os.path.join(VENDOR_DIR, 'verify_visual.py')
    return p if os.path.exists(p) else None


def _run_visual(html_path, cwd):
    """调用 verify_visual.py（若已安装且 playwright 可用）"""
    script = _find_visual_script()
    if not script:
        print('[SKIP] 未找到 vendor/verify_visual.py，跳过视觉自检（包不完整，请重新解压）')
        return 0
    cmd = [sys.executable, script, html_path, '--shots', 'selfcheck']
    print(f'\n{"=" * 70}\n▶ verify_visual.py（渲染自检）\n{"=" * 70}')
    result = subprocess.run(cmd, cwd=cwd, env=_child_env())
    return result.returncode


def _report_date(json_path):
    """日报日期 = 数据的最新报价日（YYYY-MM-DD），取不到时退回运行日"""
    import json
    import datetime
    try:
        with open(json_path, encoding='utf-8') as f:
            d = json.load(f)
        latest = (d.get('date_consistency') or {}).get('latest')
        if not latest:
            dates = d.get('price_dates') or []
            latest = max(dates) if dates else None
        if latest:
            return str(latest)[:10]
    except (OSError, ValueError):
        pass
    return datetime.date.today().isoformat()


def _archive(out_dir, date_str, names):
    """把当天产物复制到 archive/<日期>/，同日重跑会覆盖该目录内同名文件"""
    dst = os.path.join(out_dir, 'archive', date_str)
    os.makedirs(dst, exist_ok=True)
    for n in names:
        p = os.path.join(out_dir, n)
        if os.path.exists(p):
            shutil.copy2(p, os.path.join(dst, n))
    return dst


def main():
    import argparse
    parser = argparse.ArgumentParser(description='锂电日报一键流水线')
    parser.add_argument('--out-dir', default=None,
                        help='输出目录（默认 data；--demo 时默认 demo_out）')
    parser.add_argument('--demo', action='store_true',
                        help='离线冒烟测试：用 examples/sample 的样例数据跑完整条链路，不联网')
    parser.add_argument('--days', type=int, default=5,
                        help='走势回溯交易日数')
    parser.add_argument('--no-visual', action='store_true',
                        help='跳过视觉自检')
    parser.add_argument('--no-mutation', action='store_true',
                        help='跳过变异测试')
    parser.add_argument('--skip-collect', action='store_true',
                        help='沿用 out-dir 里已有的采集结果，不重新采集')
    parser.add_argument('--no-exact', action='store_true',
                        help='不做逐品种精确取数（快，但有跨日风险）')
    parser.add_argument('--facts-only', action='store_true',
                        help='生成事实包后退出，供固定版日报使用')
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out_dir or ('demo_out' if args.demo else 'data'))
    os.makedirs(out_dir, exist_ok=True)

    if args.demo:
        sample = os.path.abspath(os.path.join(HERE, '..', 'examples', 'sample'))
        if not os.path.isdir(sample):
            print(f'[ERROR] 缺少样例数据目录 {sample}')
            return 2
        names = os.listdir(sample) + ['metal_prices.db']
        clash = [n for n in names if os.path.exists(os.path.join(out_dir, n))]
        if clash:
            print(f'[ERROR] --demo 需要一个干净目录，{out_dir} 里已有 {clash}，'
                  f'请换 --out-dir 或先清空')
            return 2
        for n in os.listdir(sample):
            shutil.copy2(os.path.join(sample, n), os.path.join(out_dir, n))
        args.skip_collect = True
        print(f'[INFO] 演示模式：样例数据已复制到 {out_dir}，不联网')

    # SQLite 与输出同目录，避免污染 skill 目录
    db_path = os.path.join(out_dir, 'metal_prices.db')
    env_extra = {'SMM_DB_PATH': db_path}

    # 首次运行时用随包分发的种子库初始化，让走势图立刻有历史可画
    seed_db = os.path.abspath(os.path.join(HERE, '..', 'seed', 'metal_prices.db'))
    if (not os.path.exists(db_path) and os.path.exists(seed_db)):
        try:
            shutil.copy2(seed_db, db_path)
            print(f'[INFO] 已用种子历史库初始化：{db_path}')
            print('       （含最近 30 个交易日，走势图首次运行即完整）')
        except OSError as e:
            print(f'[WARN] 种子库复制失败（不影响单日报表）：{e}')

    # 1. 采集
    collect_args = ['--days', str(args.days), '--out-dir', out_dir]
    if args.no_exact:
        collect_args.append('--no-exact')
    if args.skip_collect:
        rc = 0
        if not os.path.exists(os.path.join(out_dir, 'lithium_daily.json')):
            print('[ERROR] --skip-collect 但 lithium_daily.json 不存在')
            return 2
        print('[INFO] 跳过采集，沿用已有数据')
    else:
        rc = _run('collect_lithium_daily.py', collect_args, out_dir, env_extra)
        if rc != 0:
            print('[ERROR] 采集失败，终止')
            return rc

    date_str = _report_date(os.path.join(out_dir, 'lithium_daily.json'))
    report_name = f'lithium_daily_report_{date_str}.html'
    report_path = os.path.join(out_dir, report_name)
    print(f'[INFO] 日报日期 {date_str}，输出 {report_name}')

    # 2. 外部基准校验
    rc_verify = _run('verify_external_benchmark.py',
                     [os.path.join(out_dir, 'lithium_daily.csv')], out_dir)

    if args.facts_only and rc_verify not in (0, 4):
        print(f'[ERROR] 数据一致性校验失败（退出码 {rc_verify}），不产出简报事实包')
        return 2

    # 3. 事实包：只做确定性计算（涨跌、趋势、成本传导、基差），不下结论
    facts_path = os.path.join(out_dir, 'facts.json')
    narr_path = os.path.join(out_dir, 'narrative.json')
    rc_facts = _run('build_facts.py',
                    [os.path.join(out_dir, 'lithium_daily.json'), facts_path],
                    out_dir, env_extra)
    if rc_facts != 0:
        print('[ERROR] 事实包生成失败，终止')
        return rc_facts

    if args.facts_only:
        return 0

    # 4. 叙事校验：narrative.json 由 agent 读取 facts.json 撰写，
    #    此处核对指纹、占位符、手写数字、方向、claims、跨日风险声明。
    #    退出码 3 = 叙事缺失或针对旧事实包，必须由 agent 按当前 facts.json 重写。
    rc_narr = _run('verify_narrative.py', [facts_path, narr_path], out_dir)
    if rc_narr == 3:
        print('\n[NEED_NARRATIVE] 事实包已更新，叙事缺失或已过期。')
        print(f'  1) 读取 {facts_path}')
        print(f'  2) 撰写 {narr_path}（数字只能用 {{{{占位符}}}}，方向断言写入 claims）')
        print(f'  3) python scripts/narrative_lib.py --stamp {facts_path} {narr_path}')
        print('  4) 重新运行 python scripts/run_daily.py')
        return 3
    if rc_narr != 0:
        print('[ERROR] 叙事校验未通过，请按报错修改 narrative.json 后重跑')
        return rc_narr

    # 5. 生成日报：版式、图表、表格由脚本负责，文字全部取自 narrative.json
    rc_gen = _run('generate_lithium_daily_report.py',
                  [os.path.join(out_dir, 'lithium_daily.json'),
                   report_path, facts_path, narr_path],
                  out_dir)

    # 6. 变异测试：验证叙事数字取自事实包，方向写反/手写数字/沿用旧叙事都会被拦住
    rc_mut = 0
    mut_script = os.path.join(HERE, 'mutation_test.py')
    if os.path.exists(mut_script) and not args.no_mutation:
        rc_mut = _run('mutation_test.py',
                      [os.path.join(out_dir, 'lithium_daily.json')], out_dir)

    # 7. 版式自检：区块顺序、必备元素、禁止项
    rc_layout = 0
    layout_script = os.path.join(HERE, 'verify_layout.py')
    if os.path.exists(layout_script):
        rc_layout = _run('verify_layout.py', [report_path], out_dir)

    # 8. 视觉自检
    rc_visual = 0
    if not args.no_visual:
        rc_visual = _run_visual(report_path, out_dir)

    keep = ['lithium_daily.csv', 'lithium_daily.xlsx', 'lithium_daily.json',
            'facts.json', 'narrative.json', report_name]
    arch_dir = _archive(out_dir, date_str, keep)

    print(f'\n{"=" * 70}')
    print('流水线结束')
    print(f'  采集退出码   : {rc}')
    print(f'  基准校验退出码: {rc_verify}' + ('  （4=外部基准日期不对齐，未比对，不算通过）' if rc_verify == 4 else ''))
    print(f'  事实包退出码 : {rc_facts}')
    print(f'  叙事校验退出码: {rc_narr}')
    print(f'  日报生成退出码: {rc_gen}')
    print(f'  变异测试退出码: {rc_mut}')
    print(f'  版式自检退出码: {rc_layout}')
    print(f'  视觉自检退出码: {rc_visual}')
    print(f'  产物目录     : {out_dir}')
    print(f'  归档目录     : {arch_dir}')
    for name in keep:
        p = os.path.join(out_dir, name)
        if not os.path.exists(p) and args.demo and name.endswith('.xlsx'):
            print(f'    - {name:32s} 演示模式不生成（真实采集会生成）')
            continue
        mark = '✓' if os.path.exists(p) else '✗'
        if os.path.exists(p):
            size = f'{os.path.getsize(p):,} B'
        elif args.demo and name.endswith('.xlsx'):
            mark, size = '-', '演示模式不生成（真实采集会生成）'
        else:
            size = '缺失'
        print(f'    {mark} {name:32s} {size}')
    print('=' * 70)

    # 采集失败、生成失败、变异测试失败、版式不合规才算整体失败
    # 基准校验/视觉自检的 WARN 需人工判断
    return (rc if rc != 0 else
            (rc_gen if rc_gen != 0 else
             (rc_mut if rc_mut != 0 else rc_layout)))


if __name__ == '__main__':
    sys.exit(main())
