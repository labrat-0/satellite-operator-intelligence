"""Ownership resolution, satellite records and operator rollups built from GCAT rows."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date
from typing import Any

from .gcat import ATTRIBUTION, vague_date

CLASSES = {"A": "academic", "B": "business", "C": "civil", "D": "defense"}
CATEGORIES = {
    "AST": "Astronomy", "BIO": "Life sciences", "CAL": "Calibration", "COM": "Communications",
    "EDU": "Education", "EOSCI": "Earth science", "EW": "Missile early warning", "GEOD": "Geodesy",
    "IMG": "Imaging (optical)", "IMG-R": "Imaging (radar)", "INF": "Infrastructure",
    "MET": "Meteorology", "MET-RO": "Meteorology (radio occultation)", "MGRAV": "Microgravity",
    "MISC": "Miscellaneous", "NAV": "Navigation", "PLAN": "Deep space", "SCI": "Science",
    "SIG": "Signals intelligence", "SS": "Human spaceflight", "TARG": "Target", "TECH": "Technology demo",
    "WEAPON": "Weapon",
}
ORBITS = {"LLEO": "LEO", "LEO": "LEO", "MEO": "MEO", "GEO": "GEO", "GTO": "HEO", "HEO": "HEO",
          "EEO": "HEO", "VHEO": "HEO"}

# GCAT leaves a few operating units without a parent link. Only links that are plainly true.
PARENT_FIXES = {"SPXS": "SPX", "SPXT": "SPX", "SPIREG": "SPIRE", "SPIREL": "SPIRE"}


def _name(o: dict[str, str]) -> str:
    return o.get("EName") or o.get("Name") or o.get("Code", "")


def _short(o: dict[str, str]) -> str:
    return o.get("ShortEName") or o.get("ShortName") or _name(o)


def _start_key(o: dict[str, str]) -> str:
    return vague_date(o.get("TStart", "")) or ""


class Orgs:
    """GCAT organizations, with time-versioned codes resolved to today's entity.

    GCAT gives a company a new code when it is renamed, sold or restructured, and links the
    versions with a shared UCode. The version with no stop date is the one that exists today.
    """

    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.by_code = {r["Code"]: r for r in rows}
        self.versions: dict[str, list[dict[str, str]]] = defaultdict(list)
        for r in rows:
            self.versions[r.get("UCode") or r["Code"]].append(r)
        self.countries = {r["Code"]: r for r in rows if r.get("Type", "").startswith("CY")}
        self._current: dict[str, str] = {}
        self._chain: dict[str, list[str]] = {}

    def current(self, code: str) -> str:
        """Code of the entity that carries `code` on today (itself if it still exists or has no successor)."""
        if code in self._current:
            return self._current[code]
        o = self.by_code.get(code)
        out = code
        if o and o.get("TStop"):
            live = [v for v in self.versions.get(o.get("UCode") or code, []) if not v.get("TStop")]
            if live:
                same = [v for v in live if v.get("StateCode") == o.get("StateCode")]
                out = max(same or live, key=_start_key)["Code"]
        self._current[code] = out
        return out

    def parent(self, code: str) -> str | None:
        o = self.by_code.get(code)
        p = PARENT_FIXES.get(code) or (o.get("Parent") if o else None)
        if not p or p not in self.by_code or p in self.countries:
            return None  # a government body's parent is its country, which is already in `country`
        return self.current(p)

    def chain(self, code: str) -> list[str]:
        """[current operator, its parent, ..., ultimate parent], all resolved to today's entities."""
        if code in self._chain:
            return self._chain[code]
        out: list[str] = []
        c: str | None = self.current(code)
        while c and c not in out:
            out.append(c)
            c = self.parent(c)
        self._chain[code] = out
        return out

    def info(self, code: str | None) -> dict[str, Any] | None:
        if not code:
            return None
        o = self.by_code.get(code)
        if not o:
            return {"code": code, "name": code, "shortName": code, "country": None, "countryCode": None}
        cy = o.get("StateCode") or ""
        local = o.get("UName") or ""
        return {
            "code": code,
            "name": _name(o),
            "shortName": _short(o),
            "localName": local if local and local != _name(o) else None,
            "country": self.country_name(cy),
            "countryCode": cy or None,
        }

    def country_name(self, code: str) -> str | None:
        c = self.countries.get(code)
        return (c.get("ShortEName") or c.get("EName") or c.get("Name")) if c else (code or None)

    def headquarters(self, code: str) -> str | None:
        loc = (self.by_code.get(code) or {}).get("Location") or ""
        return ", ".join(p.strip() for p in loc.split(":") if p.strip()) or None

    def org_class(self, code: str) -> str | None:
        return CLASSES.get((self.by_code.get(code) or {}).get("Class", ""))


