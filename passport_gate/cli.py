"""CLI for Hillmere EU Battery Passport (Feb 18, 2027) & EUDR SME (Jun 30, 2027) Zero-Egress Gate."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .battery import validate_battery_passport, write_battery_passport_bundle
from .eudr import validate_eudr_dds, write_eudr_bundle


def _write_github_outputs(values: dict[str, str]) -> None:
    out_file = os.environ.get("GITHUB_OUTPUT")
    if not out_file:
        return
    with open(out_file, "a", encoding="utf-8") as fh:
        for k, v in values.items():
            fh.write(f"{k}={v}\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Zero-egress EU Battery Passport (Reg 2023/1542) and EUDR TRACES GeoJSON (Reg 2023/1115) gate."
    )
    parser.add_argument("--mode", choices=["battery", "eudr"], required=True)
    parser.add_argument("--input", required=True, help="Path to Battery Passport JSON or EUDR DDS JSON")
    parser.add_argument("--output-dir", default="passport-gate-out")
    args = parser.parse_args(argv)

    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    out_dir = Path(args.output_dir)

    if args.mode == "battery":
        res = validate_battery_passport(payload)
        write_battery_passport_bundle(res, out_dir)
        _write_github_outputs(
            {
                "compliant": "true" if res.compliant else "false",
                "readiness_score": str(res.readiness_score),
                "blocking_errors": str(res.blocking_errors),
                "warnings": str(res.warnings),
            }
        )
        print(
            f"EU Battery Passport Gate: score={res.readiness_score}/100 compliant={res.compliant} "
            f"errors={res.blocking_errors} warnings={res.warnings}"
        )
        return 0 if res.compliant else 2

    res_e = validate_eudr_dds(payload)
    write_eudr_bundle(res_e, out_dir)
    _write_github_outputs(
        {
            "compliant": "true" if res_e.compliant else "false",
            "readiness_score": str(res_e.readiness_score),
            "blocking_errors": str(res_e.blocking_errors),
            "warnings": str(res_e.warnings),
        }
    )
    print(
        f"EUDR DDS Gate: score={res_e.readiness_score}/100 compliant={res_e.compliant} "
        f"plots={res_e.features_checked} area_ha={res_e.total_area_ha} errors={res_e.blocking_errors}"
    )
    return 0 if res_e.compliant else 2


if __name__ == "__main__":
    sys.exit(main())
