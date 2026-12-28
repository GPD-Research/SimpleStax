"""Built-in offline declination catalogue of the top 50+ Messier astrophotography targets.

Coordinates are J2000 right ascension and declination in decimal degrees. Lookups are
case-insensitive and accept ``M42``, ``M 42``, ``M042``, ``Messier 42``, or common names
like ``Orion Nebula`` and ``Andromeda``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class CatalogEntry:
    messier: str
    common_name: str
    ra_deg: float
    dec_deg: float
    aliases: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        return f"{self.messier} ({self.common_name})" if self.common_name else self.messier


# Top 53 most-imaged Messier astrophotography targets (J2000 RA/Dec in degrees).
MESSIER_TOP: tuple[CatalogEntry, ...] = (
    CatalogEntry("M 1", "Crab Nebula", 83.6331, +22.0145, ("crab",)),
    CatalogEntry("M 3", "Globular Cluster", 205.5484, +28.3773),
    CatalogEntry("M 4", "Spider Globular", 245.8968, -26.5257),
    CatalogEntry("M 5", "Rose Cluster", 229.6384, +2.0810),
    CatalogEntry("M 6", "Butterfly Cluster", 265.0833, -32.2167, ("butterfly",)),
    CatalogEntry("M 7", "Ptolemy Cluster", 268.4667, -34.7933, ("ptolemy",)),
    CatalogEntry("M 8", "Lagoon Nebula", 270.9042, -24.3867, ("lagoon",)),
    CatalogEntry("M 10", "Globular Cluster", 254.2877, -4.1003),
    CatalogEntry("M 11", "Wild Duck Cluster", 282.7708, -6.2700, ("wild duck",)),
    CatalogEntry("M 12", "Gumball Globular", 251.8091, -1.9485),
    CatalogEntry("M 13", "Hercules Cluster", 250.4235, +36.4613, ("hercules", "great cluster")),
    CatalogEntry("M 15", "Great Pegasus Cluster", 322.4930, +12.1670),
    CatalogEntry("M 16", "Eagle Nebula", 274.7000, -13.8067, ("eagle", "pillars of creation")),
    CatalogEntry("M 17", "Omega Nebula", 275.1958, -16.1767, ("omega", "swan nebula", "swan")),
    CatalogEntry("M 20", "Trifid Nebula", 270.6750, -22.9717, ("trifid",)),
    CatalogEntry("M 22", "Sagittarius Cluster", 279.0998, -23.9047),
    CatalogEntry("M 24", "Sagittarius Star Cloud", 274.2000, -18.5500),
    CatalogEntry("M 27", "Dumbbell Nebula", 299.9015, +22.7212, ("dumbbell",)),
    CatalogEntry("M 31", "Andromeda Galaxy", 10.6847, +41.2687, ("andromeda",)),
    CatalogEntry("M 32", "Andromeda Satellite", 10.6743, +40.8652),
    CatalogEntry("M 33", "Triangulum Galaxy", 23.4621, +30.6602, ("triangulum",)),
    CatalogEntry("M 34", "Spiral Cluster", 40.5250, +42.7617),
    CatalogEntry("M 35", "Shoe-Buckle Cluster", 92.2250, +24.3333),
    CatalogEntry("M 36", "Pinwheel Cluster", 84.0750, +34.1400),
    CatalogEntry("M 37", "Salt and Pepper Cluster", 88.0750, +32.5533),
    CatalogEntry("M 38", "Starfish Cluster", 82.1792, +35.8550, ("starfish",)),
    CatalogEntry("M 41", "Little Beehive", 101.5042, -20.7567, ("little beehive",)),
    CatalogEntry("M 42", "Orion Nebula", 83.8221, -5.3911, ("orion", "great orion nebula")),
    CatalogEntry("M 43", "De Mairan's Nebula", 83.8808, -5.2703, ("de mairan",)),
    CatalogEntry("M 44", "Beehive Cluster", 130.1000, +19.6667, ("beehive", "praesepe")),
    CatalogEntry("M 45", "Pleiades", 56.7500, +24.1167, ("seven sisters",)),
    CatalogEntry("M 46", "Open Cluster", 115.4417, -14.8100),
    CatalogEntry("M 47", "Open Cluster", 114.1458, -14.4833),
    CatalogEntry("M 48", "Open Cluster", 123.4292, -5.7500),
    CatalogEntry("M 50", "Heart-Shaped Cluster", 105.6958, -8.3378),
    CatalogEntry("M 51", "Whirlpool Galaxy", 202.4696, +47.1953, ("whirlpool",)),
    CatalogEntry("M 57", "Ring Nebula", 283.3962, +33.0292, ("ring",)),
    CatalogEntry("M 63", "Sunflower Galaxy", 198.9555, +42.0293, ("sunflower",)),
    CatalogEntry("M 64", "Black Eye Galaxy", 194.1821, +21.6827, ("black eye",)),
    CatalogEntry("M 65", "Leo Triplet", 169.7332, +13.0922),
    CatalogEntry("M 66", "Leo Triplet", 170.0626, +12.9915),
    CatalogEntry("M 74", "Phantom Galaxy", 24.1739, +15.7836, ("phantom",)),
    CatalogEntry("M 76", "Little Dumbbell Nebula", 25.5821, +51.5754, ("little dumbbell",)),
    CatalogEntry("M 78", "Casper the Friendly Ghost", 86.6875, +0.0794),
    CatalogEntry("M 81", "Bode's Galaxy", 148.8882, +69.0653, ("bode", "bodes galaxy")),
    CatalogEntry("M 82", "Cigar Galaxy", 148.9685, +69.6797, ("cigar",)),
    CatalogEntry("M 83", "Southern Pinwheel", 204.2538, -29.8657, ("southern pinwheel",)),
    CatalogEntry("M 92", "Globular Cluster", 259.2808, +43.1359),
    CatalogEntry("M 97", "Owl Nebula", 168.6988, +55.0191, ("owl",)),
    CatalogEntry("M 101", "Pinwheel Galaxy", 210.8023, +54.3490, ("pinwheel",)),
    CatalogEntry("M 104", "Sombrero Galaxy", 189.9976, -11.6231, ("sombrero",)),
    CatalogEntry("M 106", "Spiral Galaxy", 184.7396, +47.3039),
    CatalogEntry("M 110", "Edward Young Star", 10.0919, +41.6854),
)

_MESSIER_RE = re.compile(r"^(?:m|messier)\s*0*(\d+)$", re.IGNORECASE)


def _norm(text: str) -> str:
    cleaned = " ".join(text.strip().lower().replace("'", "").replace("\u2019", "").split())
    match = _MESSIER_RE.match(cleaned)
    if match:
        return f"m {int(match.group(1))}"
    return cleaned


def _build_index() -> dict[str, CatalogEntry]:
    index: dict[str, CatalogEntry] = {}
    for entry in MESSIER_TOP:
        index[_norm(entry.messier)] = entry
        if entry.common_name and entry.common_name.lower() not in {
            "globular cluster",
            "open cluster",
            "spiral galaxy",
            "leo triplet",
        }:
            index[_norm(entry.common_name)] = entry
        for alias in entry.aliases:
            index[_norm(alias)] = entry
    return index


_INDEX = _build_index()


def lookup(identifier: str) -> CatalogEntry | None:
    """Return the built-in catalogue entry for [identifier], or None if not in the local table."""
    key = _norm(identifier)
    return _INDEX.get(key) if key else None