def orbit_class(op_orbit: str) -> str:
    head = (op_orbit or "").split("/")[0].strip()
    if not head:
        return "Unknown"
    return ORBITS.get(head, "Other")


def categories(raw: str) -> list[str]:
    out = []
    for part in (raw or "").split("/"):
        code = part.strip().rstrip("?*")
        if code:
            out.append(code)
    return out


def _num(v: str) -> float | None:
    """GCAT number, or None. Escape trajectories have apogee "Inf", which JSON cannot carry."""
    try:
        f = float(v.rstrip("?"))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _codes(v: str) -> list[str]:
    """Org codes from a GCAT "A/B" field. A trailing "?" marks an uncertain attribution, not a different code."""
    return [c for c in (p.strip().rstrip("?") for p in (v or "").split("/")) if c]


def build_satellites(satcat: list[dict[str, str]], psatcat: list[dict[str, str]],
                     active: list[dict[str, str]], orgs: Orgs) -> list[dict[str, Any]]:
    """One internal record per payload, ownership resolved. Not yet the output shape."""
    extra = {r["JCAT"]: r for r in psatcat}
    live = {r["JCAT"] for r in active}
    sats = []
    for s in satcat:
        if not s.get("Type", "").startswith("P"):
            continue
        p = extra.get(s["JCAT"], {})
        owners = _codes(s.get("Owner", ""))
        owner = owners[0] if owners else ""
        chain = orgs.chain(owner) if owner else []
        manu = (_codes(s.get("Manufacturer", "")) or [""])[0]
        sats.append({
            "jcat": s["JCAT"],
            "norad": s.get("Satcat") or "",
            "cospar": s.get("Piece") or "",
            "name": s.get("Name") or "",
            "launch": vague_date(s.get("LDate", "")),
            "status": s.get("Status") or "",
            "active": s["JCAT"] in live,
            "owner": owner,
            "coOwners": owners[1:],
            "operator": chain[0] if chain else owner,
            "chain": chain,
            "manufacturer": manu,
            "bus": s.get("Bus") or "",
            "mass": _num(s.get("Mass", "")),
            "orbitEpoch": vague_date(s.get("ODate", "")),
            "perigee": _num(s.get("Perigee", "")),
            "apogee": _num(s.get("Apogee", "")),
            "inc": _num(s.get("Inc", "")),
            "opOrbit": s.get("OpOrbit") or "",
            "orbit": orbit_class(s.get("OpOrbit", "")),
            "class": p.get("Class") or "",
            "categories": categories(p.get("Category", "")),
            "program": p.get("Program") or "",
            "maneuverable": (p.get("Mvr") or "").startswith("M"),
            "endOps": vague_date(p.get("TOp", "")),
        })
    return sats


