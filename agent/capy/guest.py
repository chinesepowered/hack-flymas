"""Rosa's household: a made-up patient, so anyone can try Capy without signing in or sharing anything.

Rosa and her clinicians are fictional and their voices are synthetic. If they're connected, guests use the
real Deepgram and Pinecone. If not, or if one of them fails, the stand-ins below replay what those services
would return for the two sample recordings, and the page says which partners they're covering for. The
checking, matching, lists and playback are the real code either way.

The language model is always a stand-in here. This page is open to anyone, and the model is the one
partner that costs money every time.
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from . import deepgram
from .gateway import ConnectorError, Gateway
from .helpers import LocalMemory, NoCabinet, PineconeMemory, stems
from .household import Helpers, Household
from .pinecone import Passage
from .scribe import Answer, Mismatch, Note, Quote, VisitNotes
from .settings import Settings
from .store import Store
from .transcript import Utterance, Word, locate
from .workos import Person

log = logging.getLogger("capy")

SAMPLE = Path(__file__).parent / "sample"
ROSA = Person("guest", "Rosa", owner=True)
WEEKS_BETWEEN_VISITS = 4


def note(kind: str, title: str, quote: str, detail: str = "", repeats: str = "once", **rest) -> Note:
    blank = {"medicine": "", "due_in_days": None, "due_date": None, "urgent": False}
    return Note(kind=kind, title=title, quote=quote, detail=detail, repeats=repeats, **(blank | rest))


KNEE = VisitNotes(
    title="Knee physio",
    clinician="Priya",
    clinician_speakers=[0],
    summary="The swelling in your knee has come down. Keep icing it and keep up the leg raises.",
    notes=[
        note("do", "Ice your knee for 15 minutes", "Put ice on it for 15 minutes when you get home", "After your walk.", "every_day"),
        note("do", "Take Advil if your knee hurts", "Advil is fine. Just take it with food.", "With food.", "as_needed", medicine="Advil"),
        note("do", "Do 10 straight leg raises", "Keep up the straight leg raises, 10 on each side, every day", "10 on each side.", "every_day"),
        note("return", "See Priya again", "come back and see me in eight weeks", due_in_days=56),
    ],
)  # fmt: skip

PRESSURE = VisitNotes(
    title="Blood pressure check",
    clinician="Dr. Okafor",
    clinician_speakers=[0],
    summary="Your blood pressure was higher than Dr. Okafor would like. You're starting one new pill to bring it down.",
    notes=[
        note("do", "Take lisinopril 10 mg", "start lisinopril, 10 milligrams, once a day in the morning", "Once a day, in the morning.", "every_day", medicine="lisinopril"),
        note("avoid", "No ibuprofen", "No ibuprofen while you're on this. It can push your blood pressure back up, and it's hard on your kidneys.", "It can push your blood pressure back up.", medicine="ibuprofen"),
        note("do", "Check your blood pressure", "Check your blood pressure at home every morning, and write it down", "Every morning, and write it down.", "every_day"),
        note("do", "Get a blood test", "get a blood test in two weeks", due_in_days=14),
        note("watch", "Dizzy when you stand up? Call the office", "If you feel dizzy when you stand up, call the office", repeats="as_needed"),
        note("watch", "Lips or face swelling? Call 911", "if your lips or your face swell up, don't wait for us. Call 911", "Don't wait for the office.", "as_needed", urgent=True),
        note("return", "See Dr. Okafor again", "I'll see you back here in six weeks", due_in_days=42),
        # Wrong on purpose, so you can watch it get caught: Priya said "with food", about a different pill.
        note("do", "Take lisinopril with food", "take your lisinopril with food", "", "every_day", medicine="lisinopril"),
    ],
)  # fmt: skip

ADVIL = Mismatch(
    topic="Advil and ibuprofen",
    why="Advil is a brand name for ibuprofen. They're the same medicine.",
    newer_quote="No ibuprofen while you're on this",
    earlier_visit="knee",
    earlier_quote="Advil is fine. Just take it with food.",
    question="My physio said Advil is fine for my knee. Is that still OK with my new blood pressure pill?",
)


def recording(name: str) -> bytes:
    return (SAMPLE / f"{name}.mp3").read_bytes()


def heard(name: str) -> list[Utterance]:
    return [
        Utterance(u["speaker"], u["start"], u["end"], u["text"], tuple(Word(*w) for w in u["words"]))
        for u in json.loads((SAMPLE / f"{name}.transcript.json").read_text())
    ]


def rehearsed(audio: bytes) -> list[Utterance]:
    return heard("pressure" if audio == recording("pressure") else "knee")


# How often all guests together may use the real partners in a day, so a busy demo can't use up the free credit.
A_DAY = {"transcribe": 40, "remember": 200, "speak": 40, "hear": 40}


class GuestHouse:
    """Gives every guest their own copy of Rosa's household."""

    def __init__(self, settings: Settings, gateway: Gateway):
        self.settings, self.gateway = settings, gateway
        self.used: Counter[tuple[date, str]] = Counter()

    def welcome(self, store: Store) -> Household:
        """The physio visit is already there. The doctor's is waiting to be heard."""
        household = Household(store, self.settings, stand_ins(store))
        if not store.row("SELECT id FROM visits WHERE id = 'knee'"):
            store.put("facts", {"name": "name", "value": ROSA.name})
            day = self.settings.today() - timedelta(weeks=WEEKS_BETWEEN_VISITS)
            household.process(household.add(recording("knee"), "audio/mpeg", day, "Rosa", visit="knee"))
        household.helpers = self._helpers(household)
        return household

    def get_ready(self) -> None:
        """Put the physio visit in Pinecone, so there's something to find when the doctor's arrives."""
        if self.gateway.has("pinecone"):
            household = self.welcome(Store(self.settings.home / "guest-house"))
            PineconeMemory(self.gateway, "guests", household.store).remember(household.passages("knee"))

    def _helpers(self, household: Household) -> Helpers:
        """Real partners where they're connected. Guests never write to anyone's Box or run a paid model."""
        gateway, store, covering = self.gateway, household.store, household.stand_ins
        local = stand_ins(store)
        covering |= {"Box", "OpenRouter"}

        def either(partner: str, job: str, real: Callable, stand_in: Callable) -> Callable:
            """Use the real partner. If it fails, or today's share is used up, the stand-in takes over."""

            def call(*args, **kwargs):
                self.used[self.settings.today(), job] += 1
                if self.used[self.settings.today(), job] <= A_DAY[job]:
                    try:
                        return real(*args, **kwargs)
                    except ConnectorError as error:
                        log.warning("a stand-in is taking over: %s", error)
                covering.add(partner)
                return stand_in(*args, **kwargs)

            return call

        chosen = replace(local)
        if gateway.has("deepgram"):
            chosen.transcribe = either("Deepgram", "transcribe", self._transcribe, local.transcribe)
            chosen.hear = either("Deepgram", "hear", lambda *a: deepgram.hear_question(gateway, *a), local.hear)
            chosen.speak = either(
                "Deepgram", "speak", lambda text: deepgram.speak(gateway, text, self.settings.voice), local.speak
            )
        else:
            covering.add("Deepgram")
        if gateway.has("pinecone"):
            memory = PineconeMemory(gateway, "guests", store)
            chosen.memory = SimpleNamespace(
                remember=either("Pinecone", "remember", memory.remember, local.memory.remember),
                search=memory.search,
                forget=local.memory.forget,
            )
        else:
            covering.add("Pinecone")
        return chosen

    def _transcribe(self, audio: bytes, kind: str, medicines: list[str]) -> list[Utterance]:
        """Really transcribed. The sample notes quote Rosa's recordings, so the same person has to say the same words."""
        said, expected = deepgram.transcribe(self.gateway, audio, kind, medicines), rehearsed(audio)
        for sample in StandInScribe().notes(expected, self.settings.today()).notes:
            was, now = locate(sample.quote, expected), locate(sample.quote, said)
            if was and (now is None or now.speaker != was.speaker):
                raise ConnectorError("deepgram", f"heard this differently from the sample notes: {sample.quote!r}")
        return said


