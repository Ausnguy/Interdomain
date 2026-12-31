"""Reading the origin AS out of a BGP path."""

from typing import Any


def flatten_path(path: Any) -> list[int] | None:
    # RIS paths can contain AS_SETs as nested lists, e.g. [64500, [64501, 64502]].
    # BIGINT[] cannot hold nested lists, so set members are inlined.
    if not path:
        return None

    flat: list[int] = []

    for hop in path:
        if isinstance(hop, list):
            flat.extend(int(asn) for asn in hop)
        else:
            flat.append(int(hop))

    return flat


def origin_asn(path: Any) -> int | None:
    """The single AS that originated the route, or None if there isn't one.

    Must be given the path as received, before flatten_path: a trailing
    AS_SET (an aggregate) has no single origin, and flattening it would make
    one of its members look like the origin.
    """
    if not path:
        return None

    last = path[-1]

    if isinstance(last, list):
        return None

    try:
        return int(last)
    except (TypeError, ValueError):
        return None
