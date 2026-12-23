"""Tests for Hillmere EU Battery Passport & EUDR Zero-Egress Gate."""
from __future__ import annotations

import json
from pathlib import Path

from passport_gate.battery import validate_battery_passport
from passport_gate.cli import main as cli_main
from passport_gate.eudr import validate_eudr_dds


def _valid_battery() -> dict:
    return {
        "battery_unique_id": "BAT-2027-EU-000192",
        "gs1_digital_link_uri": "https://id.hillmerehouse.com/01/09506000134352/21/BAT2027000192",
        "battery_category": "INDUSTRIAL_GT_2KWH",
        "manufacturer_name": "Meridian Energy Systems Pte Ltd",
        "manufacturer_eori": "DE1234567890123",
        "manufacturing_place_country": "SG",
        "manufacturing_date": "2026-11-15",
        "battery_mass_kg": 48.5,
        "chemistry": "LFP",
        "rated_capacity_ah": 100.0,
        "nominal_voltage_v": 51.2,
        "rated_energy_kwh": 5.12,
        "expected_lifetime_cycles": 6000,
        "carbon_footprint_kg_co2e_per_kwh": 64.2,
        "carbon_footprint_performance_class": "B",
        "recycled_content_cobalt_pct": 18.0,
        "recycled_content_lead_pct": 90.0,
        "recycled_content_lithium_pct": 8.5,
        "recycled_content_nickel_pct": 10.0,
        "eu_declaration_of_conformity_ref": "DOC-2026-LFP-5KWH-V1",
        "separate_collection_symbol_present": True,
        "cell_chemistry_detailed_composition": "LiFePO4 cathode 92%, graphite anode",
        "dismantling_manual_ref": "MAN-DISMANTLE-5KWH-REV3",
        "spare_parts_sources": "eu-spares@example.com",
        "safety_extinguishing_agent": "Class D / F-500 encapsulator",
        "supply_chain_due_diligence_report_ref": "OECD-DD-2026-AUDITED",
        "test_reports_conformity_ref": "TUV-UN383-IEC62619-2026",
        "bms_state_of_health_protocol": "CAN-BUS ISO-15765-2",
    }


def _valid_eudr() -> dict:
    return {
        "operator_eori": "NL9876543210",
        "commodity": "coffee",
        "hs_code": "090111",
        "deforestation_free_after_2020_12_31": True,
        "legally_produced_country_of_production": True,
        "geojson": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"plot_id": "PLOT-01"},
                    "geometry": {
                        "type": "Polygon",
                        "coordinates": [
                            [
                                [106.827153, -6.175110],
                                [106.830153, -6.175110],
                                [106.830153, -6.178110],
                                [106.827153, -6.178110],
                                [106.827153, -6.175110],
                            ]
                        ],
                    },
                }
            ],
        },
    }


def test_battery_passport_valid_and_partitioned(tmp_path: Path) -> None:
    inp = tmp_path / "battery.json"
    out = tmp_path / "out"
    inp.write_text(json.dumps(_valid_battery()), encoding="utf-8")
    rc = cli_main(["--mode", "battery", "--input", str(inp), "--output-dir", str(out)])
    assert rc == 0
    pub = json.loads((out / "public_battery_passport.json").read_text(encoding="utf-8"))
    rst = json.loads((out / "restricted_notified_body_passport.json").read_text(encoding="utf-8"))
    assert "dismantling_manual_ref" not in pub
    assert rst["dismantling_manual_ref"] == "MAN-DISMANTLE-5KWH-REV3"
    assert (out / "SHA256SUMS.txt").exists()


def test_battery_passport_blocks_bad_gs1_qr() -> None:
    rec = _valid_battery()
    rec["gs1_digital_link_uri"] = "http://invalid-qr/battery/1"
    res = validate_battery_passport(rec)
    assert res.compliant is False
    assert any(f.rule_id == "BATT-QR-001" for f in res.findings)


def test_eudr_valid_polygon_and_cli(tmp_path: Path) -> None:
    inp = tmp_path / "eudr.json"
    out = tmp_path / "out"
    inp.write_text(json.dumps(_valid_eudr()), encoding="utf-8")
    rc = cli_main(["--mode", "eudr", "--input", str(inp), "--output-dir", str(out)])
    assert rc == 0
    rpt = json.loads((out / "eudr_dds_preflight.json").read_text(encoding="utf-8"))
    assert rpt["compliant"] is True
    assert rpt["total_area_ha"] > 5.0


def test_eudr_blocks_point_over_4_hectares_and_low_precision() -> None:
    payload = _valid_eudr()
    payload["geojson"]["features"] = [
        {
            "type": "Feature",
            "properties": {"area_ha": 6.5},
            "geometry": {"type": "Point", "coordinates": [106.82, -6.17]},
        }
    ]
    res = validate_eudr_dds(payload)
    assert res.compliant is False
    rules = {f.rule_id for f in res.findings}
    assert "EUDR-GEO-004" in rules
    assert "EUDR-AREA-001" in rules
