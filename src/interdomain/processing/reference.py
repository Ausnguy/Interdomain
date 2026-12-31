"""Public reference data the detector compares the live feed against.

- RIPE's RIS whois dump: which AS normally originates each prefix, and how
  many RIS peers normally carry it. Rebuilt by RIPE every eight hours.
- Validated RPKI payloads (VRPs): which AS is authorised to originate what.
- RIPE's AS name list.

Parsing is pure; downloading and reading files are at the end.
"""

import gzip
import ipaddress
import os
import re
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

# file: (address, seconds until it is worth asking again)
SOURCES = {
    "ris4.gz": ("https://www.ris.ripe.net/dumps/riswhoisdump.IPv4.gz", 8 * 3600),
    "ris6.gz": ("https://www.ris.ripe.net/dumps/riswhoisdump.IPv6.gz", 8 * 3600),
    "asn.txt": ("https://ftp.ripe.net/ripe/asnames/asn.txt", 8 * 3600),
}
# Apart from the rest, because it must be fresh: an owner who moves a prefix
# changes RPKI minutes before the route. With an hour-old copy every planned
# move looks like a hijack.
RPKI_FILE = "vrps.csv"
RPKI_URL = "https://console.rpki-client.org/vrps.csv"
RPKI_MAX_AGE_SECONDS = 600
MAX_DOWNLOAD_BYTES = 400 * 1024 * 1024


def parse_ris_whois(lines: Iterable[str]) -> dict[str, dict[int, int]]:
    """prefix -> {origin AS: number of RIS peers that see it from that AS}."""
    routes: dict[str, dict[int, int]] = {}

    for line in lines:
        parts = line.split("\t")

        if len(parts) != 3 or not parts[0].isdigit():
            continue  # comments, and AS_SET origins like {64500,64501}

        prefix = parts[1]
        entry = routes.get(prefix)

        if entry is None:
            routes[prefix] = {int(parts[0]): int(parts[2])}
        else:
            entry[int(parts[0])] = int(parts[2])

    return routes


def parse_built_at(lines: Iterable[str]) -> float | None:
    """From the dump's own header: "generated at Fri Dec 25 07:59:22 UTC 2026"."""
    for line in lines:
        match = re.search(r"generated at \w+ (\w+ +\d+ [\d:]+) UTC (\d{4})", line)

        if match:
            made = datetime.strptime(" ".join(match.group(1).split()) + " " + match.group(2), "%b %d %H:%M:%S %Y")
            return made.replace(tzinfo=timezone.utc).timestamp()

    return None


@dataclass(slots=True, frozen=True)
class Network:
    asn: int
    name: str
    handle: str | None = None
    country: str | None = None


LEGAL_FORMS = frozenset(
    "ab ag as asa aps bv bvba co corp doo eood gmbh inc jsc kft kg limited llc lp ltd me nv ojsc oo ooo oy oyj "
    "pjsc plc sa sarl sas sia sl sp spa srl sro zao zoo z o".split()
)
_COUNTRY = re.compile(r", ([A-Z]{2})$")


def parse_as_names(lines: Iterable[str]) -> dict[int, Network]:
    networks: dict[int, Network] = {}

    for line in lines:
        number, _, rest = line.strip().partition(" ")

        if not number.isdigit() or not rest:
            continue

        match = _COUNTRY.search(rest)
        country = match.group(1) if match and match.group(1) != "ZZ" else None
        text = _COUNTRY.sub("", rest)
        handle, separator, title = text.partition(" - ")
        name = title.strip() if separator else ""

        if not name:
            # Without the dash it is "HANDLE Real Name", unless all that would
            # be left is a legal form, as in "SURF B.V.".
            _, _, others = text.partition(" ")
            words = ["".join(c for c in w if c.isalnum()).lower() for w in others.split()]
            name = others if any(w and w not in LEGAL_FORMS for w in words) else text

        if name.count('"') % 2:
            name = name.replace('"', "")

        networks[int(number)] = Network(
            asn=int(number),
            name=name.strip()[:120],
            handle=handle.strip(),
            country=country,
        )

    return networks


def _key(network) -> tuple[int, int, int]:
    return network.version, network.prefixlen, int(network.network_address)


