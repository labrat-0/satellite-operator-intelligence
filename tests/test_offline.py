"""Offline tests against real GCAT lines. Run: .venv/bin/python -m pytest -q tests"""

import json
from datetime import date
from pathlib import Path

from src.gcat import KEEP, parse_tsv, vague_date
from src.main import clean_config, country_codes, select_rows
from src.model import Orgs, build_satellites, months_ago, orbit_class, satellite_row

FIX = Path(__file__).parent / "fixtures"
TODAY = date(2026, 9, 26)


def load(name, where=None):
    with open(FIX / f"{name}.tsv", encoding="utf-8") as f:
        return parse_tsv(f, KEEP[name], where)


def catalog():
    satcat, updated = load("satcat", ("Type", "P"))
    orgs = Orgs(load("orgs")[0])
    return orgs, build_satellites(satcat, load("psatcat")[0], load("active")[0], orgs), updated


def run(raw):
    cfg, problem = clean_config(raw)
    assert problem is None
    orgs, sats, updated = catalog()
    return select_rows(cfg, orgs, sats, updated, TODAY)


def test_parse_header_update_date_and_placeholders():
    rows, updated = load("orgs")
    assert updated == "2026-09-24"
    spx = next(r for r in rows if r["Code"] == "SPXS")
    assert spx["Parent"] == ""  # GCAT's "-" becomes empty
    assert set(spx) == set(KEEP["orgs"])


def test_vague_dates():
    assert vague_date("1957 Oct  4 1933") == "1957-10-04"
    assert vague_date("2019 Mar") == "2019-03"
    assert vague_date("2015?") == "2015"
    assert vague_date("*") is None and vague_date("") is None


def test_ownership_follows_mergers():
    orgs = Orgs(load("orgs")[0])
    assert orgs.current("ONEWEBN") == "ONEWEBE"
    assert orgs.chain("ONEWEBN") == ["ONEWEBE", "EUTSA"]
    assert orgs.chain("INTELS") == ["SESINTL", "SESSA"]  # Intelsat S.A. now sits under SES S.A.
    assert orgs.current("MAXARI") == "VANTOR"
    assert orgs.chain("KUIP") == ["KUIP", "AMAZ"]
    assert orgs.chain("SPXS") == ["SPXS", "SPX"]


def test_chain_stops_before_a_country():
    orgs = Orgs(load("orgs")[0])
    for code in orgs.by_code:
        assert not any(c in orgs.countries for c in orgs.chain(code)[1:])


def test_orbit_classes():
    assert orbit_class("LLEO/I") == "LEO" and orbit_class("GEO/S") == "GEO"
    assert orbit_class("CLO") == "Other" and orbit_class("") == "Unknown"


def test_operators_by_parent_roll_up_oneweb_into_eutelsat():
    rows, event = run({"mode": "operators"})
    assert event == "operator"
    eut = next(r for r in rows if r["operatorCode"] == "EUTSA")
    assert any("One Web" in u["name"] for u in eut["subsidiaries"])
    assert eut["country"] == "France" and eut["parentCompany"] is None
    assert eut["firstLaunch"] < "1990"  # the Eutelsat IGO era counts as the same company
    counts = [r["activeSatellites"] for r in rows]
    assert counts == sorted(counts, reverse=True)
    assert all(r["source"].startswith("Data from J. McDowell") for r in rows)


def test_operators_by_operator_keep_units_separate():
    rows, _ = run({"mode": "operators", "groupBy": "operator"})
    kuiper = next(r for r in rows if r["operatorCode"] == "KUIP")
    assert kuiper["parentCompany"] == "Amazon.com Inc"


def test_satellite_rows_show_owner_change():
    rows, event = run({"mode": "satellites", "search": ["oneweb"], "includeInactive": True})
    assert event == "satellite" and rows
    old = [r for r in rows if r["ownerChanged"]]
    assert old and all(r["parentCompany"] == "Eutelsat SA" for r in old)
    dates = [r["launchDate"] or "" for r in rows]
    assert dates == sorted(dates, reverse=True)


def test_new_entrants_are_recent_first_launches():
    rows, _ = run({"mode": "newEntrants", "newWithinMonths": 6})
    cutoff = months_ago(TODAY, 6)
    assert rows and all(r["firstLaunch"] >= cutoff for r in rows)
    assert any("Anduril" in r["name"] for r in rows)
    assert not any(r["operatorCode"] in ("SPX", "EUTSA") for r in rows)


def test_country_names_and_codes():
    orgs = Orgs(load("orgs")[0])
    codes, unknown = country_codes(["Germany", "usa", "F", "Russia", "Atlantis"], orgs)
    assert {"D", "US", "F", "RU", "SU"} <= codes and unknown == ["Atlantis"]


def test_filters_orbit_and_country():
    rows, _ = run({"mode": "satellites", "orbits": ["GEO"], "includeInactive": True})
    assert rows and all(r["orbit"] == "GEO" for r in rows)
    rows, _ = run({"mode": "operators", "countries": ["France"]})
    assert rows and all(r["countryCode"] == "F" for r in rows)


def test_bad_mode_is_rejected():
    _, problem = clean_config({"mode": "planets"})
    assert problem


def test_sector_filter_uses_the_operator_in_operator_modes():
    rows, _ = run({"mode": "operators", "sectors": ["business"]})
    assert rows and all(r["sector"] == "business" for r in rows)
    rows, _ = run({"mode": "operators", "sectors": ["defense"]})
    assert all(r["sector"] == "defense" for r in rows)


def _sat(**kw):
    row = {"JCAT": "S99999", "Type": "P", "Name": "Test", "Owner": "SPX", "Manufacturer": "SPX"}
    return {**row, **kw}


def test_infinite_apogee_becomes_null_and_rows_are_valid_json():
    orgs = Orgs(load("orgs")[0])
    [s] = build_satellites([_sat(Apogee="Inf", Perigee="200")], [], [], orgs)
    row = satellite_row(s, orgs, None)
    assert row["apogeeKm"] is None and row["perigeeKm"] == 200.0
    json.dumps(row, allow_nan=False)


def test_uncertain_owner_code_resolves_to_the_org():
    orgs = Orgs(load("orgs")[0])
    [s] = build_satellites([_sat(Owner="TSSKB?/SPX?", Manufacturer="SPX?")], [], [], orgs)
    assert s["owner"] == "TSSKB" and s["coOwners"] == ["SPX"] and s["manufacturer"] == "SPX"
    assert "?" not in satellite_row(s, orgs, None)["operator"]


def test_search_aliases_find_guowang():
    cfg, _ = clean_config({"search": ["Guowang"]})
    assert cfg["search"] == ["guowang", "hwd"]
