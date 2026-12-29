"""Who does each job: the partner if its connector is connected, a plain local version if it isn't.

Listening and writing have no local version, so without Deepgram and OpenRouter a visit stops with a clear
message. Everything else keeps working in a simpler way, and the Herd page says which is which.
"""

from __future__ import annotations

import logging
import math
import time
from collections import Counter

from . import deepgram, pinecone
from .box import Box
from .gateway import ConnectorError, Gateway
from .household import Helpers
from .pinecone import Passage
from .scribe import Scribe
from .settings import Settings
from .store import Store
from .transcript import tokens

log = logging.getLogger("capy")

LEAVE_IT_ALONE_FOR = 60  # seconds, after Pinecone fails twice in a row

COMMON = set(
    "a about after all am an and any anything are as at be been but by can could did do does for from get had has have how "
    "i if in is it its just know long many me much my need no not of often on or our out patient say said should so some tell than that the their "
    "them then there they this to too up was we were what when where which who why will with would you your".split()
)


def live(gateway: Gateway, settings: Settings, store: Store) -> Helpers:
    return Helpers(
        transcribe=lambda audio, kind, medicines: deepgram.transcribe(gateway, audio, kind, medicines),
        hear=lambda audio, kind: deepgram.hear_question(gateway, audio, kind),
        speak=lambda text: deepgram.speak(gateway, text, settings.voice),
        scribe=Scribe(gateway, settings.model),
        memory=PineconeMemory(gateway, "herd", store) if gateway.has("pinecone") else LocalMemory(store),
        cabinet=Box(gateway) if gateway.has("box") else NoCabinet(),
    )


class PineconeMemory:
    """Pinecone, with the Sprite's own copy beside it.

    A new visit takes up to a minute to become searchable in Pinecone. Two visits added back to back
    should still be compared, and so should one added while Pinecone is down.
    """

    def __init__(self, gateway: Gateway, household: str, store: Store):
        self.gateway, self.household, self.ready = gateway, household, False
        self.nearby = LocalMemory(store)
        self.failed_at = -math.inf

    def remember(self, passages: list[Passage]) -> None:
        self.nearby.remember(passages)
        self.failed_at = time.monotonic()  # until it works
        if not self.ready:
            pinecone.set_up(self.gateway)
            self.ready = True
        pinecone.remember(self.gateway, self.household, passages)
        self.failed_at = -math.inf

    def search(self, query: str, visits: list[str], limit: int = 6) -> list[Passage]:
        found = []
        if time.monotonic() - self.failed_at > LEAVE_IT_ALONE_FOR:
            try:
                found = pinecone.search(self.gateway, self.household, query, visits, limit)
            except ConnectorError as error:
                log.warning("searching the Sprite's own copy: %s", error)
                self.failed_at = time.monotonic()
        already = {(passage.visit, passage.n) for passage in found}
        return found + [p for p in self.nearby.search(query, visits, limit) if (p.visit, p.n) not in already]

    def forget(self, visit: str) -> None:
        self.nearby.forget(visit)
        pinecone.forget(self.gateway, self.household, visit)


class LocalMemory:
    """Keyword search on the Sprite. It finds "ibuprofen", but it won't know that Advil is the same thing."""

    def __init__(self, store: Store):
        self.store = store

    def remember(self, passages: list[Passage]) -> None:
        self.store.put("passages", *(vars(passage) for passage in passages))

    def search(self, query: str, visits: list[str], limit: int = 6) -> list[Passage]:
        found = [Passage(**row) for row in self.store.rows("SELECT * FROM passages") if row["visit"] in visits]
        words = [stems(passage.text) for passage in found]
        seen = Counter(word for passage in words for word in passage)
        wanted = stems(query)
        # A word that turns up in every passage says little about which one you want.
        scores = [sum(math.log(1 + len(found) / seen[word]) for word in wanted & passage) for passage in words]
        ranked = sorted(zip(scores, found, strict=True), key=lambda pair: -pair[0])
        return [passage for score, passage in ranked if score > 0][:limit]

    def forget(self, visit: str) -> None:
        self.store.run("DELETE FROM passages WHERE visit = ?", visit)


class NoCabinet:
    """Without Box, visits live on the Sprite only."""

    def file_visit(self, name: str, files: dict[str, bytes]) -> None:
        return None

    def inbox(self) -> list[dict]:
        return []

    def fetch(self, file_id: str) -> bytes:
        raise KeyError(file_id)


def stems(text: str) -> set[str]:
    """Rough word roots, so 'dizziness' finds 'dizzy'."""
    words = ("dr" if word == "doctor" else word for word in tokens(text) if word not in COMMON)
    return {word if len(word) < 5 or word.isdigit() else word[:4] for word in words}
