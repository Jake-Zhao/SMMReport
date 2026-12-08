"""Build a real two-page PDF with deliberately synthetic quotes in an isolated directory."""
import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
from brief_core import QUOTES, WEEKLY
from brief_history import Archive
from brief_pdf import main

def demo_prices(d, i):
    group, code = QUOTES[i]
    idx = list(QUOTES).index(i)
    unit = "元/Wh" if group == "电芯成品" else "元/吨"
    base = 0.32 + idx * 0.001 if unit == "元/Wh" else 12000 + idx * 550
    return {"品种": i, "品种ID": code, "板块": group, "单位": unit,
            "报价日": d.isoformat(), "均价": round(base * (1 + (d.day - 15) * .003), 4),
            "涨跌幅_pct": 0.3}

def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--stress-movers", action="store_true", help="模拟全部日频品类异动")
    args = parser.parse_args()
    out = args.output_dir.resolve()
    out.mkdir(parents=True, exist_ok=True)
    data = out / "synthetic-data"
    if data.exists():
        parser.error("使用一个新的输出目录，避免覆盖文件")
    archive = Archive(data / "brief_archive.sqlite3")
    end = date(2026, 12, 7)
    for n in range(29, -1, -1):
        day = end - timedelta(days=n)
        if day.weekday() >= 5:
            continue
        fri = day - timedelta(days=(day.weekday() - 4) % 7)
        facts = {"meta": {"report_date": day.isoformat(), "source_note": "合成数据，不代表市场行情"},
                 "items": [demo_prices(fri if name in WEEKLY else day, name) for name in QUOTES]}
        if args.stress_movers:
            for item in facts["items"]:
                item["涨跌幅_pct"] = 4.0
        archive.add_facts(facts, source="report", receipt="synthetic smoke fixture", ceiling=end)
    (data / "facts.json").write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
    sys.argv = ["brief_pdf.py", "--no-collect", "--data-dir", str(data), "--output-dir", str(out)]
    return main()

if __name__ == "__main__":
    sys.exit(run())