@dataclass
class Rpki:
    """Route origin validation, RFC 6811."""

    roas: dict[tuple[int, int, int], list[tuple[int, int]]] = field(default_factory=dict)
    fetched_at: float = 0.0

    @classmethod
    def from_csv(cls, lines: Iterable[str], fetched_at: float = 0.0) -> "Rpki":
        """Rows of "AS13335,1.0.0.0/24,24,apnic,1798726655"."""
        table: dict[tuple[int, int, int], list[tuple[int, int]]] = {}

        for line in lines:
            parts = line.split(",")

            if len(parts) < 3 or not parts[0].startswith("AS") or not parts[0][2:].isdigit():
                continue  # the header

            network = ipaddress.ip_network(parts[1])
            table.setdefault(_key(network), []).append((int(parts[0][2:]), int(parts[2] or network.prefixlen)))

        return cls(table, fetched_at)

    def covering(self, prefix: str) -> list[tuple[int, int]]:
        network = ipaddress.ip_network(prefix)
        bits = network.max_prefixlen
        address = int(network.network_address)
        found: list[tuple[int, int]] = []

        for length in range(network.prefixlen, -1, -1):
            shift = bits - length
            found.extend(self.roas.get((network.version, length, address >> shift << shift), ()))

        return found

    def validate(self, prefix: str, origin: int) -> tuple[str, list[int]]:
        """(state, authorised ASNs).

        States: valid, invalid_origin (another AS is authorised),
        invalid_length (right AS, prefix too specific), not_found.
        """
        covering = self.covering(prefix)

        if not covering:
            return "not_found", []

        length = int(prefix.rsplit("/", 1)[1])
        authorised = sorted({asn for asn, _ in covering if asn})

        if any(asn == origin and length <= longest for asn, longest in covering):
            return "valid", authorised

        if any(asn == origin for asn, _ in covering):
            return "invalid_length", authorised

        return "invalid_origin", authorised


@dataclass
class Reference:
    routes: dict[str, dict[int, int]] = field(default_factory=dict)
    networks: dict[int, Network] = field(default_factory=dict)
    rpki: Rpki = field(default_factory=Rpki)
    # When RIPE made the older of the two route files.
    built_at: float = 0.0


def _download(url: str, target: Path) -> None:
    temporary = target.with_suffix(target.suffix + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "interdomain", "Accept-Encoding": "gzip"})
    size = 0

    with urllib.request.urlopen(request, timeout=60) as response, open(temporary, "wb") as out:
        # Already compressed files come as they are, others packed on the way.
        packed = response.headers.get("Content-Encoding") == "gzip"
        body = gzip.GzipFile(fileobj=response) if packed else response

        while chunk := body.read(1 << 20):
            size += len(chunk)

            if size > MAX_DOWNLOAD_BYTES:
                raise ValueError(f"{url} is larger than expected")

            out.write(chunk)

    os.replace(temporary, target)


def download_stale(cache_dir: Path) -> bool:
    """Download the files that are missing or too old. True when any of them
    is new. A failed download is only an error when there is no copy to use."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    changed = False

    for name, (url, max_age) in SOURCES.items():
        path = cache_dir / name

        if path.exists() and time.time() - path.stat().st_mtime < max_age:
            continue

        try:
            _download(url, path)
            changed = True
        except Exception as exc:
            if not path.exists():
                raise
            print(f"Could not refresh {name} ({exc}); using the cached copy")

    return changed


def fetch_rpki(cache_dir: Path) -> Rpki:
    """Always asks for a new copy. Raises when there isn't one."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / RPKI_FILE
    _download(RPKI_URL, path)

    with open(path, encoding="ascii") as lines:
        rpki = Rpki.from_csv(lines, time.time())

    if len(rpki.roas) < 100_000:
        raise ValueError(f"RPKI data looks truncated: {len(rpki.roas):,} prefixes")

    return rpki


def load_reference(cache_dir: Path) -> Reference:
    """Everything but RPKI, which has its own rhythm."""
    routes: dict[str, dict[int, int]] = {}
    built: list[float] = []

    for name in ("ris4.gz", "ris6.gz"):
        with gzip.open(cache_dir / name, "rt", encoding="utf-8", errors="replace") as lines:
            head = [next(lines, "") for _ in range(20)]
            built.append(parse_built_at(head) or (cache_dir / name).stat().st_mtime)
            routes.update(parse_ris_whois(head))
            routes.update(parse_ris_whois(lines))

    with open(cache_dir / "asn.txt", encoding="utf-8", errors="replace") as lines:
        networks = parse_as_names(lines)

    if len(routes) < 500_000 or len(networks) < 50_000:
        raise ValueError(
            "Reference data looks truncated: "
            f"{len(routes):,} prefixes, {len(networks):,} networks"
        )

    return Reference(routes, networks, Rpki(), min(built))
