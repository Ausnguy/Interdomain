"""Public reference data the detector compares the live feed against.

- RIPE's RIS whois dump: which AS normally originates each prefix, and how
  many RIS peers normally carry it. Rebuilt by RIPE every eight hours.
- Validated RPKI payloads (VRPs): which AS is authorised to originate what.
- RIPE's AS name list.

Parsing is pure; downloading and reading files are at the end.
"""

import gzip
import ipaddress
import json
import os
import re
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

SOURCES = {
    "ris4.gz": "https://www.ris.ripe.net/dumps/riswhoisdump.IPv4.gz",
    "ris6.gz": "https://www.ris.ripe.net/dumps/riswhoisdump.IPv6.gz",
    "asn.txt": "https://ftp.ripe.net/ripe/asnames/asn.txt",
    "vrps.json": "https://console.rpki-client.org/vrps.json",
}
MAX_AGE_SECONDS = 8 * 3600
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
            # Some registries write "HANDLE Real Name" without the dash.
            first, _, others = text.partition(" ")
            name = others if first.isupper() and any(c.islower() for c in others) else text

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

    @classmethod
    def from_roas(cls, roas: Iterable[dict]) -> "Rpki":
        table: dict[tuple[int, int, int], list[tuple[int, int]]] = {}

        for roa in roas:
            network = ipaddress.ip_network(roa["prefix"])
            asn = roa["asn"]
            asn = int(asn[2:]) if isinstance(asn, str) else int(asn)
            table.setdefault(_key(network), []).append(
                (asn, int(roa.get("maxLength") or network.prefixlen))
            )

        return cls(table)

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
    request = urllib.request.Request(url, headers={"User-Agent": "interdomain"})
    size = 0

    with urllib.request.urlopen(request, timeout=60) as response, open(temporary, "wb") as out:
        while chunk := response.read(1 << 20):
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

    for name, url in SOURCES.items():
        path = cache_dir / name

        if path.exists() and time.time() - path.stat().st_mtime < MAX_AGE_SECONDS:
            continue

        try:
            _download(url, path)
            changed = True
        except Exception as exc:
            if not path.exists():
                raise
            print(f"Could not refresh {name} ({exc}); using the cached copy")

    return changed


def load_reference(cache_dir: Path) -> Reference:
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

    with open(cache_dir / "vrps.json", encoding="utf-8") as handle:
        rpki = Rpki.from_roas(json.load(handle)["roas"])

    if len(routes) < 500_000 or len(networks) < 50_000 or len(rpki.roas) < 100_000:
        raise ValueError(
            "Reference data looks truncated: "
            f"{len(routes):,} prefixes, {len(networks):,} networks, {len(rpki.roas):,} ROAs"
        )

    return Reference(routes, networks, rpki, min(built))
