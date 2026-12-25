import json
from collections.abc import Iterator, Sequence

import websocket

from interdomain.config import RIPE_WS_URL

WANTED = {"UPDATE", "STATE", "RIS_PEER_STATE"}

# Busiest first, so that dealing them out in turn balances the connections.
BUSY = ("rrc25", "rrc01", "rrc00", "rrc12", "rrc03", "rrc21", "rrc20", "rrc06", "rrc10", "rrc24", "rrc05")


def split_hosts(hosts: Sequence[str], connections: int) -> list[list[str]]:
    """Deal collectors out over the connections, busy ones first."""

    def rank(host: str) -> tuple[int, str]:
        name = host.partition(".")[0]
        return (BUSY.index(name) if name in BUSY else len(BUSY)), host

    groups: list[list[str]] = [[] for _ in range(connections)]

    for index, host in enumerate(sorted(set(hosts), key=rank)):
        groups[index % connections].append(host)

    return [group for group in groups if group]


def list_hosts(url: str = RIPE_WS_URL, timeout: float = 15.0) -> list[str]:
    """Ask RIS Live which collectors it has right now."""
    ws = websocket.create_connection(url, timeout=timeout)

    try:
        ws.send(json.dumps({"type": "request_rrc_list"}))

        for _ in range(100):
            message = json.loads(ws.recv())

            if message.get("type") == "ris_rrc_list":
                hosts = message["data"]
                return hosts["rrc_list"] if isinstance(hosts, dict) else hosts
    finally:
        ws.close()

    raise RuntimeError("RIS Live did not send its list of collectors.")


class RipeRisClient:
    def __init__(
        self,
        hosts: Sequence[str] = (),
        url: str = RIPE_WS_URL,
        connect_timeout: float = 10.0,
        idle_timeout: float = 30.0,
    ):
        self.hosts = list(hosts)
        self.url = url
        # RIS Live sends thousands of messages a second, so 30s of silence
        # means a dead connection, not a quiet one.
        self.connect_timeout = connect_timeout
        self.idle_timeout = idle_timeout
        self.ws: websocket.WebSocket | None = None

    def connect(self) -> None:
        self.ws = websocket.WebSocket()
        self.ws.connect(self.url, timeout=self.connect_timeout)
        self.ws.settimeout(self.idle_timeout)

        # No type filter: the manual names peer-state messages RIS_PEER_STATE,
        # the server sends them as STATE and accepts neither as a filter.
        for host in self.hosts or [None]:
            self.ws.send(json.dumps({"type": "ris_subscribe", "data": {"host": host} if host else {}}))

    def messages(self) -> Iterator[dict]:
        if self.ws is None:
            raise RuntimeError("Client is not connected.")
        for raw_message in self.ws:
            message = json.loads(raw_message)
            kind = message.get("type")
            if kind == "ris_message":
                if message["data"].get("type") in WANTED:
                    yield message["data"]
            elif kind == "ris_error":
                print(f"RIS Live error: {message.get('data')}")

    def close(self) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
