"""Download and parse GCAT (General Catalog of Artificial Space Objects) TSV files.

GCAT is compiled by Jonathan McDowell and released under CC-BY-4.0:
https://planet4589.org/space/gcat
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import httpx

BASE = "https://planet4589.org/space/gcat/tsv"
FILES = {
    "satcat": f"{BASE}/cat/satcat.tsv",
    "psatcat": f"{BASE}/cat/psatcat.tsv",
    "active": f"{BASE}/derived/active.tsv",
    "orgs": f"{BASE}/tables/orgs.tsv",
}
ATTRIBUTION = "Data from J. McDowell, planet4589.org (GCAT, CC-BY-4.0)"
USER_AGENT = "satellite-operator-intelligence (Apify actor; credits GCAT per CC-BY-4.0)"

# Only these columns are kept, so a 19 MB file stays small in memory.
KEEP = {
    "satcat": ["JCAT", "Satcat", "Piece", "Type", "Name", "LDate", "Status", "Owner", "State",
               "Manufacturer", "Bus", "Mass", "ODate", "Perigee", "Apogee", "Inc", "OpOrbit", "DDate"],
    "psatcat": ["JCAT", "Program", "Class", "Category", "TOp", "Mvr"],
    "active": ["JCAT"],
    "orgs": ["Code", "UCode", "StateCode", "Type", "Class", "TStart", "TStop", "ShortName", "Name",
             "Location", "Parent", "ShortEName", "EName", "UName"],
}
MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}
UPDATED_RE = re.compile(r"#\s*Updated\s+(\d{4})\s+(\w{3})\s+(\d{1,2})")


class TsvParser:
    """Incremental GCAT TSV parser, fed one line at a time so large files never sit in memory whole.

    `where` = (column, prefix) keeps only rows whose column starts with prefix.
    Empty values and GCAT's "-" placeholder both become "".
    """

    def __init__(self, keep: list[str] | None = None, where: tuple[str, str] | None = None) -> None:
        self.keep, self.where = keep, where
        self.header: list[str] | None = None
        self.idx: list[tuple[str, int]] = []
        self.wcol = -1
        self.rows: list[dict[str, str]] = []
        self.updated: str | None = None

    def feed(self, line: str) -> None:
        line = line.rstrip("\r\n")
        if not line:
            return
        if self.header is None and line.startswith("#") and not line.startswith("# "):
            self.header = [h.strip() for h in line[1:].split("\t")]
            self.idx = [(n, self.header.index(n)) for n in (self.keep or self.header) if n in self.header]
            if self.where:
                self.wcol = self.header.index(self.where[0])
            return
        if line.startswith("#"):
            m = UPDATED_RE.match(line)
            if m and not self.updated:
                self.updated = f"{m.group(1)}-{MONTHS.get(m.group(2), 1):02d}-{int(m.group(3)):02d}"
            return
        if self.header is None:
            return
        cells = line.split("\t")
        if self.where and not (len(cells) > self.wcol and cells[self.wcol].strip().startswith(self.where[1])):
            return
        row = {}
        for name, i in self.idx:
            v = cells[i].strip() if i < len(cells) else ""
            row[name] = "" if v == "-" else v
        self.rows.append(row)


def parse_tsv(lines: Iterable[str], keep: list[str] | None = None,
              where: tuple[str, str] | None = None) -> tuple[list[dict[str, str]], str | None]:
    """Parse GCAT TSV lines. Returns (rows, updated date as YYYY-MM-DD)."""
    p = TsvParser(keep, where)
    for line in lines:
        p.feed(line)
    return p.rows, p.updated


def vague_date(v: str) -> str | None:
    """GCAT 'vague date' ('2019 Mar  4 1933', '2019 Mar', '2015?') to ISO 'YYYY-MM-DD' / 'YYYY-MM' / 'YYYY'."""
    if not v or v.startswith("*"):
        return None
    parts = v.replace("?", " ").split()
    if not parts or not parts[0][:4].isdigit():
        return None
    out = parts[0][:4]
    if len(parts) > 1 and parts[1][:3] in MONTHS:
        out += f"-{MONTHS[parts[1][:3]]:02d}"
        if len(parts) > 2 and parts[2].isdigit():
            out += f"-{int(parts[2]):02d}"
    return out


async def fetch(client: httpx.AsyncClient, name: str) -> tuple[list[dict[str, str]], str | None]:
    p = TsvParser(KEEP[name], ("Type", "P") if name == "satcat" else None)
    async with client.stream("GET", FILES[name]) as resp:
        resp.raise_for_status()
        async for line in resp.aiter_lines():
            p.feed(line)
    return p.rows, p.updated
