"""EU Deforestation Regulation (EUDR) TRACES GeoJSON & DDS Zero-Egress Validator (Regulation (EU) 2023/1115)."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

EUDR_CUTOFF_DATE = "2020-12-31"
EUDR_LARGE_DEADLINE = "2026-12-30"
EUDR_SME_DEADLINE = "2027-06-30"

# Official EUDR Annex I 4-digit HS/CN prefix map
EUDR_COMMODITY_HS_PREFIXES: Dict[str, Tuple[str, ...]] = {
    "cattle": ("0102", "0201", "0202", "4101", "4104", "4107"),
    "cocoa": ("1801", "1802", "1803", "1804", "1805", "1806"),
    "coffee": ("0901",),
    "oil_palm": ("1207", "1511", "1513", "2306", "2905", "3823"),
    "rubber": ("4001", "4005", "4006", "4007", "4008", "4011", "4012", "4013", "4015", "4016", "4017"),
    "soya": ("1201", "1208", "1507", "2304"),
    "wood": ("4401", "4402", "4403", "4404", "4405", "4406", "4407", "4408", "4409", "4410", "4411", "4412", "4413", "4414", "4415", "4416", "4417", "4418", "4419", "4420", "4421", "4701", "4702", "4703", "4704", "4705", "4801", "4802", "4804", "4805", "4810", "4811", "4818", "4819", "4820", "4901", "9401", "9403"),
}


@dataclass
class EudrFinding:
    rule_id: str
    severity: str  # ERROR | WARNING
    feature_index: int
    message: str


@dataclass
class EudrValidationResult:
    regulation: str
    cutoff_date: str
    sme_deadline: str
    operator_eori: str
    commodity: str
    hs_code: str
    features_checked: int
    total_area_ha: float
    blocking_errors: int
    warnings: int
    readiness_score: int
    compliant: bool
    findings: List[EudrFinding] = field(default_factory=list)


def _decimal_places(val: float) -> int:
    s = f"{val:.10f}".rstrip("0")
    if "." not in s:
        return 0
    return len(s.split(".")[1])


def estimate_polygon_area_ha(ring: Sequence[Sequence[float]]) -> float:
    """Spherical excess approximation of polygon area in hectares on WGS84."""
    if len(ring) < 4:
        return 0.0
    radius_m = 6378137.0
    total = 0.0
    for i in range(len(ring) - 1):
        lon1, lat1 = math.radians(ring[i][0]), math.radians(ring[i][1])
        lon2, lat2 = math.radians(ring[i + 1][0]), math.radians(ring[i + 1][1])
        total += (lon2 - lon1) * (2.0 + math.sin(lat1) + math.sin(lat2))
    area_m2 = abs(total * radius_m * radius_m / 2.0)
    return round(area_m2 / 10000.0, 4)


def validate_eudr_dds(dds_payload: Dict[str, Any]) -> EudrValidationResult:
    findings: List[EudrFinding] = []
    operator_eori = str(dds_payload.get("operator_eori", "")).strip().upper()
    commodity = str(dds_payload.get("commodity", "")).strip().lower()
    hs_code = str(dds_payload.get("hs_code", "")).strip().replace(".", "")
    cutoff_declared = bool(dds_payload.get("deforestation_free_after_2020_12_31"))
    legal_declared = bool(dds_payload.get("legally_produced_country_of_production"))
    geojson = dds_payload.get("geojson") or {}

    if not operator_eori:
        findings.append(EudrFinding("EUDR-OP-001", "ERROR", -1, "Missing operator_eori for TRACES DDS filing"))
    if commodity not in EUDR_COMMODITY_HS_PREFIXES:
        findings.append(
            EudrFinding("EUDR-COM-001", "ERROR", -1, f"Commodity '{commodity}' is not in EUDR Annex I ({sorted(EUDR_COMMODITY_HS_PREFIXES)})")
        )
    else:
        valid_prefixes = EUDR_COMMODITY_HS_PREFIXES[commodity]
        if not hs_code or not any(hs_code.startswith(p) for p in valid_prefixes):
            findings.append(
                EudrFinding("EUDR-HS-001", "ERROR", -1, f"HS/CN code '{hs_code}' does not match EUDR Annex I prefixes for '{commodity}'")
            )
    if not cutoff_declared:
        findings.append(EudrFinding("EUDR-DEC-001", "ERROR", -1, "Missing mandatory deforestation-free post-2020-12-31 declaration"))
    if not legal_declared:
        findings.append(EudrFinding("EUDR-DEC-002", "ERROR", -1, "Missing mandatory legal production declaration"))

    features = geojson.get("features") if isinstance(geojson, dict) else None
    if geojson.get("type") != "FeatureCollection" or not isinstance(features, list) or not features:
        findings.append(EudrFinding("EUDR-GEO-001", "ERROR", -1, "GeoJSON must be a non-empty RFC 7946 FeatureCollection (WGS84)"))
        features = []

    total_ha = 0.0
    for idx, feat in enumerate(features):
        geom = (feat or {}).get("geometry") or {}
        props = (feat or {}).get("properties") or {}
        gtype = geom.get("type", "")
        coords = geom.get("coordinates")
        declared_area = props.get("area_ha")

        if gtype == "Point":
            if not isinstance(coords, list) or len(coords) < 2:
                findings.append(EudrFinding("EUDR-GEO-002", "ERROR", idx, "Invalid Point coordinates"))
                continue
            lon, lat = float(coords[0]), float(coords[1])
            if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                findings.append(EudrFinding("EUDR-GEO-003", "ERROR", idx, f"WGS84 bounds exceeded: ({lon}, {lat})"))
            if _decimal_places(lon) < 5 or _decimal_places(lat) < 5:
                findings.append(
                    EudrFinding("EUDR-GEO-004", "ERROR", idx, f"TRACES requires high-precision WGS84 coordinates (>=6 decimals, >=5 non-zero in JSON), got ({lon}, {lat})")
                )
            elif _decimal_places(lon) < 6 or _decimal_places(lat) < 6:
                findings.append(
                    EudrFinding("EUDR-GEO-004W", "WARNING", idx, f"Coordinate ({lon}, {lat}) has 5 significant decimals; confirm 6th decimal trailing zero in TRACES export")
                )
            if isinstance(declared_area, (int, float)) and declared_area > 4.0:
                findings.append(
                    EudrFinding("EUDR-AREA-001", "ERROR", idx, f"Plot area {declared_area} ha > 4 ha requires Polygon geometry, not Point")
                )
            if isinstance(declared_area, (int, float)):
                total_ha += float(declared_area)
        elif gtype == "Polygon":
            if not isinstance(coords, list) or not coords or not isinstance(coords[0], list) or len(coords[0]) < 4:
                findings.append(EudrFinding("EUDR-GEO-005", "ERROR", idx, "Polygon outer ring must have >=4 coordinate pairs"))
                continue
            ring = coords[0]
            if ring[0] != ring[-1]:
                findings.append(EudrFinding("EUDR-GEO-006", "ERROR", idx, "Polygon outer ring is not closed (first != last coordinate)"))
            low_prec = 0
            warn_prec = 0
            for pt in ring:
                lon, lat = float(pt[0]), float(pt[1])
                if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                    findings.append(EudrFinding("EUDR-GEO-003", "ERROR", idx, f"WGS84 bounds exceeded in polygon: ({lon}, {lat})"))
                    break
                if _decimal_places(lon) < 5 or _decimal_places(lat) < 5:
                    low_prec += 1
                elif _decimal_places(lon) < 6 or _decimal_places(lat) < 6:
                    warn_prec += 1
            if low_prec > 0:
                findings.append(
                    EudrFinding("EUDR-GEO-004", "ERROR", idx, f"{low_prec} polygon vertex(es) have <5 decimal precision (TRACES requires 6 decimals)")
                )
            elif warn_prec > 0:
                findings.append(
                    EudrFinding("EUDR-GEO-004W", "WARNING", idx, f"{warn_prec} polygon vertex(es) have 5 non-zero decimals in JSON; verify trailing zero formatting for TRACES")
                )
            area_ha = estimate_polygon_area_ha(ring)
            total_ha += area_ha
            if area_ha <= 0:
                findings.append(EudrFinding("EUDR-GEO-007", "ERROR", idx, "Degenerate zero-area polygon"))
        else:
            findings.append(EudrFinding("EUDR-GEO-008", "ERROR", idx, f"Unsupported EUDR geometry type '{gtype}' (expected Point or Polygon)"))

    blocking = sum(1 for f in findings if f.severity == "ERROR")
    warnings = sum(1 for f in findings if f.severity == "WARNING")
    score = max(0, 100 - min(100, blocking * 15 + warnings * 4))

    return EudrValidationResult(
        regulation="Regulation (EU) 2023/1115 (EUDR TRACES DDS Pre-Flight)",
        cutoff_date=EUDR_CUTOFF_DATE,
        sme_deadline=EUDR_SME_DEADLINE,
        operator_eori=operator_eori,
        commodity=commodity,
        hs_code=hs_code,
        features_checked=len(features),
        total_area_ha=round(total_ha, 4),
        blocking_errors=blocking,
        warnings=warnings,
        readiness_score=score,
        compliant=(blocking == 0),
        findings=findings,
    )


def write_eudr_bundle(result: EudrValidationResult, output_dir: Path) -> Dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    json_path = output_dir / "eudr_dds_preflight.json"
    json_path.write_text(json.dumps({"generated_at_utc": generated_at, **asdict(result)}, indent=2), encoding="utf-8")

    md_lines = [
        "# EUDR TRACES Due Diligence Statement (DDS) Pre-Flight Audit",
        "",
        f"- **Generated (UTC):** `{generated_at}`",
        f"- **Operator EORI:** `{result.operator_eori}`",
        f"- **Commodity / HS Code:** `{result.commodity}` / `{result.hs_code}`",
        f"- **Plots Validated:** `{result.features_checked}` (`{result.total_area_ha}` ha)",
        f"- **Readiness Score:** `{result.readiness_score}/100` (`{'PASS' if result.compliant else 'FAIL'}`)",
    ]
    md_path = output_dir / "eudr_dds_audit.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    sha_lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in (json_path, md_path)]
    sha_path = output_dir / "SHA256SUMS.txt"
    sha_path.write_text("\n".join(sha_lines) + "\n", encoding="utf-8")

    return {"json": json_path, "md": md_path, "sha256": sha_path}
