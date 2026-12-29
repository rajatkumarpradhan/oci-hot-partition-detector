"""Command line entry point: project the keyspace and report the hot partitions."""

from __future__ import annotations

import argparse
import json
import sys

from .inventory import InventoryError, load_keyspace
from .plan import SEVERITIES, Plan, analyse

EXIT_CLEAN = 0
EXIT_INPUT_ERROR = 1
EXIT_FINDINGS = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hotpart",
        description="Project partition keys forward and find the partitions that fill first.",
    )
    parser.add_argument("inventory", help="JSON keyspace inventory")
    parser.add_argument("--fail-on", choices=SEVERITIES,
                        help="exit 2 when a finding at or above this severity exists")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    return parser


def render(plan: Plan) -> str:
    horizon = plan.keyspace.horizon_months
    lines = [
        f"growth {plan.keyspace.growth_pct_per_month:.1f}% per month over {horizon} months, "
        f"so every partition is {plan.growth_factor:.2f} times its size now",
        "",
    ]
    for report in plan.reports:
        table = report.table
        lines.append(
            f"{table.name}: {table.total_keys} keys now, {report.projected_total} at the horizon, "
            f"{table.total_capacity} of capacity, skew {table.skew:.2f}"
        )
        for item in report.projections:
            part = item.partition
            flag = " OVER" if item.over_capacity else ""
            lines.append(
                f"  {part.id:<8} {part.keys:>9} now {item.projected:>9} at the horizon "
                f"of {part.capacity:>9} capacity{flag}"
            )
    if plan.moves:
        lines.append("")
        lines.append(f"rebalancing {len(plan.moves)} move(s) to even out the tables above a {1.5:.1f} skew:")
        for move in plan.moves:
            lines.append(f"  {move.table}: {move.keys} keys from {move.source} to {move.destination}")
    lines.append("")
    if not plan.findings:
        lines.append("no findings: every partition fits its capacity through the horizon and the split is even")
        return "\n".join(lines)
    lines.append(f"{len(plan.findings)} finding(s):")
    for finding in plan.findings:
        lines.append(f"  {finding.severity:6} {finding.code}  {finding.subject}: {finding.message}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        keyspace = load_keyspace(args.inventory)
        plan = analyse(keyspace)
    except (InventoryError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    if args.json:
        print(json.dumps(plan.as_dict(), indent=2))
    else:
        print(render(plan))

    if args.fail_on and plan.at_or_above(args.fail_on):
        return EXIT_FINDINGS
    return EXIT_CLEAN


if __name__ == "__main__":
    raise SystemExit(main())
