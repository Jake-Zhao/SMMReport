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

    def test_chart_cutoff_filters_weekends_and_connects_only_actual_quotes(self):
        base = date.fromisoformat(self.day)
        it = next(x for x in self.f["items"] if x["品种"] == SPOT)
        for offset in (1, 2, 3, 4, 5, 30, 31, -1):
            day = (base - timedelta(days=offset)).isoformat()
            fake = copy.deepcopy(self.f)
            fake["meta"]["report_date"] = day
            for row in fake["items"]:
                row["报价日"] = day
            if offset == 4:
                next(x for x in fake["items"] if x["品种"] == SPOT)["单位"] = "美元/吨"
            self.put(fake)
        self.put()
        w = self.a.window(self.day)
        self.assertEqual((w[1]-w[0]).days, 29)
        self.assertIn("2026-12-06", w[3])  # Historical weekend row is not drawn.
        svg = chart(it, w, self.day)
        self.assertIn('points="2.0,7.5 36.5,7.5 71.0,7.5"', svg)
        self.assertEqual(svg.count("<polyline"), 1)
        self.assertEqual(svg.count("<circle"), 3)
        self.assertNotIn("<small>", svg)

    def test_weekly_chart_connects_four_published_quotes_without_counts(self):
        row = next(x for x in self.f["items"] if x["品种"] in history.WEEKLY)
        self.put()
        start, end, _, sessions = self.a.window(self.day)
        row.update({"报价日": "2026-12-04", "均价": 105})
        key = (row["品种"], row["单位"])
        observations = {key: {"2026-11-13": 95, "2026-11-20": 100, "2026-11-27": 102,
                              "2026-12-04": 101, "2026-12-05": 999}}
        svg = chart(row, (start, end, observations, sessions), self.day)
        self.assertEqual(svg.count("<polyline"), 1)
        self.assertEqual(svg.count("<circle"), 4)
        self.assertIn("95–105", svg)
        self.assertNotIn("<small>", svg)
        single = chart(row, (start, end, {}, sessions), self.day)
        self.assertEqual(single.count("<circle"), 1)
        self.assertNotIn("<polyline", single)
        self.assertIn("暂无报价", chart({**row, "均价": None}, (start, end, {}, sessions), self.day))

    def test_chart_ignores_invalid_current_quote_date(self):
        it = next(x for x in self.f["items"] if x["品种"] == SPOT)
        self.put()
        w = self.a.window(self.day)
        archived = chart(it, w, self.day)
        for stamp in ("unknown", "20261207", ["2026-12-07"]):
            self.assertEqual(chart({**it, "报价日": stamp, "均价": 999}, w, self.day),
                             archived)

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

