# -*- coding: utf-8 -*-
"""
从完整历史库裁剪出「近 N 天」的精简库，用于随包分发。

为什么要裁剪
------------
完整历史库 10MB、137 个日期。给新用户分发有两个问题：
  1. 体积大，且大部分数据对方用不上
  2. 历史越久，旧数据越可能与对方自己的数据库口径不一致

裁剪后只保留最近 N 个日期（默认 30），体积降到几百 KB，
新用户首次运行就能画出完整的 5 日走势图。

用法：
    python scripts/make_seed_db.py                      # 从默认路径裁剪
    python scripts/make_seed_db.py --src X --dst Y --days 30
"""
import argparse
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding='utf-8')


def make_seed_db(src, dst, days=30, until=None):
    """
    裁剪历史库：只保留最近 days 天的记录。

    种子库只保留**走势图真正用到的列**（日期、品种、规格、均价等），
    去掉 crawl_time / source / id 等无用字段与索引 —— 体积能降到 1/3 以下。
    """
    if not os.path.exists(src):
        print(f'[ERROR] 源库不存在：{src}')
        return 1

    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)

    src_conn = sqlite3.connect(src)
    try:
        dates = [r[0] for r in src_conn.execute(
            'select distinct price_date from newenergy_prices '
            'where price_date <= ? order by price_date desc',
            (until or '9999-12-31',)).fetchall()]
    except sqlite3.Error as e:
        print(f'[ERROR] 读取日期失败：{e}')
        src_conn.close()
        return 1

    if not dates:
        print('[WARN] 源库无数据，生成空种子库')
        src_conn.close()
        return 0

    keep = dates[:days]
    cutoff = keep[-1]

    # 新建精简库：只留走势图需要的列
    conn = sqlite3.connect(dst)
    conn.executescript('''
        CREATE TABLE newenergy_prices (
            id INTEGER PRIMARY KEY,
            crawl_time TEXT DEFAULT '',
            price_date TEXT, category TEXT, product_id TEXT,
            product_name TEXT, spec TEXT, price TEXT,
            low_price TEXT, high_price TEXT, change TEXT,
            change_rate TEXT, unit TEXT,
            source TEXT DEFAULT ''
        );
        CREATE TABLE metal_prices (
            id INTEGER PRIMARY KEY,
            crawl_time TEXT DEFAULT '',
            price_date TEXT, metal_name TEXT, price TEXT,
            price_range TEXT, change TEXT, unit TEXT,
            source TEXT DEFAULT ''
        );
    ''')

    n1 = 0
    try:
        rows1 = src_conn.execute('''
            select price_date, category, product_id, product_name, spec,
                   price, low_price, high_price, change, change_rate, unit
            from newenergy_prices where price_date >= ? and price_date <= ?
        ''', (cutoff, until or '9999-12-31')).fetchall()
        conn.executemany('''
            insert into newenergy_prices
              (price_date, category, product_id, product_name, spec,
               price, low_price, high_price, change, change_rate, unit)
            values (?,?,?,?,?,?,?,?,?,?,?)
        ''', rows1)
        n1 = len(rows1)
    except sqlite3.Error as e:
        print(f'[WARN] 锂电材料历史裁剪失败：{e}')

    n2 = 0
    try:
        rows2 = src_conn.execute('''
            select price_date, metal_name, price, price_range, change, unit
            from metal_prices where price_date >= ? and price_date <= ?
        ''', (cutoff, until or '9999-12-31')).fetchall()
        conn.executemany('''
            insert into metal_prices
              (price_date, metal_name, price, price_range, change, unit)
            values (?,?,?,?,?,?)
        ''', rows2)
        n2 = len(rows2)
    except sqlite3.Error as e:
        print(f'[WARN] 基础金属历史裁剪失败：{e}')

    src_conn.close()
    conn.commit()
    conn.execute('vacuum')
    conn.close()

    size = os.path.getsize(dst)
    print(f'[OK] 种子库已生成：{dst}')
    print(f'     日期范围：{keep[0]} ~ {keep[-1]}（{len(keep)} 个交易日）')
    print(f'     newenergy_prices：{n1} 行')
    print(f'     metal_prices：{n2} 行')
    print(f'     体积：{size / 1024:.0f} KB')
    return 0


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(os.path.join(here, '..'))
    ap = argparse.ArgumentParser(description='裁剪历史库作为分发用种子库')
    ap.add_argument('--src', default=os.path.join(root, 'data', 'metal_prices.db'),
                    help='源数据库路径')
    ap.add_argument('--dst', default=os.path.join(root, 'seed', 'metal_prices.db'),
                    help='输出的种子库路径')
    ap.add_argument('--days', type=int, default=30, help='保留最近多少个交易日')
    ap.add_argument('--until', default=None,
                    help='截止日期 YYYY-MM-DD（含）；用于排除尚未更新完整的当天数据')
    args = ap.parse_args()
    return make_seed_db(args.src, args.dst, args.days, args.until)


if __name__ == '__main__':
    sys.exit(main())