def stand_ins(store: Store) -> Helpers:
    return Helpers(
        transcribe=lambda audio, kind, medicines: rehearsed(audio),
        hear=lambda audio, kind: "",
        speak=lambda text: None,  # the page falls back to your browser's own voice
        scribe=StandInScribe(),
        memory=LocalMemory(store),
        cabinet=NoCabinet(),
    )


class StandInScribe:
    """Replays the two sample visits, and answers questions by looking up quotes. No language model."""

    def notes(self, utterances: list[Utterance], day: date) -> VisitNotes:
        return PRESSURE if any("lisinopril" in u.text for u in utterances) else KNEE

    def mismatches(self, new: list[Passage], earlier: list[Passage]) -> list[Mismatch]:
        return [ADVIL] if any("ibuprofen" in p.text for p in new) and any("Advil" in p.text for p in earlier) else []

    def ask(self, question: str, so_far: list[dict], tools: list[Callable], context: str) -> Answer:
        tool = {function.__name__: function for function in tools}
        asked = stems(question)
        today = json.loads(tool["todays_list"]())

        for mix in today["mixed"]:
            if asked & stems(mix["topic"]):
                sides = (mix["newer"], mix["earlier"])
                return Answer(
                    answer=f"Your visits don't agree on this. {mix['why']} "
                    f"I'd call {mix['newer']['clinician']}'s office before you decide.",
                    quotes=[Quote(visit=side["visit"], words=side["quote"]) for side in sides],
                    heard=True,
                )

        said = question.lower()
        if said.startswith(("save", "yes")) and (last := [t["text"] for t in so_far if t["who"] == "You"]):
            tool["save_question"](last[-1])
            return Answer(answer="Saved. I'll have it ready for your next visit.", quotes=[], heard=True)
        if any(done in said for done in ("i took", "i did", "i've done", "i iced", "i checked", "done with")):
            for item in today["list"]:
                if not item["done"] and len(asked & stems(item["title"])) > 0:
                    tool["tick_off"](item["id"])
                    return Answer(answer=f"Lovely. I've ticked off \u201c{item['title']}\u201d.", quotes=[], heard=True)

        best, words, visit, vocabulary = 0, "", "", set()
        for line in tool["search_visits"](question).splitlines():
            place, _, text = line.partition("] ")
            if ": " not in text:
                continue
            vocabulary |= stems(text)
            for sentence in text.rsplit(": ", 1)[1].replace("? ", "?|").replace(". ", ".|").split("|"):
                overlap = len(asked & stems(sentence))
                if overlap > best:
                    best, words, visit = overlap, sentence, place.removeprefix("[visit ").split(",")[0]
        closest = [Quote(visit=visit, words=words)] if best else []
        if closest and asked <= vocabulary:
            return Answer(answer="Here's what was said.", quotes=closest, heard=True)
        lead = "I didn't hear that at any of your visits."
        if closest:
            lead = "I didn't hear that exactly. This is the closest thing anyone said."
        return Answer(answer=f"{lead} Want me to save it as a question for next time?", quotes=closest, heard=False)
