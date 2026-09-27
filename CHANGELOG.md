# Changelog

## 0.1 (update)

- Satellites mode no longer fails when inactive deep-space probes are included: an escape-trajectory apogee is now null instead of Infinity.
- Satellites that GCAT attributes with an uncertain owner (marked `?`) now resolve to that organization instead of showing a raw code such as `CASC?`.
- Search for `Guowang` or `Hulianwang` finds China's Guowang constellation (GCAT program `HWD`).

## 0.1

First release: operators and fleets by parent company or operating unit, new entrants (first launch within N months), satellites with full ownership chain; ownership follows mergers through GCAT organization versions; filters for country, sector, purpose, orbit, manufacturer and launch date.
