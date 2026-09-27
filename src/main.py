"""Satellite Operator Intelligence: Apify Actor entry point."""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import httpx
from apify import Actor

from .gcat import USER_AGENT, fetch
from .model import CLASSES, Orgs, build_satellites, months_ago, operator_rows, satellite_row

# Must match the Console monetization events exactly.
OPERATOR_EVENT = "operator"
SATELLITE_EVENT = "satellite"
MODES = ("operators", "newEntrants", "satellites")
SECTORS = {v: k for k, v in CLASSES.items()}
ORBITS = ("LEO", "MEO", "GEO", "HEO", "Other")
COUNTRY_ALIASES = {"usa": "US", "united states": "US", "america": "US", "uk": "UK", "britain": "UK",
                   "united kingdom": "UK", "england": "UK", "china": "CN", "russia": "RU"}
# Soviet-era satellites carry the SU country code; a Russia filter should include them.
COUNTRY_EXTRA = {"RU": {"SU"}}
# Common names GCAT files under another program name (China's Guowang is program "HWD").
SEARCH_ALIASES = {"guowang": ["hwd"], "hulianwang": ["hwd"]}
BATCH = 500


def _strings(v: Any) -> list[str]:
    if isinstance(v, str):
        v = [v]
    return [s.strip() for s in v or [] if isinstance(s, str) and s.strip()]


def _int(v: Any, default: int) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError):
        return default


def search_terms(raw: list[str]) -> list[str]:
    terms = [s.lower() for s in raw]
    return terms + [a for t in terms for a in SEARCH_ALIASES.get(t, []) if a not in terms]


def clean_config(raw: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    mode = raw.get("mode") or "operators"
    launched_after = (raw.get("launchedAfter") or "").strip()[:10] or None
    cfg = {
        "mode": mode,
        "group_by": "operator" if raw.get("groupBy") == "operator" else "parent",
        "search": search_terms(_strings(raw.get("search"))),
        "countries": _strings(raw.get("countries")),
        "sectors": {SECTORS[s] for s in _strings(raw.get("sectors")) if s in SECTORS},
        "purposes": set(_strings(raw.get("purposes"))),
        "orbits": {o for o in _strings(raw.get("orbits")) if o in ORBITS},
        "manufacturers": [s.lower() for s in _strings(raw.get("manufacturers"))],
        "new_months": _int(raw.get("newWithinMonths"), 24) or 24,
        "include_inactive": raw.get("includeInactive") is True,
        "launched_after": launched_after,
        "min_active": _int(raw.get("minActiveSatellites"), 1),
        "max_items": _int(raw.get("maxItems"), 100),
    }
    if mode not in MODES:
        return cfg, f"Mode must be one of: {', '.join(MODES)}."
    if launched_after and not (len(launched_after) >= 4 and launched_after[:4].isdigit()):
        return cfg, "Launched after must look like 2025-01-01."
    return cfg, None


def country_codes(wanted: list[str], orgs: Orgs) -> tuple[set[str], list[str]]:
    """Map names or codes ('Germany', 'D', 'usa') to GCAT state codes. Returns (codes, unknown)."""
    lookup: dict[str, str] = {}
    for code, o in orgs.countries.items():
        for k in (code, o.get("ShortName"), o.get("ShortEName"), o.get("EName"), o.get("Name")):
            if k:
                lookup.setdefault(k.lower(), code)
    lookup.update(COUNTRY_ALIASES)
    codes, unknown = set(), []
    for w in wanted:
        c = lookup.get(w.lower()) or (w.upper() if w.upper() in orgs.countries else None)
        if c:
            codes.add(c)
            codes |= COUNTRY_EXTRA.get(c, set())
        else:
            unknown.append(w)
    return codes, unknown


def keep_satellite(s: dict[str, Any], cfg: dict[str, Any], orgs: Orgs, codes: set[str]) -> bool:
    if cfg["sectors"] and not (set(s["class"]) & cfg["sectors"]):
        return False
    if cfg["purposes"] and not (set(s["categories"]) & cfg["purposes"]):
        return False
    if cfg["orbits"] and s["orbit"] not in cfg["orbits"]:
        return False
    if cfg["launched_after"] and (s["launch"] or "") < cfg["launched_after"]:
        return False
    if codes:
        states = {(orgs.info(c) or {}).get("countryCode") for c in s["chain"][:1] + s["chain"][-1:]}
        if not states & codes:
            return False
    if cfg["manufacturers"]:
        m = orgs.info(s["manufacturer"]) or {}
        hay = f"{m.get('name', '')} {m.get('shortName', '')} {s['manufacturer']}".lower()
        if not any(q in hay for q in cfg["manufacturers"]):
            return False
    return True


def satellite_matches(s: dict[str, Any], terms: list[str], orgs: Orgs) -> bool:
    names = [s["name"], s["program"], s["norad"], s["cospar"]]
    for c in [s["owner"], *s["chain"]]:
        o = orgs.info(c) or {}
        names += [c, o.get("name") or "", o.get("shortName") or "", o.get("localName") or ""]
    hay = " | ".join(names).lower()
    return any(t in hay for t in terms)


def operator_matches(row: dict[str, Any], terms: list[str]) -> bool:
    names = [row["name"], row["shortName"], row.get("localName") or "", row["operatorCode"],
             *(u["name"] for u in row["subsidiaries"]), *(p["name"] for p in row["topPrograms"])]
    hay = " | ".join(names).lower()
    return any(t in hay for t in terms)


async def load_catalog() -> tuple[Orgs, list[dict[str, Any]], str | None]:
    async with httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=120, follow_redirects=True) as client:
        (satcat, updated), (psatcat, _), (active, _), (org_rows, _) = await asyncio.gather(
            fetch(client, "satcat"), fetch(client, "psatcat"), fetch(client, "active"), fetch(client, "orgs"))
    orgs = Orgs(org_rows)
    return orgs, build_satellites(satcat, psatcat, active, orgs), updated


