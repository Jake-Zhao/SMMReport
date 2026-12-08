"""Persistent, dated spot observations and complete snapshots for the short brief."""
import argparse
import csv
import json
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from math import isfinite
from pathlib import Path

from brief_core import LITHIUM, QUOTES, WEEKLY, beijing_today, positive, quote_coverage, report_date
from work.scripts.product_catalog import GROUPS

SPECS = {name: spec or "" for _, products in GROUPS for name, _, spec in products}
UNITS = {"元/吨", "美元/吨", "元/Wh", "元/平米"}
# An authorized export can repair an archive point; re-runs do not silently replace
# a same-rank published observation. Use source receipts to investigate conflicts.
PRIORITY = {"legacy": 10, "report": 20, "collection": 30, "smm-export": 40}


def iso(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("日期须为 YYYY-MM-DD")
    return parsed


def number(value):
    try:
        n = float(str(value).replace(",", ""))
        return n if isfinite(n) else None
    except (ValueError, TypeError):
        return None


def complete(f):
    day = report_date(f)
    problems = coverage_problems(f, day)
    if problems:
        raise ValueError(f"{day} 报价未齐：{len(problems)} 项无效或未更新")
    return day


def coverage_problems(f, day):
    _, problems = quote_coverage(f["items"], day, require_id=True)
    problems.extend(x.get("品种") for x in f["items"] if x.get("单位") not in UNITS)
    return set(problems)


class Archive:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self.connect()) as c, c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS observation(
                    name TEXT, unit TEXT, quote_day TEXT, price REAL NOT NULL,
                    pct REAL, source TEXT NOT NULL, rank INTEGER NOT NULL, receipt TEXT NOT NULL,
                    PRIMARY KEY(name,unit,quote_day));
                CREATE TABLE IF NOT EXISTS snapshot(
                    day TEXT PRIMARY KEY, facts TEXT NOT NULL, rank INTEGER NOT NULL);
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=20)

    def _write(self, c, row, source, receipt, ceiling):
        name = row.get("品种")
        day = row.get("报价日")
        unit = row.get("单位")
        px = row.get("均价")
        if (name not in QUOTES or (row.get("板块"), row.get("品种ID") or None) != QUOTES[name]
                or unit not in UNITS or not positive(px) or not receipt):
            return 0
        try:
            if iso(day) > ceiling:
                return 0
        except (ValueError, TypeError):
            return 0
        cur = c.execute("""INSERT INTO observation VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(name,unit,quote_day) DO UPDATE SET price=excluded.price,
              pct=excluded.pct,source=excluded.source,rank=excluded.rank,receipt=excluded.receipt
            WHERE excluded.rank>observation.rank
            """, (name, unit, day, px, number(row.get("涨跌幅_pct")), source, PRIORITY[source], receipt))
        return cur.rowcount

    def add_facts(self, f, *, source, receipt, ceiling):
        day = report_date(f)
        if iso(day) > ceiling:
            raise ValueError("拒绝保存未来事实包")
        problems = coverage_problems(f, day)
        with closing(self.connect()) as c, c:
            rows = [x for x in f["items"] if x.get("品种") not in problems]
            for row in rows:
                self._write(c, row, source, receipt, iso(day))
            # Commit a fallback snapshot only if every configured quote is valid.
            if not problems:
                c.execute("""INSERT INTO snapshot VALUES(?,?,?)
                    ON CONFLICT(day) DO UPDATE SET facts=excluded.facts,rank=excluded.rank
                    WHERE excluded.rank>snapshot.rank""",
                    (day, json.dumps(f, ensure_ascii=False, allow_nan=False), PRIORITY[source]))
        return not problems

    def snapshot(self, day):
        with closing(self.connect()) as c:
            row = c.execute("SELECT facts FROM snapshot WHERE day=?", (day.isoformat(),)).fetchone()
        if row is None:
            return self.from_observations(day)
        f = json.loads(row[0])
        if complete(f) != day.isoformat():
            raise ValueError("历史快照日期与索引不符")
        return f

    def from_observations(self, day):
        from work.scripts.product_catalog import WEEKLY_MAX_AGE_DAYS
        start = (day - timedelta(days=WEEKLY_MAX_AGE_DAYS)).isoformat()
        end = day.isoformat()
        with closing(self.connect()) as c:
            rows = c.execute("""SELECT name,unit,quote_day,price,pct FROM observation
                WHERE quote_day BETWEEN ? AND ? AND rank>=? ORDER BY quote_day DESC""",
                (start, end, PRIORITY["report"])).fetchall()
        items = []
        for name, (group, code) in QUOTES.items():
            candidates = [r for r in rows if r[0] == name and (r[2] == end or name in WEEKLY)]
            if not candidates:
                continue
            latest = [r for r in candidates if r[2] == candidates[0][2]]
            if len(latest) != 1:
                continue
            _, unit, stamp, px, pct = latest[0]
            items.append({"品种": name, "板块": group, "品种ID": code, "报价日": stamp,
                          "均价": px, "单位": unit, "涨跌幅_pct": pct})
        f = {"meta": {"report_date": end, "source_note": "按已归档现货重建；未补造期货或涨跌"}, "items": items}
        try:
            complete(f)
        except ValueError as exc:
            raise ValueError(f"没有完整的 {day} 报价快照，不用更早数据冒充") from exc
        return f

    def previous(self, run_day, explicit=None):
        if explicit:
            day = iso(explicit)
        else:
            if run_day.weekday() > 4:
                raise ValueError("周末不自动出早报；请明确报价日")
            day = run_day - timedelta(days=3 if run_day.weekday() == 0 else 1)
        if not 1 <= (run_day-day).days <= 10:
            raise ValueError("上一交易日无效或超出回退范围")
        return self.snapshot(day)

    def window(self, day):
        end = iso(day)
        start = end - timedelta(days=29)
        with closing(self.connect()) as c:
            rows = c.execute("""SELECT name,unit,quote_day,price FROM observation
                WHERE quote_day BETWEEN ? AND ? ORDER BY quote_day""",
                (start.isoformat(), day)).fetchall()
        obs = {}
        sessions = set()
        for name, unit, quoted, price in rows:
            obs.setdefault((name, unit), {})[quoted] = price
            if name not in WEEKLY:
                sessions.add(quoted)
        return start, end, obs, sorted(sessions)

    def weekly_quotes(self, items, day):
        """Use publication-grade points only; legacy records are trend reference."""
        ceiling = iso(day)
        updated, bases = [], {}
        with closing(self.connect()) as c:
            for original in items:
                name = original.get("品种")
                if name not in WEEKLY:
                    updated.append(original)
                    continue
                row = original.copy()
                rows = c.execute("""SELECT quote_day,price,rank FROM observation
                    WHERE name=? AND unit=? AND quote_day<=? AND rank>=?
                    ORDER BY quote_day DESC LIMIT 2""",
                    (name, row.get("单位"), day, PRIORITY["report"])).fetchall()
                stamp = row.get("报价日") or ""
                if rows and (rows[0][0] > stamp or
                             (rows[0][0] == stamp and rows[0][2] == PRIORITY["smm-export"])):
                    stamp, px, _ = rows[0]
                    row.update({"报价日": stamp, "均价": px})
                prior = next(((d, p) for d, p, _ in rows if d < stamp), None)
                if prior and stamp and (ceiling-iso(stamp)).days <= 7:
                    bases[name] = prior
                updated.append(row)
        return updated, bases

    def import_csv(self, path):
        """Import one authorized export, normalized by the operator, all or nothing."""
        count = 0
        with Path(path).open(encoding="utf-8-sig", newline="") as stream, closing(self.connect()) as c, c:
            reader = csv.DictReader(stream)
            required = {"name", "product_id", "spec", "date", "unit", "price", "receipt"}
            if not required.issubset(reader.fieldnames or []):
                raise ValueError("历史 CSV 缺少列：" + ", ".join(sorted(required)))
            seen = set()
            for line, r in enumerate(reader, 2):
                name = r["name"]
                group, code = QUOTES.get(name, (None, None))
                key = (name, r["unit"], r["date"])
                if (not group or r["product_id"] != (code or "") or r["spec"] != SPECS[name]
                        or key in seen or not r["receipt"].strip() or r["unit"] not in UNITS
                        or not positive(number(r["price"])) or iso(r["date"]) > beijing_today()):
                    raise ValueError(f"历史 CSV 第 {line} 行品种、规格、日期、价格或凭证无效")
                seen.add(key)
                row = {"品种": name, "品种ID": code, "板块": group, "单位": r["unit"],
                       "报价日": r["date"], "均价": number(r["price"])}
                count += self._write(c, row, "smm-export", r["receipt"].strip(), beijing_today())
        return count

    def import_legacy(self, path, receipt):
        """Migrate an operator-reviewed historical DB, never a current staging DB."""
        if not receipt or not receipt.strip():
            raise ValueError("旧库迁移需要核实记录来源的凭证")
        if not Path(path).exists():
            return 0
        lookup = {(QUOTES[n][1], SPECS[n]): n for n in QUOTES if QUOTES[n][1]}
        candidates = {}
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro", uri=True)) as old:
            for group, sql in (
                ("新能源", "SELECT product_id,spec,price_date,unit,price,product_name,low_price,high_price FROM newenergy_prices WHERE source='SMM-NE'"),
                ("基础金属", "SELECT NULL,'',price_date,unit,price,metal_name,NULL,NULL FROM metal_prices WHERE source='SMM-LD'"),
            ):
                try:
                    records = old.execute(sql).fetchall()
                except sqlite3.OperationalError as error:
                    if "no such table" not in str(error):
                        raise
                    records = []
                for code, spec, day, unit, px, raw_name, lo, hi in records:
                    name = raw_name if not code else lookup.get((code, spec))
                    if name not in QUOTES or (group == "基础金属" and QUOTES[name][0] != group):
                        continue
                    value = number(px)
                    if not positive(value) or (code and not (positive(number(lo)) and positive(number(hi)))):
                        continue
                    candidates.setdefault((name, day, unit), set()).add(value)
        count = 0
        with closing(self.connect()) as c, c:
            for (name, day, unit), vals in candidates.items():
                if len(vals) == 1:
                    group, code = QUOTES[name]
                    row = {"品种": name, "品种ID": code, "板块": group, "单位": unit,
                           "报价日": day, "均价": next(iter(vals))}
                    count += self._write(c, row, "legacy", receipt.strip(), beijing_today())
        return count


def main():
    p = argparse.ArgumentParser(description="迁移现有价格档案，或导入授权 SMM 历史 CSV")
    p.add_argument("--archive", type=Path, required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--legacy-db", type=Path)
    g.add_argument("--authorized-csv", type=Path)
    g.add_argument("--verified-facts", type=Path, help="可追溯的历史事实包，不自动信任样例")
    p.add_argument("--receipt", help="已核实事实包或旧库的来源凭证")
    args = p.parse_args()
    a = Archive(args.archive)
    if args.verified_facts:
        if not args.receipt:
            p.error("--verified-facts 要求 --receipt")
        f = json.loads(args.verified_facts.read_text(encoding="utf-8"))
        complete(f)
        a.add_facts(f, source="report", receipt=args.receipt, ceiling=beijing_today())
        print(f"已归档 {report_date(f)} 完整日报（{len(f['items'])} 项）")
    elif args.legacy_db:
        if not args.receipt:
            p.error("--legacy-db 要求 --receipt")
        print(a.import_legacy(args.legacy_db, args.receipt))
    else:
        print(a.import_csv(args.authorized_csv))


if __name__ == "__main__":
    main()
