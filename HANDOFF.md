# Handoff

State of the actor and how to re-verify it. Last updated 2026-09-27.

## Status

Signed off on 2026-09-27: working, charging correctly, README accurate against live runs.

- Live build: **0.1.7** (`labrat011/satellite-operator-intelligence`), same code as `main` at `d5ad577`
- GCAT data at sign-off: updated 2026-09-24
- Offline tests: 16 passing (`.venv/bin/python -m pytest -q tests`)

## Baseline at sign-off

Compare a future run against these. They drift as GCAT adds launches.

| Check | Value |
|---|---|
| Payloads / active | 27,852 / 16,156 |
| All active satellites (`{"mode":"satellites","maxItems":0}`) | ~8 s, platform usage ~$0.08 |
| New entrants, default 24 months, `maxItems: 0` | 154 operators |
| Eutelsat SA | 678 active (LEO 652, GEO 16, HEO 8, MEO 2), 713 ever launched |
| SpaceX | 10,676 active |
| Constellation search (Starlink, Kuiper, OneWeb, Guowang, Qianfan) | 5 operators |

## Fixed on 2026-09-27 (build 0.1.6)

- Satellites mode with `includeInactive` crashed: GCAT's `Inf` apogee (escape trajectories) became JSON `Infinity`. Now null.
- Uncertain owner codes (`CASC?`, `NROC?`) appeared as raw names. The `?` is now stripped before lookup.
- Search `Guowang` found nothing (GCAT program is `HWD`). Added an alias.
- README platform usage figures were about 10x too low; corrected from measured runs.

## Known, left as is

- 4 active satellites have orbit `Unknown`, which the orbit filter cannot select.
- A full catalog run with `includeInactive` stops at the default max charge (about 26,400 of 27,852 rows). It stops cleanly and says so; users who want everything must raise their cost limit.
- Data accuracy is GCAT's. Spot-checked against known facts, not audited row by row.

## How to re-verify

Use real runs through the Apify CLI (owner runs are recorded but not billed):

```bash
apify call labrat011/satellite-operator-intelligence --json -i '{"mode":"operators","maxItems":50}'
apify runs info <runId> --json          # status, statusMessage, chargedEventCounts, usageTotalUsd
apify datasets get-items <datasetId>    # the rows
```

Max cost per run (the CLI has no flag for it):

```bash
apify api POST "v2/acts/labrat011~satellite-operator-intelligence/runs?maxTotalChargeUsd=0.05&waitForFinish=120" \
  -d '{"mode":"satellites","maxItems":0}'
```

Expect about 50 rows and "Stopped at your maximum cost per run." `chargedEventCounts` can lag a minute after a run ends; re-read before calling a charge wrong.

What to check on each run: status SUCCEEDED, one `apify-actor-start` event, charged rows equal dataset rows, rows are valid JSON, no names ending in `?`, operator `activeByOrbit` sums to `activeSatellites`, and filters hold (sector, window, orbit, purpose, launch date).

### Test inputs used at sign-off

```json
{
  "op_top50": {"mode": "operators", "maxItems": 50},
  "op_units50": {"mode": "operators", "groupBy": "operator", "maxItems": 50},
  "op_default": {},
  "ne_business12": {"mode": "newEntrants", "sectors": ["business"], "newWithinMonths": 12, "maxItems": 200},
  "ne_default_all": {"mode": "newEntrants", "maxItems": 0},
  "op_radar": {"mode": "operators", "purposes": ["IMG-R"], "maxItems": 0},
  "op_bluecanyon": {"mode": "operators", "manufacturers": ["Blue Canyon"], "groupBy": "operator", "maxItems": 0},
  "op_germany_biz": {"mode": "operators", "countries": ["Germany"], "sectors": ["business"], "maxItems": 0},
  "op_russia_geo": {"mode": "operators", "countries": ["Russia"], "orbits": ["GEO"], "maxItems": 0},
  "op_constellations": {"mode": "operators", "search": ["Starlink", "Kuiper", "OneWeb", "Guowang", "Qianfan"]},
  "op_min100": {"mode": "operators", "minActiveSatellites": 100, "maxItems": 0},
  "op_launched2026": {"mode": "operators", "launchedAfter": "2026-01-01", "maxItems": 0},
  "op_defense_sig": {"mode": "operators", "sectors": ["defense"], "purposes": ["SIG"], "maxItems": 0},
  "sat_oneweb": {"mode": "satellites", "search": ["OneWeb"], "maxItems": 0},
  "sat_ids": {"mode": "satellites", "search": ["25544", "1998-067A", "48042"], "includeInactive": true},
  "sat_telstar_inactive": {"mode": "satellites", "search": ["Vanguard I", "Telstar"], "includeInactive": true, "maxItems": 0},
  "sat_uncertain": {"mode": "satellites", "search": ["China Aerospace Corp", "NRO"], "maxItems": 0},
  "sat_all_active": {"mode": "satellites", "maxItems": 0},
  "sat_all_incl_inactive": {"mode": "satellites", "includeInactive": true, "maxItems": 0},
  "empty_search": {"mode": "operators", "search": ["zzzqqqxx"]},
  "bad_mode": {"mode": "bogus"},
  "bad_country": {"mode": "operators", "countries": ["Atlantis"]},
  "mixed_country": {"mode": "operators", "countries": ["Atlantis", "Japan"], "maxItems": 10},
  "bad_date": {"mode": "satellites", "launchedAfter": "yesterday"}
}
```

Expected: `bad_mode` and `bad_date` are rejected by the input schema before a run starts (no charge); `bad_country` fails with "None of the countries were recognized" (start charge only); `empty_search` succeeds with "No operators matched your filters"; `sat_ids` returns 2 rows (ISS by NORAD and COSPAR is one object).
