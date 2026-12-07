"""Read-only procurement market evidence. No data collection, sends or ERP writes."""
import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

from brief_core import CONTRACT, LITHIUM, basis_summary, positive, quote_coverage, report_date

SCHEMA = "smmreport.market-snapshot.v1"
UNIT = "CNY/t"
SPOT_SERIES = "SMM:201102250059"
FUTURES_SERIES = "GFEX:LC"
MAX_BYTES = 128 * 1024
MAX_FACTS_BYTES = 8 * 1024 * 1024
SPOT_SOURCE = "https://www.smm.com.cn/price/201102250059"
GFEX_RULES = "https://www.gfex.com.cn/gfex/sytslqhhy/202307/9ad927b8ec4c458594e172fd1ada2a9b.shtml"
KLINE_SOURCE = "https://finance.sina.com.cn/futures/"


def iso_date(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("date must be YYYY-MM-DD")


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def finish(data):
    return {**data, "snapshot_id": "sha256:" + sha256(json_bytes(data)).hexdigest()}


def read_json(path, limit):
    with Path(path).open("rb") as file:
        raw = file.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("input exceeds size limit")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("input must be a JSON object")
    return data, raw


def make_snapshot(facts, raw):
    """Normalize the frozen facts that generated a report, not its narrative."""
    day = report_date(facts)
    coverage, problems = quote_coverage(facts["items"], day, require_id=True)
    li = next(row for row in facts["items"] if row["品种"] == LITHIUM)
    if li.get("品种ID") != "201102250059" or li.get("单位") != "元/吨":
        raise ValueError("battery-grade lithium carbonate series or unit does not match")
    rate, _, _ = basis_summary(facts, day, li["均价"])
    settlement = None
    if rate is not None:
        matched = next(r for r in facts["near_basis"] if r["品种"] == LITHIUM)
        settlement = {
            "series": FUTURES_SERIES, "contract": matched["近月合约"],
            "date": matched["近月结算日"], "value": matched["近月结算价"],
            "unit": UNIT, "source": matched["近月结算来源"], "source_locator": KLINE_SOURCE,
        }
    return finish({
        "schema": SCHEMA, "data_date": day, "subject": LITHIUM,
        "facts_sha256": sha256(raw).hexdigest(),
        "coverage": coverage, "coverage_complete": not problems,
        "coverage_problem_names": problems,
        "spot": {"series": SPOT_SERIES, "date": day, "value": li["均价"], "unit": UNIT,
                 "source": "SMM", "source_locator": SPOT_SOURCE},
        "near_settlement": settlement,
        "near_basis_pct": round(rate, 2) if rate is not None else None,
        "near_policy": GFEX_RULES, "continuous_identity": "not_used_unverified",
    })


def check_snapshot(data, day):
    payload = {k: v for k, v in data.items() if k != "snapshot_id"}
    if (data.get("schema") != SCHEMA or data.get("data_date") != day
            or finish(payload)["snapshot_id"] != data.get("snapshot_id")):
        raise ValueError("snapshot schema, date or integrity check failed")
    spot = data.get("spot")
    if (not isinstance(spot, dict) or spot.get("series") != SPOT_SERIES
            or spot.get("date") != day or spot.get("unit") != UNIT or not positive(spot.get("value"))):
        raise ValueError("invalid spot observation")
    near = data.get("near_settlement")
    rate = data.get("near_basis_pct")
    if near is None:
        if rate is not None:
            raise ValueError("basis lacks settlement evidence")
    elif (not isinstance(near, dict) or near.get("series") != FUTURES_SERIES
          or near.get("date") != day or near.get("unit") != UNIT
          or not isinstance(near.get("contract"), str) or not CONTRACT.fullmatch(near["contract"])
          or not positive(near.get("value")) or not near.get("source_locator")
          or rate != round((spot["value"] - near["value"]) / spot["value"] * 100, 2)):
        raise ValueError("invalid near settlement or ratio")


def publish(root, data):
    """Create one immutable daily file without clobbering an earlier snapshot."""
    root = Path(root).resolve(strict=True)
    day = iso_date(data["data_date"])
    check_snapshot(data, day)
    name = root / (day + ".json")
    blob = json_bytes(data) + b"\n"
    with NamedTemporaryFile(dir=root, delete=False) as file:
        tmp = Path(file.name)
        file.write(blob)
    try:
        try:
            name.hardlink_to(tmp)
        except FileExistsError:
            old = SnapshotStore(root).get(data["data_date"])
            if old != data:
                raise ValueError("snapshot date already exists with different evidence")
    finally:
        tmp.unlink(missing_ok=True)
    return name


def evidence_reply(status, issues, **values):
    return {"status": status, "issues": issues, **values}


class SnapshotStore:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("snapshot store must be a directory")

    def get(self, day):
        day = iso_date(day)
        path = self.root / (day + ".json")
        if path.is_symlink():
            raise ValueError("linked snapshot not permitted")
        snap, _ = read_json(path, MAX_BYTES)
        check_snapshot(snap, day)
        return snap

    def inspect(self, day):
        snap = self.get(day)
        issues = []
        if snap.get("coverage_complete") is not True:
            issues.append("quote_coverage_incomplete")
        if not snap.get("near_settlement"):
            issues.append("same_day_near_settlement_missing")
        return evidence_reply("degraded" if issues else "evidence_ready", issues, snapshot=snap)

    def compare(self, earlier, later):
        earlier, later = iso_date(earlier), iso_date(later)
        if earlier >= later:
            raise ValueError("earlier must precede later")
        a, b = self.get(earlier), self.get(later)
        old, new = a.get("near_settlement"), b.get("near_settlement")
        if not old or not new:
            return evidence_reply("not_comparable", ["same_day_near_settlement_missing"],
                                  snapshot_ids=[a["snapshot_id"], b["snapshot_id"]])
        keys = ("series", "contract", "unit")
        if any(old[k] != new[k] for k in keys):
            return evidence_reply("not_comparable", ["contract_or_series_changed"],
                                  contracts=[old["contract"], new["contract"]],
                                  snapshot_ids=[a["snapshot_id"], b["snapshot_id"]])
        return evidence_reply(
            "comparable", ([] if a.get("coverage_complete") and b.get("coverage_complete")
                           else ["quote_coverage_incomplete"]),
            contract=old["contract"], dates=[earlier, later],
            basis_pct=[a["near_basis_pct"], b["near_basis_pct"]],
            delta_percentage_points=round(b["near_basis_pct"] - a["near_basis_pct"], 2),
            snapshot_ids=[a["snapshot_id"], b["snapshot_id"]],
        )

    def prepare_sa_evidence(self, day, clause):
        """Prepare evidence only. Caller-supplied references are not approval proof."""
        snap = self.get(day)
        required = ("agreement_id", "clause_ref", "clause_version", "effective_from",
                    "valid_through", "index_series", "pricing_day", "unit")
        missing = [key for key in required if not isinstance(clause.get(key), str) or not clause[key].strip()]
        issues = ["clause_fields_missing"] if missing else []
        if snap.get("coverage_complete") is not True:
            issues.append("quote_coverage_incomplete")
        evidence = None
        if not missing:
            effective, valid_through = iso_date(clause["effective_from"]), iso_date(clause["valid_through"])
            if not effective <= day <= valid_through or iso_date(clause["pricing_day"]) != day:
                issues.append("pricing_day_not_covered")
            if clause["unit"] != UNIT:
                issues.append("unit_mismatch")
            if clause["index_series"] == SPOT_SERIES:
                evidence = snap.get("spot")
            elif clause["index_series"] == FUTURES_SERIES:
                evidence = snap.get("near_settlement")
                if not evidence or clause.get("contract") != evidence["contract"]:
                    issues.append("required_exact_contract_not_available")
            else:
                issues.append("contract_index_not_supported")
        result = {"snapshot_id": snap["snapshot_id"],
                  "human_review_required": True, "agreement_verified": False}
        if issues:
            return evidence_reply("blocked", issues, missing_fields=missing, **result)
        return evidence_reply("draft_only", [], index_evidence=evidence,
                              clause_reference={k: clause[k] for k in ("agreement_id", "clause_ref", "clause_version")},
                              **result)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="command", required=True)
    freeze = sub.add_parser("snapshot", help="export from an existing facts.json; no collection")
    freeze.add_argument("--facts", required=True, type=Path)
    freeze.add_argument("--store", type=Path, help="optional pre-existing directory for an immutable snapshot")
    for cmd in ("inspect", "compare", "sa-draft"):
        query = sub.add_parser(cmd)
        query.add_argument("--store", required=True, type=Path)
        if cmd == "compare":
            query.add_argument("--earlier", required=True)
            query.add_argument("--later", required=True)
        else:
            query.add_argument("--date", required=True)
        if cmd == "sa-draft":
            query.add_argument("--clause", type=Path, required=True)
    args = cli.parse_args(argv)
    try:
        if args.command == "snapshot":
            facts, raw = read_json(args.facts, MAX_FACTS_BYTES)
            snap = make_snapshot(facts, raw)
            if args.store:
                publish(args.store, snap)
            out = snap
        else:
            store = SnapshotStore(args.store)
            if args.command == "inspect":
                out = store.inspect(args.date)
            elif args.command == "compare":
                out = store.compare(args.earlier, args.later)
            else:
                clause, _ = read_json(args.clause, MAX_BYTES)
                out = store.prepare_sa_evidence(args.date, clause)
        print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (OSError, KeyError, ValueError, TypeError) as exc:
        print(json.dumps(evidence_reply("error", [str(exc)]), ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
