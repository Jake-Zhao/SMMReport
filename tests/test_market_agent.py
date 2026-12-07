import asyncio
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_daily_brief import ROOT, SPOT, configured_quotes, fixture

import market_agent as agent


def snapshot(day, spot, settlement, contract="LC2612", *, complete=True):
    facts = fixture(day, spot, settlement, 0, "LC2705")
    facts["items"] = configured_quotes(day)
    next(r for r in facts["items"] if r["品种"] == SPOT)["均价"] = spot
    if not complete:
        next(r for r in facts["items"] if r["品种"] != SPOT)["均价"] = None
    facts["near_basis"][0]["近月合约"] = contract
    return agent.make_snapshot(facts, agent.json_bytes(facts))


class MarketAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.store = agent.SnapshotStore(self.root)
        self.a = snapshot("2026-12-04", 87200, 85760)
        self.b = snapshot("2026-12-07", 86500, 85720)
        agent.publish(self.root, self.a)
        agent.publish(self.root, self.b)
        self.clause = {
            "agreement_id": "DEMO", "clause_ref": "test §4", "clause_version": "v1",
            "effective_from": "2026-12-01", "valid_through": "2027-03-31",
            "pricing_day": "2026-12-07", "unit": "CNY/t", "index_series": "GFEX:LC",
            "contract": "LC2612",
        }

    def test_comparison_uses_same_contract_only(self):
        result = self.store.compare("2026-12-04", "2026-12-07")
        self.assertEqual((result["status"], result["basis_pct"], result["delta_percentage_points"]),
                         ("comparable", [1.65, 0.9], -0.75))
        self.assertEqual(result["snapshot_ids"], [self.a["snapshot_id"], self.b["snapshot_id"]])

    def test_roll_does_not_compare(self):
        c = snapshot("2026-12-15", 85500, 84100, "LC2701")
        agent.publish(self.root, c)
        self.assertEqual(self.store.compare("2026-12-07", "2026-12-15")["issues"],
                         ["contract_or_series_changed"])

    def test_degraded_with_no_settlement(self):
        c = snapshot("2026-12-08", 85500, None)
        agent.publish(self.root, c)
        result = self.store.inspect("2026-12-08")
        self.assertEqual(result["status"], "degraded")
        self.assertIsNone(result["snapshot"]["near_basis_pct"])
        self.assertEqual(self.store.compare("2026-12-07", "2026-12-08")["status"], "not_comparable")

    def test_market_coverage_incomplete_blocks_sa(self):
        c = snapshot("2026-12-08", 85500, 84100, complete=False)
        agent.publish(self.root, c)
        result = self.store.prepare_sa_evidence("2026-12-08", {**self.clause, "pricing_day": "2026-12-08"})
        self.assertEqual((result["status"], result["issues"]), ("blocked", ["quote_coverage_incomplete"]))

    def test_prepare_draft_leaves_approval_to_people(self):
        result = self.store.prepare_sa_evidence("2026-12-07", self.clause)
        self.assertEqual(result["status"], "draft_only")
        self.assertEqual(result["index_evidence"]["contract"], "LC2612")
        self.assertTrue(result["human_review_required"])
        self.assertFalse(result["agreement_verified"])

    def test_agreement_expired_wrong_unit_or_wrong_contract_blocks(self):
        result = self.store.prepare_sa_evidence("2026-12-07", {
            **self.clause, "valid_through": "2026-12-06", "contract": "LC2705", "unit": "USD/t"})
        self.assertEqual(set(result["issues"]),
                         {"pricing_day_not_covered", "required_exact_contract_not_available", "unit_mismatch"})
        self.assertNotIn("index_evidence", result)

    def test_unsigned_or_unsupported_clause_not_assumed(self):
        self.assertEqual(self.store.prepare_sa_evidence("2026-12-07", {})["status"], "blocked")
        self.assertEqual(self.store.prepare_sa_evidence("2026-12-07", {
            **self.clause, "index_series": "unnamed continuous"})["issues"], ["contract_index_not_supported"])

    def test_immutable_publication_and_bad_digest(self):
        path = agent.publish(self.root, self.a)
        with self.assertRaisesRegex(ValueError, "different evidence"):
            agent.publish(self.root, snapshot("2026-12-04", 87400, 85760))
        body = json.loads(path.read_text())
        body["spot"]["value"] += 1
        path.write_text(json.dumps(body))
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.store.get("2026-12-04")

    def test_reader_only_accepts_exact_date_and_does_not_follow_symlinks(self):
        with self.assertRaises(ValueError):
            self.store.get("../cursor")
        (self.root / "2026-12-08.json").symlink_to(self.root / "2026-12-07.json")
        with self.assertRaisesRegex(ValueError, "linked"):
            self.store.get("2026-12-08")

    def test_cli_entrypoint(self):
        p = subprocess.run([sys.executable, str(ROOT/"runtime/market_agent.py"), "compare", "--store",
                            str(self.root), "--earlier", "2026-12-04", "--later", "2026-12-07"],
                           capture_output=True, text=True, check=True, timeout=8)
        self.assertEqual(json.loads(p.stdout)["delta_percentage_points"], -0.75)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "optional MCP SDK is not installed")
    def test_real_mcp_stdio(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def exercise():
            server = StdioServerParameters(command=sys.executable,
                args=[str(ROOT/"runtime/market_mcp.py"), "--store", str(self.root)])
            async with stdio_client(server) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    self.assertEqual({t.name for t in tools}, {
                        "inspect_market_snapshot", "compare_same_contract", "prepare_sa_review"})
                    self.assertTrue(all(t.annotations.readOnlyHint for t in tools))
                    response = await session.call_tool("compare_same_contract",
                        {"earlier": "2026-12-04", "later": "2026-12-07"})
                    self.assertFalse(response.isError)
                    data = response.structuredContent or json.loads(response.content[0].text)
                    self.assertEqual(data.get("result", data)["delta_percentage_points"], -0.75)
                    draft = await session.call_tool("prepare_sa_review",
                        {"data_date": "2026-12-07", "clause": self.clause})
                    self.assertFalse(draft.isError)
                    data = draft.structuredContent or json.loads(draft.content[0].text)
                    self.assertEqual(data.get("result", data)["status"], "draft_only")

        asyncio.run(asyncio.wait_for(exercise(), timeout=15))


if __name__ == "__main__":
    unittest.main()