def select_rows(cfg: dict[str, Any], orgs: Orgs, sats: list[dict[str, Any]], updated: str | None,
                today: date) -> tuple[list[dict[str, Any]], str]:
    """Rows to output (already sorted) and the event they are charged as."""
    codes, _ = country_codes(cfg["countries"], orgs)
    operator_mode = cfg["mode"] != "satellites"
    # In operator modes the sector filter applies to the operator itself, not to each satellite:
    # a city government flying a commercially built cubesat is still not a business.
    sat_cfg = {**cfg, "sectors": set()} if operator_mode else cfg
    picked = [s for s in sats if keep_satellite(s, sat_cfg, orgs, codes)]

    if cfg["mode"] == "satellites":
        if not cfg["include_inactive"]:
            picked = [s for s in picked if s["active"]]
        if cfg["search"]:
            picked = [s for s in picked if satellite_matches(s, cfg["search"], orgs)]
        picked.sort(key=lambda s: s["launch"] or "", reverse=True)
        return [satellite_row(s, orgs, updated) for s in picked], SATELLITE_EVENT

    fleet = [s for s in picked if s["active"]]
    rows = operator_rows(fleet, sats, orgs, cfg["group_by"], today, updated)
    rows = [r for r in rows if r["activeSatellites"] >= max(1, cfg["min_active"])]
    if cfg["sectors"]:
        wanted = {CLASSES[c] for c in cfg["sectors"]}
        rows = [r for r in rows if r["sector"] in wanted]
    if cfg["search"]:
        rows = [r for r in rows if operator_matches(r, cfg["search"])]
    if cfg["mode"] == "newEntrants":
        cutoff = months_ago(today, cfg["new_months"])
        rows = [r for r in rows if (r["firstLaunch"] or "") >= cutoff]
        rows.sort(key=lambda r: (r["firstLaunch"] or "", r["activeSatellites"]), reverse=True)
    else:
        rows.sort(key=lambda r: (r["activeSatellites"], r["latestLaunch"] or ""), reverse=True)
    return rows, OPERATOR_EVENT


async def main() -> None:
    async with Actor:
        raw = await Actor.get_input() or {}
        cfg, problem = clean_config(raw)
        if problem:
            await Actor.fail(status_message=problem)
            return

        Actor.log.info("Downloading GCAT (satellite catalog and organizations)...")
        orgs, sats, updated = await load_catalog()
        Actor.log.info(f"GCAT data updated {updated}: {len(sats)} payloads, {sum(s['active'] for s in sats)} active.")
        _, unknown = country_codes(cfg["countries"], orgs)
        if unknown:
            Actor.log.warning(f"Unknown countries ignored: {', '.join(unknown)}. Use names like Germany or codes like D.")
            if len(unknown) == len(cfg["countries"]):
                await Actor.fail(status_message=f"None of the countries were recognized: {', '.join(unknown)}.")
                return

        rows, event = select_rows(cfg, orgs, sats, updated, date.today())
        if cfg["max_items"]:
            rows = rows[: cfg["max_items"]]

        saved, stopped = 0, ""
        for i in range(0, len(rows), BATCH):
            chunk = rows[i:i + BATCH]
            # push_data saves only the rows that fit under the user's max charge and charges each one.
            result = await Actor.push_data(chunk, charged_event_name=event)
            if result.event_charge_limit_reached:
                saved += result.charged_count
                if saved < len(rows):
                    stopped = " Stopped at your maximum cost per run."
                break
            saved += len(chunk)

        noun = "satellites" if event == SATELLITE_EVENT else "operators"
        summary = f"Saved {saved} {noun} (GCAT data updated {updated}).{stopped}"
        if not rows:
            summary = f"No {noun} matched your filters (GCAT data updated {updated})."
        Actor.log.info(summary)
        await Actor.set_status_message(summary, is_terminal=True)