class WeeklyAndQuarantineTests(unittest.TestCase):
    setUp = HistoryTests.setUp
    put = HistoryTests.put
    # Keep these fixtures entirely private to the test's temporary archive.
    def test_prior_weekly_outside_window_and_newer_actual_replace(self):
        name = next(iter(history.WEEKLY))
        row = next(x for x in self.f["items"] if x["品种"] == name)
        row.update({"报价日": "2026-12-04", "均价": 100.0})
        self.put()
        with contextlib.closing(self.a.connect()) as c, c:
            self.a._write(c, {**row, "报价日": "2026-11-01", "均价": 80.0}, "smm-export", "fixture", self.run_day)
        updated, basis = self.a.weekly_quotes(self.f["items"], self.day)
        self.assertEqual(basis[name], ("2026-11-01", 80))
        self.assertNotIn("2026-11-01", self.a.window(self.day)[2][(name, row["单位"])])
        with contextlib.closing(self.a.connect()) as c, c:
            self.a._write(c, {**row, "报价日": self.day, "均价": 120.0}, "smm-export", "fixture", self.run_day)
            self.a._write(c, {**row, "报价日": "2026-12-08", "均价": 999.0}, "smm-export", "fixture", self.run_day)
        updated, basis = self.a.weekly_quotes(self.f["items"], self.day)
        html, _, _ = brief_pdf.build_html({**self.f, "items": updated}, weekly_bases=basis,
                                               window=self.a.window(self.day))
        daily, weekly = html.split('<section class="weekly-block">')
        self.assertNotIn(name, daily)
        self.assertEqual(weekly.count(name), 1)
        self.assertIn("+20.00%", weekly)
        self.assertIn("对比 12-04", weekly)
        self.assertNotIn("999", weekly)

    def test_weekly_price_and_baseline_exclude_legacy_trend_points(self):
        name = sorted(history.WEEKLY)[0]
        row = next(x for x in self.f["items"] if x["品种"] == name)
        row.update({"报价日": "2026-12-04", "均价": 100.0})
        self.put()
        with contextlib.closing(self.a.connect()) as c, c:
            for quote_day, price, source in (("2026-11-27", 80.0, "report"),
                                            ("2026-12-03", 90.0, "legacy"),
                                            ("2026-12-07", 120.0, "legacy")):
                self.a._write(c, {**row, "报价日": quote_day, "均价": price}, source, "fixture", self.run_day)
        updated, basis = self.a.weekly_quotes(self.f["items"], self.run_day.isoformat())
        current = next(x for x in updated if x["品种"] == name)
        self.assertEqual((current["报价日"], current["均价"], basis[name]),
                         ("2026-12-04", 100.0, ("2026-11-27", 80.0)))
        chart = self.a.window(self.run_day.isoformat())[2][(name, row["单位"])]
        self.assertEqual({day: chart[day] for day in ("2026-12-03", "2026-12-07")},
                         {"2026-12-03": 90.0, "2026-12-07": 120.0})
        with contextlib.closing(self.a.connect()) as c, c:
            self.a._write(c, {**row, "报价日": "2026-12-07", "均价": 120.0}, "smm-export", "fixture", self.run_day)
        updated, basis = self.a.weekly_quotes(self.f["items"], self.run_day.isoformat())
        current = next(x for x in updated if x["品种"] == name)
        self.assertEqual((current["报价日"], current["均价"], basis[name]),
                         ("2026-12-07", 120.0, ("2026-12-04", 100.0)))

    def test_authorized_weekly_correction_keeps_same_quote_date(self):
        name = next(iter(history.WEEKLY))
        row = next(x for x in self.f["items"] if x["品种"] == name)
        row["均价"] = 120.0
        self.put()
        with contextlib.closing(self.a.connect()) as c, c:
            self.a._write(c, {**row, "报价日": "2026-12-04", "均价": 100.0}, "report", "fixture", self.run_day)
            self.a._write(c, {**row, "均价": 130.0}, "smm-export", "fixture", self.run_day)
        updated, basis = self.a.weekly_quotes(self.f["items"], self.day)
        new_row = next(x for x in updated if x["品种"] == name)
        self.assertEqual((new_row["报价日"], new_row["均价"], basis[name]), (self.day, 130.0, ("2026-12-04", 100.0)))

    def test_settlement_history_carried_into_quarantine(self):
        base = self.work / "futures_settle_history.json"
        original = {"2026-12-04": {"LC2612": 85760}}
        brief_pdf.save_json(original, base)
        next_history = {**original, self.day: {"LC2612": 85720}}
        def collect(stage):
            self.assertEqual(json.loads((stage / base.name).read_text()), original)
            brief_pdf.save_json(next_history, stage / base.name)
            brief_pdf.save_json(self.f, stage / "facts.json")
        with patch("brief_pdf.collect", side_effect=collect):
            f, settlements = brief_pdf.collect_candidate(self.work)
        self.assertEqual((f, settlements), (self.f, next_history))
        self.assertEqual(json.loads(base.read_text()), original)

    def test_legacy_does_not_itself_certify_yesterday(self):
        with contextlib.closing(self.a.connect()) as c, c:
            for row in self.f["items"]:
                self.a._write(c, row, "legacy", "fixture", self.run_day)
        with self.assertRaisesRegex(ValueError, "没有完整"):
            self.a.previous(self.run_day)

    def test_rejected_collection_cannot_publish_staged_files(self):
        self.put()
        def collect(stage):
            self.assertNotEqual(stage, self.work)
            (stage / "facts.json").write_text("rejected")
            (stage / "metal_prices.db").write_bytes(b"not a database")
            raise ValueError("external benchmark mismatch")
        with patch("brief_pdf.collect", side_effect=collect):
            with self.assertRaisesRegex(ValueError, "benchmark mismatch"):
                brief_pdf.collect_candidate(self.work)
        self.assertFalse((self.work / "metal_prices.db").exists())
        self.assertFalse((self.work / "facts.json").exists())
        self.assertEqual(self.a.previous(self.run_day), self.f)

    def test_daily_streak_stops_at_a_missing_known_day(self):
        core = next(x for x in self.f["items"] if x["品种"] == SPOT)
        core["trend"] = {"streak_dir":"跌", "streak_len": 4, "chg_5obs_pct": -8}
        self.put()
        old = copy.deepcopy(self.f)
        old["meta"]["report_date"] = "2026-12-04"
        for item in old["items"]:
            item["报价日"] = "2026-12-04"
        old["items"] = [x for x in old["items"] if x["品种"] != SPOT]
        with contextlib.closing(self.a.connect()) as c, c:
            for item in old["items"]:
                self.a._write(c, item, "report", "fixture", self.run_day)
        html, tone, _ = brief_pdf.build_html(self.f, window=self.a.window(self.day),
                                           fallback=True, run_day=self.run_day)
        self.assertNotIn("连跌 4", tone)
        self.assertNotIn("-8.00%", html)

    def test_extreme_movers_are_capped_without_hiding_count(self):
        for item in self.f["items"]:
            item["涨跌幅_pct"] = 4.0
        html, _, _ = brief_pdf.build_html(self.f)
        self.assertIn("其余 45 项见日频表", html)


if __name__ == "__main__":
    unittest.main()
