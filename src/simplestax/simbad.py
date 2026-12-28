"""Target coordinates: built-in Messier catalogue first, SIMBAD TAP fallback; stdlib only."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from simplestax import catalog

TAP_URL = "https://simbad.cds.unistra.fr/simbad/sim-tap/sync"
TIMEOUT_S = 10
_CATALOG_PREFIX_RE = re.compile(r"^(M|NGC|IC|SH2|C)\s*0*(\d+)$", re.IGNORECASE)


@dataclass(frozen=True)
class Target:
    name: str
    ra_deg: float
    dec_deg: float
    source: str = "SIMBAD"


class LookupError(Exception):
    """SIMBAD could not be reached or answered with something unexpected."""


def _fetch(url: str) -> str:
    with urlopen(url, timeout=TIMEOUT_S) as response:
        return response.read().decode("utf-8")


def _simbad_id(identifier: str) -> str:
    match = _CATALOG_PREFIX_RE.match(identifier.strip())
    if match:
        return f"{match.group(1).upper()} {int(match.group(2))}"
    return " ".join(identifier.split())


def tap_url(identifier: str) -> str:
    safe = _simbad_id(identifier).replace("'", "''")
    query = (
        "SELECT TOP 1 b.main_id, b.ra, b.dec FROM basic AS b "
        f"JOIN ident AS i ON i.oidref = b.oid WHERE i.id = '{safe}'"
    )
    return (
        TAP_URL
        + "?"
        + urlencode({"request": "doQuery", "lang": "adql", "format": "json", "query": query})
    )


def resolve(
    identifier: str,
    fetch: Callable[[str], str] = _fetch,
    *,
    use_catalog: bool = True,
) -> Target | None:
    """Position of a named object ('M42', 'Orion Nebula', 'NGC 7000'); None if unknown."""
    identifier = " ".join(identifier.split())
    if not identifier:
        return None
    if use_catalog:
        entry = catalog.lookup(identifier)
        if entry is not None:
            return Target(
                name=entry.display_name,
                ra_deg=entry.ra_deg,
                dec_deg=entry.dec_deg,
                source="built-in catalogue",
            )
    try:
        payload = json.loads(fetch(tap_url(identifier)))
        rows = payload["data"]
    except (URLError, OSError, TimeoutError, ValueError, KeyError, TypeError) as error:
        raise LookupError(f"SIMBAD unreachable: {error}") from error
    if not rows:
        return None
    main_id, ra, dec = rows[0]
    if ra is None or dec is None:
        return None
    return Target(name=" ".join(str(main_id).split()), ra_deg=float(ra), dec_deg=float(dec))
