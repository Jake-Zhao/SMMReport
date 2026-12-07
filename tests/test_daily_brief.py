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

SPOT = brief_core.LITHIUM


def fixture(day, spot, near_settle, main_settle, main_code):
    return {
        "meta": {"report_date": day, "futures_date": day},
        "items": [{"品种": SPOT, "板块": "锂盐", "均价": spot, "单位": "元/吨",
                   "报价日": day, "是最新报价日": True, "涨跌幅_pct": -0.8}],
        "basis": [{"品种": SPOT, "现货价": spot, "现货报价日": day, "现货期货同日": True,
                   "期货结算日": day, "期货价口径": "结算价", "期货价": main_settle,
                   "近月合约": "LC2612", "近月结算价": near_settle, "近月结算日": day,
                   "主力合约": main_code, "主力结算价": main_settle, "主力结算日": day,
                   "近月基差率_pct": 999, "基差率_pct": 999}],
    }


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture("2026-12-07", 86500, 85720, 83700, "LC2705")
        self.b = self.f["basis"][0]

    def test_dec04_source_snapshot(self):
        f = json.loads((ROOT / "runtime/work/data/facts.json").read_text())
        html, tone, _ = brief_pdf.build_html(f)
        self.assertIn("1.65%（LC2612）", tone)
        self.assertIn("1.15%（对应 LC2701）", tone)
        self.assertIn("结算日 2026-12-04", html)
        self.assertNotIn("LC2611", html)

    def test_dec07_roll_and_no_trust_in_prefilled_rates(self):
        html, tone, _ = brief_pdf.build_html(self.f)
        self.assertIn("0.90%（LC2612）", tone)
        self.assertIn("3.24%（对应 LC2705）", tone)
        self.assertIn("LC2705 结算 83,700", html)
        self.assertNotIn("999.00%", html)
        self.assertNotIn("LC2701", html)

    def test_missing_near_does_not_destroy_main_or_emit_near_action(self):
        del self.b["近月结算价"]
        _, tone, actions = brief_pdf.build_html(self.f)
        self.assertIn("近月基差未核实", tone)
        self.assertIn("3.24%", tone)
        self.assertIn("暂停", actions[0])

    def test_cross_date_leg_rejected(self):
        self.b["近月结算日"] = "2026-12-04"
        _, tone, _ = brief_pdf.build_html(self.f)
        self.assertNotIn("0.90%", tone)

    def test_missing_futures_keeps_spot_report(self):
        self.f["basis"] = []
        html, tone, actions = brief_pdf.build_html(self.f)
        self.assertIn("86,500", html)
        self.assertIn("基差未核实", tone)
        self.assertIn("暂停", actions[0])

    def test_missing_main_identity_does_not_guess(self):
        self.b["主力结算价"] = 85300
        _, tone, _ = brief_pdf.build_html(self.f)
        self.assertIn("主连对应合约未核实", tone)
        self.assertNotIn("3.24%", tone)
        self.assertIn("0.90%", tone)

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
                out.write_bytes(b"%PDF-test")
            stdout = io.StringIO()
            with patch("brief_pdf.FACTS", fixture_path), patch("brief_pdf.OUTDIR", path), \
                 patch("sys.argv", ["brief_pdf.py", "--no-collect"]), \
                 patch("brief_pdf.render", render), contextlib.redirect_stdout(stdout):
                self.assertEqual(brief_pdf.main(), 0)
            lines = stdout.getvalue().splitlines()
            self.assertEqual(len(lines), 3)
            self.assertTrue(lines[0].startswith("历史预览"))
            self.assertTrue(Path(lines[2]).name.startswith("预览_"))
            self.assertEqual(Path(lines[2]).read_bytes(), b"%PDF-test")

    def test_term_filters_dates_and_does_not_guess_unmatched_main(self):
        rows = [
            {"日期": "2026-12-04", "合约": "LC2611", "月份": "2611", "结算价": 83333},
            {"日期": "2026-12-07", "合约": "LC2705", "月份": "2705", "结算价": 83700, "主力": True},
            {"日期": "2026-12-07", "合约": "LC2612", "月份": "2612", "结算价": 85720},
        ]
        term = {"碳酸锂主连": rows}
        f = build_facts.term_fields("碳酸锂主连", 86500, term, "2026-12-07", 83700)
        self.assertEqual((f["近月合约"], f["主力合约"]), ("LC2612", "LC2705"))
        f = build_facts.term_fields("碳酸锂主连", 86500, term, "2026-12-07", 85300)
        self.assertNotIn("主力合约", f)

    def test_vendor_match_with_tied_volume_remains_unidentified(self):
        rows = [{"成交量": 5, "主力": False}, {"成交量": 5, "主力": False}]
        smm_futures._mark_continuous_match(rows)
        self.assertFalse(any(r["主力"] for r in rows))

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
