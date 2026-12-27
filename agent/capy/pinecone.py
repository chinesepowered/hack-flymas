"""Pinecone: Capy's memory across every visit.

One field is searched two ways in a single request. Keyword search finds "lisinopril" exactly, where an
embedding might settle for a similar-looking drug. Meaning search finds "Advil" when you ask about
ibuprofen, where a keyword never would. Rank fusion merges the two.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .gateway import ConnectorError, Gateway

INDEX = "checkup-capy"
VERSION = {"X-Pinecone-Api-Version": "2026-10"}
SCHEMA = {
    "fields": {
        "text": {
            "type": "string",
            "full_text_search": {"language": "en"},
            "embed": {"model": "llama-text-embed-v2"},
        }
    }
}
WAIT = 1.0  # seconds between looks at an index that is still being created
EMBED_BATCH = 96  # most documents one embedding request accepts


@dataclass(frozen=True)
class Passage:
    visit: str
    n: int
    text: str
    who: str  # the clinician's name, or "you"
    clinician: bool
    day: str


def set_up(gateway: Gateway, patience: float = 60) -> None:
    """Create the index the first time, then wait until it can take documents."""
    try:
        index = _describe(gateway)
    except ConnectorError as error:
        if error.status != 404:
            raise
        body = {"name": INDEX, "schema": SCHEMA}
        index = gateway.call("pinecone", "POST", "indexes", json=body, headers=VERSION).json()
    deadline = time.monotonic() + patience
    while not index.get("status", {}).get("ready"):
        if time.monotonic() > deadline:
            raise ConnectorError("pinecone", "the index is still being created, try again in a minute")
        time.sleep(WAIT)
        index = _describe(gateway)


def remember(gateway: Gateway, household: str, passages: list[Passage]) -> None:
    for start in range(0, len(passages), EMBED_BATCH):
        documents = [
            {
                "_id": f"{p.visit}-{p.n}",
                "text": p.text,
                "visit": p.visit,
                "n": p.n,
                "who": p.who,
                "clinician": p.clinician,
                "day": p.day,
            }
            for p in passages[start : start + EMBED_BATCH]
        ]
        _documents(gateway, household, "upsert", {"documents": documents})


def search(gateway: Gateway, household: str, query: str, visits: list[str], limit: int = 6) -> list[Passage]:
    """Only looks in the visits it is given, so a forgotten visit can't come back in an answer."""
    if not visits:
        return []
    body = {
        "top_k": limit,
        "score_by": [
            {"type": "text", "fields": ["text"], "query": query},
            {"type": "embed", "fields": ["text"], "query": query},
        ],
        "fusion": {"type": "rrf"},
        "filter": {"visit": {"$in": visits}},
        "include_fields": ["text", "visit", "n", "who", "clinician", "day"],
    }
    return [
        Passage(m["visit"], int(m["n"]), m["text"], m["who"], m["clinician"], m["day"])
        for m in _documents(gateway, household, "search", body)["matches"]
    ]


def forget(gateway: Gateway, household: str, visit: str) -> None:
    _documents(gateway, household, "delete", {"filter": {"visit": {"$eq": visit}}})


def _describe(gateway: Gateway) -> dict:
    return gateway.call("pinecone", "GET", f"indexes/{INDEX}", headers=VERSION).json()


def _documents(gateway: Gateway, household: str, action: str, body: dict) -> dict:
    path = f"indexes/{INDEX}/namespaces/{household}/documents/{action}"
    response = gateway.call("pinecone", "POST", path, json=body, headers=VERSION)
    return response.json() if response.content else {}
