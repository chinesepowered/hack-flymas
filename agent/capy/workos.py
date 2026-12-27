"""WorkOS: the front door, and the record of who came through it.

A Sprite's public URL doesn't sign anyone in, and these are health notes. AuthKit handles sign-in, the
WorkOS organization is your herd (the people allowed in), and every look is written to Audit Logs.

Sign-in uses PKCE, which needs no client secret. The API key for everything else sits in a Custom API
connector.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

from .gateway import ConnectorError, Gateway

AUTHORIZE = "https://api.workos.com/user_management/authorize"
ACTIONS = {
    "visit.added": "visit",
    "visit.opened": "visit",
    "visit.forgotten": "visit",
    "recording.played": "visit",
    "note.ticked": "note",
    "question.asked": "household",
}


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    owner: bool  # owners add and forget visits; helpers read, listen and tick things off


class Door:
    def __init__(self, gateway: Gateway, client_id: str, org_id: str, callback: str):
        self.gateway, self.client_id, self.org_id, self.callback = gateway, client_id, org_id, callback

    def knock(self) -> tuple[str, str, str]:
        """Start a sign-in. Returns the WorkOS URL plus the state and verifier to keep in the session."""
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.callback,
            "provider": "authkit",
            "organization_id": self.org_id,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return f"{AUTHORIZE}?{urlencode(query)}", state, verifier

    def welcome(self, code: str, verifier: str) -> Person | None:
        """Finish a sign-in. None means a real WorkOS user who isn't in this herd."""
        body = {
            "client_id": self.client_id,
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
        }
        user = self.gateway.call("workos", "POST", "user_management/authenticate", json=body).json()["user"]
        return self.recognise(user["id"], _name(user))

    def recognise(self, user_id: str, name: str) -> Person | None:
        """Still in the herd? Asked again every few minutes, so removing someone in WorkOS really removes them."""
        query = {"user_id": user_id, "organization_id": self.org_id}
        found = self.gateway.call("workos", "GET", "user_management/organization_memberships", params=query).json()
        active = [m for m in found["data"] if m["status"] == "active" and m["organization_id"] == self.org_id]
        if not active:
            return None
        return Person(user_id, name, owner=active[0]["role"]["slug"] == "admin")

    def herd(self) -> list[dict]:
        """Everyone who can get in."""
        query = {"organization_id": self.org_id, "limit": 100}
        users = self.gateway.call("workos", "GET", "user_management/users", params=query).json()["data"]
        members = self.gateway.call("workos", "GET", "user_management/organization_memberships", params=query).json()
        owners = {m["user_id"] for m in members["data"] if m["role"]["slug"] == "admin"}
        return [{"name": _name(user), "owner": user["id"] in owners} for user in users]

    def invite(self, email: str) -> None:
        """WorkOS emails them a link. They join as a helper."""
        body = {"email": email, "organization_id": self.org_id, "role_slug": "member"}
        self.gateway.call("workos", "POST", "user_management/invitations", json=body)

    def write_down(self, entry: dict) -> None:
        """Copy one look to Audit Logs. WorkOS learns who, what kind and when, but never what the note says."""
        event = {
            "action": entry["action"],
            "occurred_at": entry["at"],
            "actor": {"type": "user", "id": entry["who_id"], "name": entry["who"]},
            "targets": [{"type": ACTIONS[entry["action"]], "id": entry["target"]}],
            "context": {"location": entry["ip"] or "0.0.0.0", "user_agent": entry["agent"][:200]},
        }
        self.gateway.call(
            "workos",
            "POST",
            "audit_logs/events",
            json={"organization_id": self.org_id, "event": event},
            headers={"Idempotency-Key": entry["id"]},
        )

    def set_up(self) -> None:
        """Audit Logs only accepts actions it knows, so describe each one once."""
        for action, target in ACTIONS.items():
            try:
                body = {"targets": [{"type": target}]}
                self.gateway.call("workos", "POST", f"audit_logs/actions/{action}/schemas", json=body)
            except ConnectorError as error:
                if error.status != 409:
                    raise


def _name(user: dict) -> str:
    return " ".join(filter(None, (user.get("first_name"), user.get("last_name")))) or user["email"]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