def satellite_row(s: dict[str, Any], orgs: Orgs, updated: str | None) -> dict[str, Any]:
    op = orgs.info(s["operator"])
    top = orgs.info(s["chain"][-1]) if s["chain"] else op
    norad = s["norad"]
    return {
        "type": "satellite",
        "name": s["name"],
        "noradId": int(norad) if norad.isdigit() else None,
        "cosparId": s["cospar"],
        "launchDate": s["launch"],
        "active": s["active"],
        "operator": op["name"] if op else None,
        "operatorCountry": op["country"] if op else None,
        "parentCompany": top["name"] if top else None,
        "parentCountry": top["country"] if top else None,
        "ownerAtLaunch": (orgs.info(s["owner"]) or {}).get("name"),
        "ownerChanged": bool(s["owner"]) and orgs.current(s["owner"]) != s["owner"],
        "ownershipChain": [orgs.info(c)["name"] for c in s["chain"]],
        "coOwners": [orgs.info(c)["name"] for c in s["coOwners"]],
        "manufacturer": (orgs.info(s["manufacturer"]) or {}).get("name"),
        "manufacturerCountry": (orgs.info(s["manufacturer"]) or {}).get("country"),
        "bus": s["bus"] or None,
        "program": s["program"] or None,
        "sector": CLASSES.get(s["class"][:1]) if s["class"] else None,
        "purpose": [CATEGORIES.get(c, c) for c in s["categories"]],
        "orbit": s["orbit"],
        "orbitDetail": s["opOrbit"] or None,
        "orbitEpoch": s["orbitEpoch"],
        "perigeeKm": s["perigee"],
        "apogeeKm": s["apogee"],
        "inclinationDeg": s["inc"],
        "launchMassKg": s["mass"],
        "maneuverable": s["maneuverable"],
        "endOfOperations": s["endOps"],
        "dataUpdated": updated,
        "source": ATTRIBUTION,
    }


def group_key(s: dict[str, Any], group_by: str) -> str:
    if not s["chain"]:
        return s["owner"]
    return s["chain"][-1] if group_by == "parent" else s["chain"][0]


def _top(counter: Counter, n: int = 5) -> list[dict[str, Any]]:
    return [{"name": k, "count": v} for k, v in counter.most_common(n) if k]


def months_ago(today: date, months: int) -> str:
    y, m = today.year, today.month - months
    while m <= 0:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}-{min(today.day, 28):02d}"


def operator_rows(fleet: list[dict[str, Any]], history: list[dict[str, Any]], orgs: Orgs,
                  group_by: str, today: date, updated: str | None) -> list[dict[str, Any]]:
    """Roll satellites up to one row per operator (or parent company).

    `fleet`: the active satellites that passed the user's filters; they set the counts.
    `history`: every payload ever, unfiltered; it sets first launch and lifetime totals.
    """
    year_ago = months_ago(today, 12)
    life: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in history:
        if s["owner"]:
            life[group_key(s, group_by)].append(s)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in fleet:
        if s["owner"]:
            groups[group_key(s, group_by)].append(s)

    rows = []
    for key, sats in groups.items():
        info = orgs.info(key) or {"name": key, "shortName": key, "country": None, "countryCode": None}
        past = life.get(key, sats)
        launches = sorted(d for d in (s["launch"] for s in past) if d)
        chain = orgs.chain(key)
        parent = orgs.info(chain[-1]) if len(chain) > 1 else None
        units = Counter(orgs.info(s["operator"])["name"] for s in sats if s["operator"] != key)
        sector = Counter(CLASSES.get(s["class"][:1]) for s in sats if s["class"]).most_common(1)
        rows.append({
            "type": "operator",
            "name": info["name"],
            "shortName": info["shortName"],
            "localName": info.get("localName"),
            "country": info["country"],
            "countryCode": info["countryCode"],
            "headquarters": orgs.headquarters(key),
            "sector": orgs.org_class(key) or (sector[0][0] if sector else None),
            "parentCompany": parent["name"] if parent else None,
            "parentCountry": parent["country"] if parent else None,
            "subsidiaries": _top(units, 20),
            "activeSatellites": len(sats),
            "activeByOrbit": dict(Counter(s["orbit"] for s in sats).most_common()),
            "activeByPurpose": dict(Counter(CATEGORIES.get(c, c) for s in sats for c in s["categories"]).most_common()),
            "topPrograms": _top(Counter(s["program"] for s in sats)),
            "topManufacturers": _top(Counter((orgs.info(s["manufacturer"]) or {}).get("name") for s in sats)),
            "satellitesEverLaunched": len(past),
            "launchedLast12Months": sum(1 for d in launches if d >= year_ago),
            "firstLaunch": launches[0] if launches else None,
            "latestLaunch": launches[-1] if launches else None,
            "operatorCode": key,
            "dataUpdated": updated,
            "source": ATTRIBUTION,
        })
    return rows
