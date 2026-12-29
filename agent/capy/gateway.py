"""The only way out of the Sprite.

Every outside call goes through the Sprites connector gateway. Fly.io keeps the keys and adds them on
the way past, so there is no key here to leak, log or hand to a clever prompt.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator, Sequence

import httpx

CONNECTORS = ("deepgram", "pinecone", "box", "workos", "openrouter")
NAMES = {"deepgram": "Deepgram", "pinecone": "Pinecone", "box": "Box", "workos": "WorkOS", "openrouter": "OpenRouter"}
WRONG_PATH = (403, 404, 405)


class ConnectorError(RuntimeError):
    """A connector is missing, not shared with this Sprite, or its service said no."""

    def __init__(self, connector: str, message: str, status: int | None = None, setup: bool = False):
        super().__init__(f"{connector}: {message}")
        self.status = status
        # What to tell people. The details above are for the log.
        name = NAMES[connector]
        self.plain = f"{name} isn't connected: {message}." if setup else f"Capy couldn't get through to {name}."


class Gateway:
    def __init__(self, root: str, client: httpx.Client | None = None):
        self.root = root.rstrip("/")
        # The gateway gives up on a silent request after 120 seconds, so wait slightly longer than that.
        self.client = client or httpx.Client(timeout=httpx.Timeout(125, connect=5))
        self.bases: dict[str, str] = {}
        self.state = dict.fromkeys(CONNECTORS, "missing")

    def discover(self) -> dict[str, str]:
        """Ask the Sprite which connectors it may use: 'connected', 'restricted' or 'missing'."""
        self.bases, self.state = {}, dict.fromkeys(CONNECTORS, "missing")
        for name in CONNECTORS:
            if base := os.environ.get(f"CAPY_GATEWAY_{name.upper()}"):
                self.bases[name], self.state[name] = base.rstrip("/"), "connected"
        try:
            listing = self.client.get(f"{self.root}/list", timeout=10).raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            return self.state  # not on a Sprite, or the gateway is down
        for name in CONNECTORS:
            if name in self.bases:
                continue
            if found := _pick(name, listing.get("connections", [])):
                self.bases[name] = (
                    found.get("gateway_base_url") or f"{self.root}/{found['provider']}/{found['id']}"
                ).rstrip("/")
                self.state[name] = "connected"
            elif _pick(name, listing.get("restricted", [])):
                self.state[name] = "restricted"
        return self.state

    def has(self, connector: str) -> bool:
        return connector in self.bases

    def base(self, connector: str) -> str:
        if connector not in self.bases:
            hint = (
                "this Sprite isn't on the connector's access list"
                if self.state.get(connector) == "restricted"
                else "no connector is set up"
            )
            raise ConnectorError(connector, hint, setup=True)
        return self.bases[connector]

    def call(self, connector: str, method: str, path: str, **kwargs) -> httpx.Response:
        url = f"{self.base(connector)}/{path.lstrip('/')}"
        try:
            response = self.client.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            raise ConnectorError(connector, f"couldn't be reached ({type(error).__name__})") from error
        if response.is_error:
            raise _refused(connector, response)
        return response

    def stream(self, connector: str, path: str, **kwargs) -> Iterator[dict]:
        """POST, and read the events as they arrive. The gateway drops a request that stays silent for 120 seconds."""
        url = f"{self.base(connector)}/{path.lstrip('/')}"
        try:
            with self.client.stream("POST", url, **kwargs) as response:
                if response.is_error:
                    response.read()
                    raise _refused(connector, response)
                for line in response.iter_lines():
                    if line.startswith("data:") and (event := line.removeprefix("data:").strip()) != "[DONE]":
                        yield json.loads(event)
        except (httpx.HTTPError, ValueError) as error:
            raise ConnectorError(connector, f"the reply broke off ({type(error).__name__})") from error


def first_that_works[Option, Result](
    options: Sequence[Option], attempt: Callable[[Option], Result]
) -> tuple[Option, Result]:
    """Fly.io's docs don't say how gateway paths map to every service. Try each layout, likeliest first, and keep the
    one that answers. If none do, the likeliest one's reason is the one worth reading."""
    refusals = []
    for option in options:
        try:
            return option, attempt(option)
        except ConnectorError as error:
            if error.status not in WRONG_PATH:
                raise
            refusals.append(error)
    raise refusals[0]


def _pick(name: str, connections: list[dict]) -> dict | None:
    for connection in connections:
        if str(connection.get("provider", "")).lower() == name:
            return connection
    for connection in connections:  # a Custom API connector has the name in its label or base URL instead
        custom = "custom" in str(connection.get("provider", "")).lower() or name == "workos"
        if custom and name in json.dumps(connection).lower():
            return connection
    return None


def _refused(connector: str, response: httpx.Response) -> ConnectorError:
    return ConnectorError(connector, f"{response.status_code} {_reason(response)}", response.status_code)


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.reason_phrase
    for key in ("message", "err_msg", "error", "error_description"):
        value = body.get(key) if isinstance(body, dict) else None
        if isinstance(value, dict):
            value = value.get("message")
        if isinstance(value, str):
            return value[:200]
    return response.reason_phrase
