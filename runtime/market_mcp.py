"""Local stdio adapter. Only reads date-keyed snapshots from a configured directory."""
import argparse
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from market_agent import SnapshotStore, evidence_reply

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False,
                            idempotentHint=True, openWorldHint=False)


def create_server(store):
    mcp = FastMCP("SMMReport market evidence")

    def run(operation, *args):
        try:
            return operation(*args)
        except FileNotFoundError:
            return evidence_reply("not_found", ["snapshot_not_available"])
        except (ValueError, KeyError, TypeError, OSError):
            return evidence_reply("error", ["invalid_input_or_snapshot"])

    @mcp.tool(annotations=READ_ONLY)
    def inspect_market_snapshot(data_date: str) -> dict:
        """Read verified/degraded lithium market evidence for an exact YYYY-MM-DD."""
        return run(store.inspect, data_date)

    @mcp.tool(annotations=READ_ONLY)
    def compare_same_contract(earlier: str, later: str) -> dict:
        """Compare two frozen observations only if their near contracts match."""
        return run(store.compare, earlier, later)

    @mcp.tool(annotations=READ_ONLY)
    def prepare_sa_review(data_date: str, clause: dict) -> dict:
        """Join market evidence to a supplied clause; never approves or changes SA prices."""
        return run(store.prepare_sa_evidence, data_date, clause)

    return mcp


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--store", required=True, type=Path)
    options = cli.parse_args()
    create_server(SnapshotStore(options.store)).run(transport="stdio")
