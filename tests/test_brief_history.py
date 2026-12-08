import copy
import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from test_daily_brief import fixture, configured_quotes, SPOT
import brief_history as history
import brief_pdf
import smm_newenergy
from brief_trend import chart


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.a = history.Archive(self.work / "brief_archive.sqlite3")
        self.run_day = date(2026, 12, 8)
        self.day = "2026-12-07"
        self.f = fixture(self.day, 86500, 85720, 83700, "LC2705")
        self.f["items"] = configured_quotes(self.day)

    def put(self, facts=None, source="report"):
        return self.a.add_facts(facts or self.f, source=source, receipt="fixture", ceiling=self.run_day)

    def test_complete_idempotent_and_no_low_priority_overwrite(self):
        self.assertTrue(self.put())
        modified = copy.deepcopy(self.f)
        modified["items"][0]["均价"] = 1
        self.assertTrue(self.put(modified))
        got = self.a.previous(self.run_day)
        self.assertEqual(got, self.f)
        self.assertNotIn(1, self.a.window(self.day)[2][(self.f["items"][0]["品种"], "元/吨")].values())

    def test_quoteless_or_mixed_day_not_archived_as_complete(self):
        self.f["items"][0]["报价日"] = "2026-12-04"
        self.assertFalse(self.put())
        with self.assertRaisesRegex(ValueError, "没有完整"):
            self.a.previous(self.run_day)
        self.assertFalse(self.a.window(self.day)[2].get((self.f["items"][0]["品种"], "元/吨")))

    def test_previous_weekend_and_explicit_calendar(self):
        self.put()
        self.assertEqual(self.a.previous(date(2026, 12, 9), explicit=self.day), self.f)
        with self.assertRaises(ValueError):
            self.a.previous(date(2026, 12, 9))
        with self.assertRaisesRegex(ValueError, "周末"):
            self.a.previous(date(2026, 12, 12))

    def test_authorized_csv_import_atomic_and_unit_separate(self):
        p = self.work / "history.csv"
        prefix = f"name,product_id,spec,date,unit,price,receipt\n{SPOT},201102250059,{history.SPECS[SPOT]},2026-12-07,元/吨,85000,SMM export\n"
        p.write_text(prefix + f"{SPOT},wrong,unknown,2026-12-06,元/吨,80000,bad\n")
        with self.assertRaises(ValueError):
            self.a.import_csv(p)
        self.assertEqual(self.a.window(self.day)[2], {})
        p.write_text(prefix)
        self.assertEqual(self.a.import_csv(p), 1)
        self.assertEqual(self.a.import_csv(p), 0)
        self.assertEqual(self.a.window(self.day)[2][(SPOT, "元/吨")][self.day], 85000)

    def test_30_day_cutoff_and_missing_day_splits_graph(self):
        base = date.fromisoformat(self.day)
        it = next(x for x in self.f["items"] if x["品种"] == SPOT)
        for offset in (1, 2, 4, 5, 30, 31, -1):
            day = (base - timedelta(days=offset)).isoformat()
            fake = copy.deepcopy(self.f)
            fake["meta"]["report_date"] = day
            for row in fake["items"]:
                row["报价日"] = day
            if offset == 2:
                next(x for x in fake["items"] if x["品种"] == SPOT)["单位"] = "美元/吨"
            self.put(fake)
        self.put()
        w = self.a.window(self.day)
        self.assertEqual((w[1]-w[0]).days, 29)
        self.assertEqual(len(w[3]), 5)
        svg = chart(it, w, self.day)
        self.assertEqual(svg.count("<polyline"), 2)
        self.assertIn("4/5", svg)

    def test_masked_smm_chart_is_not_imported(self):
        payload = {"code": 0, "data": [{"product_id": "201102250059", "renew_date": self.day, "average": 86491.35}]}
        html = '<div class="chart-guest-mask chart_guest_mask">登录</div>'
        html += f'<script id="spot-chart-data" type="application/json">{json.dumps(payload)}</script>'
        with patch.object(smm_newenergy, "_fetch_html", return_value=html):
            self.assertEqual(smm_newenergy.parse_category_history("201102250059"), [])

    def test_default_falls_back_on_failure_and_current_only_never_does(self):
        self.put()
        out = self.work / "pdfs"
        async def render(html, dest):
            self.assertIn("上一交易日版", html)
            self.assertNotIn("今日操作", html)
            self.assertIn("0.90%（LC2612）", html)
            self.assertNotIn("LC2705", html)
            dest.write_bytes(b"%PDF-test")
        args = ["brief_pdf.py", "--data-dir", str(self.work)]
        with patch("brief_pdf.beijing_today", return_value=self.run_day), patch("brief_pdf.OUTDIR", out), \
             patch("brief_pdf.render", render), patch("brief_pdf.collect", side_effect=ValueError("incomplete")), \
             contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            with patch("sys.argv", args):
                self.assertEqual(brief_pdf.main(), 0)
            with patch("sys.argv", args+["--current-only"]):
                self.assertEqual(brief_pdf.main(), 2)
            self.assertEqual([p.name for p in out.glob("*.pdf")], [f"上交易日版_锂价日报_{self.day}.pdf"])


if __name__ == "__main__":
    unittest.main()
