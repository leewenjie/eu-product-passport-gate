"""EU Battery Passport Validator & Access-Tier Partitioner (Regulation (EU) 2023/1542, mandatory Feb 18, 2027)."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

MANDATORY_DATE = "2027-02-18"
VALID_CATEGORIES = {"EV", "LMT", "INDUSTRIAL_GT_2KWH"}
VALID_CARBON_CLASSES = {"A", "B", "C", "D", "E"}
GS1_URI_RE = re.compile(r"^https://[^\s/]+/01/\d{14}/21/[A-Za-z0-9._-]+$")
EORI_RE = re.compile(r"^[A-Z]{2}[A-Za-z0-9]{1,15}$")

# Regulation (EU) 2023/1542 Annex XIII required fields partitioned by legal access tier
PUBLIC_REQUIRED_FIELDS = (
    "battery_unique_id",
    "gs1_digital_link_uri",
    "battery_category",
    "manufacturer_name",
    "manufacturer_eori",
    "manufacturing_place_country",
    "manufacturing_date",
    "battery_mass_kg",
    "chemistry",
    "rated_capacity_ah",
    "nominal_voltage_v",
    "rated_energy_kwh",
    "expected_lifetime_cycles",
    "carbon_footprint_kg_co2e_per_kwh",
    "carbon_footprint_performance_class",
    "recycled_content_cobalt_pct",
    "recycled_content_lead_pct",
    "recycled_content_lithium_pct",
    "recycled_content_nickel_pct",
    "eu_declaration_of_conformity_ref",
    "separate_collection_symbol_present",
)

RESTRICTED_REQUIRED_FIELDS = (
    "cell_chemistry_detailed_composition",
    "dismantling_manual_ref",
    "spare_parts_sources",
    "safety_extinguishing_agent",
    "supply_chain_due_diligence_report_ref",
    "test_reports_conformity_ref",
    "bms_state_of_health_protocol",
)

# 2031 statutory minimum recycled content targets (flag early readiness warnings)
RECYCLED_TARGETS_2031 = {
    "recycled_content_cobalt_pct": 16.0,
    "recycled_content_lead_pct": 85.0,
    "recycled_content_lithium_pct": 6.0,
    "recycled_content_nickel_pct": 6.0,
}


@dataclass
class PassportFinding:
    rule_id: str
    severity: str  # ERROR | WARNING
    field: str
    message: str


@dataclass
class BatteryPassportResult:
    regulation: str
    mandatory_deadline: str
    battery_unique_id: str
    battery_category: str
    readiness_score: int
    compliant: bool
    blocking_errors: int
    warnings: int
    findings: List[PassportFinding] = field(default_factory=list)
    public_payload: Dict[str, Any] = field(default_factory=dict)
    restricted_payload: Dict[str, Any] = field(default_factory=dict)


def validate_battery_passport(record: Dict[str, Any]) -> BatteryPassportResult:
    findings: List[PassportFinding] = []
    cat = str(record.get("battery_category", "")).strip().upper()
    bid = str(record.get("battery_unique_id", "")).strip()

    if cat not in VALID_CATEGORIES:
        findings.append(
            PassportFinding(
                "BATT-CAT-001",
                "ERROR",
                "battery_category",
                f"Invalid battery_category '{cat}'. Expected one of {sorted(VALID_CATEGORIES)}",
            )
        )

    for fld in PUBLIC_REQUIRED_FIELDS:
        val = record.get(fld)
        if val is None or (isinstance(val, str) and not val.strip()):
            findings.append(
                PassportFinding("BATT-PUB-001", "ERROR", fld, f"Missing mandatory Annex XIII public field '{fld}'")
            )

    for fld in RESTRICTED_REQUIRED_FIELDS:
        val = record.get(fld)
        if val is None or (isinstance(val, str) and not val.strip()):
            findings.append(
                PassportFinding("BATT-RST-001", "ERROR", fld, f"Missing mandatory Annex XIII restricted/notified-body field '{fld}'")
            )

    # GS1 Digital Link QR URI check
    uri = str(record.get("gs1_digital_link_uri", "")).strip()
    if uri and not GS1_URI_RE.match(uri):
        findings.append(
            PassportFinding(
                "BATT-QR-001",
                "ERROR",
                "gs1_digital_link_uri",
                f"GS1 Digital Link URI '{uri}' must follow https://<domain>/01/<14-digit-GTIN>/21/<serial>",
            )
        )

    # EU EORI format check
    eori = str(record.get("manufacturer_eori", "")).strip().upper()
    if eori and not EORI_RE.match(eori):
        findings.append(
            PassportFinding(
                "BATT-EORI-001",
                "ERROR",
                "manufacturer_eori",
                f"Invalid EU EORI format '{eori}' (expected 2-letter country + up to 15 alphanumeric chars)",
            )
        )

    # Industrial >2 kWh scope check
    energy = record.get("rated_energy_kwh")
    if cat == "INDUSTRIAL_GT_2KWH" and isinstance(energy, (int, float)) and energy <= 2.0:
        findings.append(
            PassportFinding(
                "BATT-SCOPE-001",
                "WARNING",
                "rated_energy_kwh",
                f"Industrial battery rated_energy_kwh={energy} <= 2.0 kWh (check exemption threshold)",
            )
        )

    # Carbon footprint & class validation
    cf = record.get("carbon_footprint_kg_co2e_per_kwh")
    if isinstance(cf, (int, float)) and cf <= 0:
        findings.append(
            PassportFinding("BATT-CF-001", "ERROR", "carbon_footprint_kg_co2e_per_kwh", "Carbon footprint must be > 0 kg CO2e/kWh")
        )
    cf_cls = str(record.get("carbon_footprint_performance_class", "")).strip().upper()
    if cf_cls and cf_cls not in VALID_CARBON_CLASSES:
        findings.append(
            PassportFinding("BATT-CF-002", "ERROR", "carbon_footprint_performance_class", f"Invalid carbon class '{cf_cls}' (expected A-E)")
        )

    # Recycled content numeric bounds (0-100%) + 2031 target readiness warning
    for fld, target_2031 in RECYCLED_TARGETS_2031.items():
        val = record.get(fld)
        if isinstance(val, (int, float)):
            if val < 0 or val > 100:
                findings.append(PassportFinding("BATT-REC-001", "ERROR", fld, f"{fld}={val} out of 0-100% range"))
            elif val < target_2031:
                findings.append(
                    PassportFinding(
                        "BATT-REC-2031",
                        "WARNING",
                        fld,
                        f"{fld}={val}% is below Aug 2031 statutory minimum ({target_2031}%)",
                    )
                )

    public_payload = {k: record.get(k) for k in PUBLIC_REQUIRED_FIELDS if k in record}
    restricted_payload = {
        "battery_unique_id": bid,
        "access_tier": "LEGITIMATE_INTEREST_AND_NOTIFIED_BODY",
        **{k: record.get(k) for k in RESTRICTED_REQUIRED_FIELDS if k in record},
    }

    blocking = sum(1 for f in findings if f.severity == "ERROR")
    warnings = sum(1 for f in findings if f.severity == "WARNING")
    score = max(0, 100 - min(100, blocking * 12 + warnings * 3))

    return BatteryPassportResult(
        regulation="Regulation (EU) 2023/1542 (Annex XIII Battery Passport)",
        mandatory_deadline=MANDATORY_DATE,
        battery_unique_id=bid,
        battery_category=cat,
        readiness_score=score,
        compliant=(blocking == 0),
        blocking_errors=blocking,
        warnings=warnings,
        findings=findings,
        public_payload=public_payload,
        restricted_payload=restricted_payload,
    )


def write_battery_passport_bundle(result: BatteryPassportResult, output_dir: Path) -> Dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    pub_path = output_dir / "public_battery_passport.json"
    rst_path = output_dir / "restricted_notified_body_passport.json"
    rpt_path = output_dir / "battery_passport_validation.json"
    qr_path = output_dir / "qr_payload.txt"

    pub_path.write_text(json.dumps({"generated_at_utc": generated_at, **result.public_payload}, indent=2), encoding="utf-8")
    rst_path.write_text(json.dumps({"generated_at_utc": generated_at, **result.restricted_payload}, indent=2), encoding="utf-8")
    qr_path.write_text(str(result.public_payload.get("gs1_digital_link_uri", "")) + "\n", encoding="utf-8")
    rpt_path.write_text(json.dumps({"generated_at_utc": generated_at, **asdict(result)}, indent=2), encoding="utf-8")

    sha_lines = []
    for p in (pub_path, rst_path, rpt_path, qr_path):
        sha_lines.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}")
    sha_path = output_dir / "SHA256SUMS.txt"
    sha_path.write_text("\n".join(sha_lines) + "\n", encoding="utf-8")

    return {"public": pub_path, "restricted": rst_path, "report": rpt_path, "qr": qr_path, "sha256": sha_path}
