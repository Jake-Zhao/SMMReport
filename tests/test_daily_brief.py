import contextlib
import copy
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "runtime"), str(ROOT / "runtime/work/scripts")]
import brief_core
import brief_pdf
import build_facts
import smm_futures
from product_catalog import QUOTES, WEEKLY

SPOT = brief_core.LITHIUM


def fixture(day, spot, near_settle, main_settle, main_code):
    return {
        "meta": {"report_date": day, "futures_date": day},
        "items": [{"品种": SPOT, "板块": "锂盐", "均价": spot, "单位": "元/吨",
                   "报价日": day, "是最新报价日": True, "涨跌幅_pct": -0.8}],
        "near_basis": [{"品种": SPOT, "现货价": spot, "现货报价日": day,
                        "近月目标日": day, "近月合约": "LC2612", "近月结算价": near_settle,
                        "近月结算日": day, "近月结算来源": "回归样例", "近月基差率_pct": 999}],
        "basis": [{"品种": SPOT, "主力合约": main_code, "主力结算价": main_settle,
                   "基差率_pct": 999}],
    }


def configured_quotes(day):
    return [{"品种": name, "板块": group, "品种ID": code, "报价日": day,
             "均价": 86500, "单位": "元/吨"} for name, (group, code) in QUOTES.items()]


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture("2026-12-07", 86500, 85720, 83700, "LC2705")
        self.b = self.f["near_basis"][0]

    def test_dec04_source_snapshot(self):
        f = json.loads((ROOT / "runtime/work/data/facts.json").read_text())
        f["near_basis"] = fixture("2026-12-04", 87200, 85760, 86200, "LC2701")["near_basis"]
        html, tone, _ = brief_pdf.build_html(f)
        self.assertIn("1.65%（LC2612）", tone)
        self.assertNotIn("LC2701", tone)
        self.assertIn("结算日 2026-12-04", html)
        self.assertNotIn("LC2611", html)

    def test_dec07_no_unconfirmed_main_or_prefilled_rates(self):
        html, tone, _ = brief_pdf.build_html(self.f)
        self.assertIn("0.90%（LC2612）", tone)
        self.assertIn("LC2612 结算 85,720", html)
        for forbidden in ("LC2705", "LC2701", "999.00%", "3.24%"):
            self.assertNotIn(forbidden, html)

    def test_missing_near_never_uses_later_contract_or_drives_action(self):
        del self.b["近月结算价"]
        _, tone, actions = brief_pdf.build_html(self.f)
        self.assertIn("近月基差未核实（LC2612）", tone)
        self.assertNotIn("3.24%", tone)
        self.assertIn("暂停", actions[0])

    def test_cross_date_leg_rejected(self):
        self.b["近月结算日"] = "2026-12-04"
        _, tone, _ = brief_pdf.build_html(self.f)
        self.assertNotIn("0.90%", tone)

    def test_missing_futures_keeps_spot_report(self):
        self.f["basis"] = []
        self.f["near_basis"] = []
        html, tone, actions = brief_pdf.build_html(self.f)
        self.assertIn("86,500", html)
        self.assertIn("基差未核实", tone)
        self.assertIn("暂停", actions[0])

    def test_verified_near_survives_missing_continuous(self):
        self.f["basis"] = []
        _, tone, _ = brief_pdf.build_html(self.f)
        self.assertIn("0.90%（LC2612）", tone)

    def test_missing_daily_change_is_not_flat(self):
        self.f["items"][0]["涨跌幅_pct"] = None
        self.b["近月结算价"] = 83000
        _, _, actions = brief_pdf.build_html(self.f)
        self.assertFalse(any("小比例锁价" in a for a in actions))

    def test_stale_daily_mover_never_in_today_movers(self):
        stale = copy.deepcopy(self.f["items"][0])
        stale.update({"品种": "存量报价项", "报价日": "2026-12-04", "涨跌幅_pct": 4,
                      "是最新报价日": False})
        self.f["items"].append(stale)
        html, _, _ = brief_pdf.build_html(self.f)
        self.assertIn("存量报价项", html)
        self.assertNotIn("异动（单日", html)

    def test_live_rejects_stale_and_mixed_bundle(self):
        with patch("brief_core.beijing_today", return_value=date(2026, 12, 8)):
            with self.assertRaises(ValueError):
                brief_core.report_date(self.f, live=True)
        self.f["meta"]["report_date"] = "2026-12-08"
        with self.assertRaises(ValueError):
            brief_core.report_date(self.f)

    def test_cli_preview_three_lines_and_atomic_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            fixture_path = path / "facts.json"
            fixture_path.write_text(json.dumps(self.f))
            async def render(html, out):
                self.assertIn("历史预览，请勿发送", html)
                self.assertIn("历史行情参考", html)
                self.assertNotIn("今日操作", html)
                out.write_bytes(b"%PDF-test")
            stdout = io.StringIO()
            with patch("brief_pdf.FACTS", fixture_path), patch("brief_pdf.OUTDIR", path), \
                 patch("sys.argv", ["brief_pdf.py", "--no-collect"]), \
                 patch("brief_pdf.render", render), contextlib.redirect_stdout(stdout):
                self.assertEqual(brief_pdf.main(), 0)
            lines = stdout.getvalue().splitlines()
            self.assertEqual(len(lines), 3)
            self.assertTrue(lines[0].startswith("历史预览"))
            self.assertTrue(lines[1].startswith("历史参考："))
            self.assertTrue(Path(lines[2]).name.startswith("预览_"))
            self.assertEqual(Path(lines[2]).read_bytes(), b"%PDF-test")

    def test_trade_calendar_does_not_roll_when_nearer_price_is_missing(self):
        def bars(code):
            if code == "LC2701":
                return [{"d": "2026-12-07", "settle": 85300}]
            if code == "LC2705":
                return [{"d": "2026-12-07", "settle": 85300}]
            return []
        with patch("smm_futures.fetch_daily_bars", side_effect=bars), patch("smm_futures._fetch_raw", return_value={}):
            rows = smm_futures.fetch_term_structure("2026-12-07", months=6)["碳酸锂主连"]
        current = [r for r in rows if r["近月目标"]]
        self.assertEqual([(r["合约"], r["结算价"]) for r in current], [("LC2612", None)])
        self.assertFalse(any(r["主力"] for r in rows))
        self.assertNotIn("近月结算价", build_facts.term_fields("碳酸锂主连", 86500, {"碳酸锂主连": rows}, "2026-12-07"))

    def test_roll_requires_tenth_unique_completed_session(self):
        dates = [1, 2, 3, 4, 7, 8, 9, 10, 11, 14]
        rows = [{"d": f"2026-12-{n:02d}", "settle": 85720} for n in dates]
        target = lambda d, rows: smm_futures._lc_near_month(d, ["2612", "2701"], rows)
        self.assertEqual(target(date(2026, 12, 14), rows), "2612")
        self.assertEqual(target(date(2026, 12, 15), rows), "2701")
        self.assertEqual(target(date(2026, 12, 15), rows[1:] + [rows[-1]]), "2612")
        self.assertEqual(list(smm_futures._months_from(date(2026, 12, 31), 2)), ["2612", "2701"])

    def test_same_day_fallback_from_exact_contract_only(self):
        live = [None]*18
        live[9], live[17] = "85720", "2026-12-07"
        with patch("smm_futures.fetch_daily_bars", return_value=[]), \
             patch("smm_futures._fetch_raw", return_value={"nf_LC2612": live}):
            result = smm_futures.fetch_term_structure("2026-12-07", months=2)
        self.assertEqual(result["碳酸锂主连"][0]["结算价"], 85720)

    def test_conflicting_same_day_rows_not_guessed(self):
        bars = [{"d": "2026-12-07", "settle": 83700}, {"d": "2026-12-07", "settle": 85720}]
        with patch("smm_futures.fetch_daily_bars", return_value=bars), \
             patch("smm_futures._fetch_raw") as live:
            result = smm_futures.fetch_term_structure("2026-12-07", months=2)
        live.assert_not_called()
        self.assertIsNone(result["碳酸锂主连"][0]["结算价"])

    def test_build_facts_retains_near_with_no_continuous(self):
        src = json.loads((ROOT / "runtime/work/data/lithium_daily.json").read_text())
        src["futures"] = []
        src["term_structure"] = {"碳酸锂主连": [
            {"合约": "LC2612", "日期": "2026-12-04", "结算价": 85760,
             "近月目标": True, "结算来源": "回归样例"}]}
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "lithium_daily.json"
            output_path = Path(tmp) / "facts.json"
            input_path.write_text(json.dumps(src))
            with patch("sys.argv", ["build_facts.py", str(input_path), str(output_path)]), \
                 patch("build_facts.load_history", return_value=([], {})), contextlib.redirect_stdout(io.StringIO()):
                build_facts.main()
            facts = json.loads(output_path.read_text())
        self.assertEqual(facts["basis"], [])
        self.assertEqual(facts["near_basis"][0]["近月合约"], "LC2612")
        self.assertIn("1.65%（LC2612）", brief_pdf.build_html(facts)[1])

    def test_live_gate_rejects_54_named_placeholders(self):
        rows = configured_quotes("2026-12-07")
        for row in rows:
            if row["品种"] != SPOT:
                row["均价"] = None
        self.f["items"] = rows
        with patch("brief_core.beijing_today", return_value=date(2026, 12, 7)):
            with self.assertRaisesRegex(ValueError, "缺失 54"):
                brief_core.report_date(self.f, live=True)

    def test_daily_and_weekly_validity_are_different(self):
        rows = configured_quotes("2026-12-07")
        weekly = next(x for x in rows if x["品种"] in WEEKLY)
        weekly["报价日"] = "2026-11-30"
        self.f["items"] = rows
        with patch("brief_core.beijing_today", return_value=date(2026, 12, 7)):
            self.assertEqual(brief_core.report_date(self.f, live=True), "2026-12-07")
            weekly["报价日"] = "2026-11-29"
            with self.assertRaisesRegex(ValueError, "周频有效 6/7"):
                brief_core.report_date(self.f, live=True)
        counts, _ = brief_core.quote_coverage(rows, "2026-12-07")
        self.assertEqual((counts["daily"], counts["weekly"], counts["stale"]), (48, 6, 1))

    def test_wrong_code_and_duplicate_row_are_invalid(self):
        rows = configured_quotes("2026-12-07")
        rows[0]["品种ID"] = "wrong"
        rows.append(rows[1].copy())
        counts, _ = brief_core.quote_coverage(rows, "2026-12-07", require_id=True)
        self.assertEqual(counts["invalid"], 2)

    def test_realtime_fallback_does_not_relabel_a_stale_row(self):
        rows = [
            {"名称": "碳酸锂主连", "日期": "2026-12-07", "结算价": 83700, "昨结算": 84500},
            {"名称": "沪铜主连", "日期": "2026-12-04", "结算价": 90000, "昨结算": 91000},
        ]
        with patch("smm_futures.fetch_daily_bars", return_value=[]):
            aligned, used = smm_futures.align_futures_to_spot(rows, "2026-12-07")
        self.assertTrue(used)
        self.assertEqual([r["名称"] for r in aligned], ["碳酸锂主连"])


if __name__ == "__main__":
    unittest.main()
