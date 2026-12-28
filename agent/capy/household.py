"""One person's visits, and everything Capy does with them."""

from __future__ import annotations

import json
import logging
import mimetypes
import secrets
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Protocol

from .gateway import ConnectorError
from .pinecone import Passage
from .scribe import Answer, Mismatch, Note, VisitNotes
from .settings import Settings
from .store import Store
from .transcript import Span, Utterance, Word, locate, tokens, unsaid_numbers
from .workos import Person, now

log = logging.getLogger("capy")

PASSAGE_WORDS = 60
NOT_YET = {
    "comparing": "Capy couldn't finish comparing this with your other visits. It will try again in the morning.",
    "filing": "This visit isn't in your Box folder yet.",
}
CANT_BACK_UP = (
    "I can't find that in what was said at your visits, and I'd rather not guess. "
    "Want me to save it as a question for next time?"
)


class Trouble(Exception):
    """Something the person can fix. The message is shown to them as it is."""


class Writer(Protocol):
    def notes(self, utterances: list[Utterance], day: date) -> VisitNotes: ...
    def mismatches(self, new: list[Passage], earlier: list[Passage]) -> list[Mismatch]: ...
    def ask(self, question: str, so_far: list[dict], tools: list[Callable], context: str) -> Answer: ...


class Memory(Protocol):
    def remember(self, passages: list[Passage]) -> None: ...
    def search(self, query: str, visits: list[str], limit: int = 6) -> list[Passage]: ...
    def forget(self, visit: str) -> None: ...


class Cabinet(Protocol):
    def file_visit(self, name: str, files: dict[str, bytes]) -> str | None: ...
    def inbox(self) -> list[dict]: ...
    def fetch(self, file_id: str) -> bytes: ...


@dataclass
class Helpers:
    """Who does each job. Usually a partner through its connector, or a local stand-in when it isn't connected."""

    transcribe: Callable[[bytes, str, list[str]], list[Utterance]]
    hear: Callable[[bytes, str], str]
    speak: Callable[[str], bytes | None]
    scribe: Writer
    memory: Memory
    cabinet: Cabinet


class Household:
    def __init__(self, store: Store, settings: Settings, helpers: Helpers):
        self.store, self.settings, self.helpers = store, settings, helpers
        self.stand_ins: set[str] = set()  # partners a stand-in is covering for. Only ever used for guests.

    # ---- Visits ----

    def add(self, audio: bytes, audio_type: str, day: date, added_by: str, visit: str | None = None) -> str:
        visit = visit or new_id()
        name = visit + (mimetypes.guess_extension(audio_type.split(";")[0]) or ".audio")
        (self.store.folder / name).write_bytes(audio)
        self.store.put(
            "visits",
            {
                "id": visit,
                "day": day.isoformat(),
                "step": "listening",
                "audio": name,
                "audio_type": audio_type,
                "added_by": added_by,
                "added_at": now(),
            },
        )
        return visit

    def process(self, visit: str) -> None:
        """Listen, write, check, compare, file. Safe to start over if the Sprite stopped halfway."""
        stay_awake()
        record = self.visit_row(visit)
        try:
            audio = self.audio(visit).read_bytes()
            utterances = self.helpers.transcribe(audio, record["audio_type"], self.medicines())
            if not utterances:
                raise Trouble("Capy couldn't hear anyone talking. Is it the right recording?")
            self._step(visit, "writing")
            draft = self.helpers.scribe.notes(utterances, date.fromisoformat(record["day"]))
            self._step(visit, "checking")
            self._keep(record, utterances, draft)
        except (Trouble, ConnectorError) as error:
            log.warning("visit %s is stuck: %s", visit, error)
            message = str(error) if isinstance(error, Trouble) else error.plain
            self.store.run("UPDATE visits SET step = 'stuck', problem = ? WHERE id = ?", message, visit)
            return
        self.finish(visit)

    def finish(self, visit: str) -> None:
        """The notes are safe by now, so a problem here is worth mentioning but not worth stopping for."""
        problems = []
        for step, job in (("comparing", self._compare), ("filing", self._file)):
            self._step(visit, step)
            try:
                job(visit)
            except ConnectorError as error:
                log.warning("visit %s, %s: %s", visit, step, error)
                problems.append(NOT_YET[step])
        self.store.run("UPDATE visits SET step = 'ready', problem = ? WHERE id = ?", " ".join(problems) or None, visit)

    def visits(self) -> list[dict]:
        found = self.store.rows("SELECT * FROM visits ORDER BY day DESC, added_at DESC")
        return [{key: visit[key] for key in _VISIT_CARD} for visit in found]

    def visit(self, visit: str) -> dict:
        record = self.visit_row(visit)
        notes = self.store.rows("SELECT * FROM notes WHERE visit = ? ORDER BY n", visit)
        lines = self.store.rows(
            "SELECT n, who, clinician, start, end, text FROM utterances WHERE visit = ? ORDER BY n", visit
        )
        return {
            **{key: record[key] for key in _VISIT_CARD},
            "notes": [_note_card(note) for note in notes if not note["set_aside"]],
            "set_aside": [{"title": note["title"], "why": note["set_aside"]} for note in notes if note["set_aside"]],
            "mixed": [m for m in self.mixed() if visit in (m["newer"]["visit"], m["earlier"]["visit"])],
            "transcript": lines,
            "stand_ins": sorted(self.stand_ins),
        }

    def visit_row(self, visit: str) -> dict:
        if found := self.store.row("SELECT * FROM visits WHERE id = ?", visit):
            return found
        raise KeyError(visit)

    def audio(self, visit: str) -> Path:
        return self.store.folder / self.visit_row(visit)["audio"]

    def forget(self, visit: str) -> None:
        """Remove a visit from the Sprite and from Pinecone. The Box folder belongs to the person, so it stays."""
        path = self.audio(visit)
        self.helpers.memory.forget(visit)
        path.unlink(missing_ok=True)
        self.store.run("DELETE FROM ticks WHERE note IN (SELECT id FROM notes WHERE visit = ?)", visit)
        for table in ("utterances", "notes"):
            self.store.run(f"DELETE FROM {table} WHERE visit = ?", visit)
        self.store.run("DELETE FROM mixed WHERE newer = ? OR earlier = ?", visit, visit)
        self.store.run("DELETE FROM visits WHERE id = ?", visit)

    # ---- Today ----

    def today(self) -> dict:
        """What to do now, what's coming, and what to keep in mind."""
        today = self.settings.today()
        ticks = self.store.rows("SELECT note, day FROM ticks")
        ticked_today = {tick["note"] for tick in ticks if tick["day"] == today.isoformat()}
        ticked_before = {tick["note"] for tick in ticks} - ticked_today
        now_, coming, mind = [], [], []
        for note in self.store.rows(
            "SELECT notes.*, visits.clinician, visits.day FROM notes JOIN visits ON visits.id = notes.visit "
            "WHERE set_aside IS NULL AND step = 'ready' ORDER BY visits.day DESC, notes.n"
        ):
            card = _note_card(note) | {"clinician": note["clinician"], "done": note["id"] in ticked_today}
            if note["kind"] in ("avoid", "watch"):
                mind.append(card)
            elif note["kind"] == "do" and note["repeats"] == "every_day":
                now_.append(card)
            elif note["repeats"] == "as_needed" or note["id"] in ticked_before:
                continue
            elif note["due"] and note["due"] > today.isoformat():
                coming.append(card | {"in_days": (date.fromisoformat(note["due"]) - today).days})
            else:
                now_.append(card)
        coming.sort(key=lambda card: card["due"])
        mind.sort(key=lambda card: not card["urgent"])
        return {"day": today.isoformat(), "list": now_, "coming": coming, "mind": mind, "mixed": self.mixed()}

    def tick(self, note: str, done: bool, who: str) -> None:
        if not self.store.row("SELECT id FROM notes WHERE id = ?", note):
            raise KeyError(note)
        day = self.settings.today().isoformat()
        if done:
            self.store.put("ticks", {"note": note, "day": day, "who": who, "at": now()})
        else:
            self.store.run("DELETE FROM ticks WHERE note = ? AND day = ?", note, day)

    def brief(self) -> dict | None:
        day = self.settings.today().isoformat()
        return self.store.row("SELECT day, text, audio, made_at FROM briefs WHERE day = ?", day)

    def write_brief(self) -> dict:
        """The morning soak: today in under a minute, read aloud."""
        today = self.today()
        text = morning_words(self.store.fact("name"), today)
        audio = None
        try:
            if speech := self.helpers.speak(text):
                audio = f"brief-{today['day']}.mp3"
                (self.store.folder / audio).write_bytes(speech)
        except ConnectorError as error:
            log.warning("no voice for the brief: %s", error)
        self.store.put("briefs", {"day": today["day"], "text": text, "audio": audio, "made_at": now()})
        return self.brief()

    # ---- Mixed messages ----

    def mixed(self) -> list[dict]:
        """Two clinicians, one patient, advice that doesn't fit together."""
        found = []
        for row in self.store.rows("SELECT * FROM mixed WHERE sorted_by IS NULL"):
            sides = {}
            for side in ("newer", "earlier"):
                visit = self.visit_row(row[side])
                sides[side] = {
                    "visit": visit["id"],
                    "clinician": visit["clinician"],
                    "day": visit["day"],
                    "quote": row[f"{side}_quote"],
                    "start": row[f"{side}_start"],
                    "end": row[f"{side}_end"],
                }
            found.append({key: row[key] for key in ("id", "topic", "why", "question")} | sides)
        return found

    def sort_out(self, mixed: str, who: str) -> None:
        self.store.run("UPDATE mixed SET sorted_by = ? WHERE id = ?", who, mixed)

    # ---- Questions ----

    def ask(self, question: str, so_far: list[dict], who: str) -> dict:
        did, listed = [], []

        def search_visits(query: str) -> str:
            """Search everything said at the visits. Returns short exchanges with their visit ids.

            Args:
                query: What to look for, in a few words. Include the medicine's name if there is one.
            """
            found = self.helpers.memory.search(query, self._ready())
            return "\n".join(f"[visit {p.visit}, {p.day}, {p.who}] {p.text}" for p in found) or "Nothing found."

        def todays_list() -> str:
            """See today's to-dos, what's coming up, and advice from different visits that doesn't match."""
            listed.append(True)
            return json.dumps(self.today(), ensure_ascii=False)

        def tick_off(note_id: str) -> str:
            """Mark a to-do as done today. Only when the person says they have done it.

            Args:
                note_id: The to-do's id from todays_list.
            """
            try:
                self.tick(note_id, True, who)
            except KeyError:
                return "There is no to-do with that id."
            did.append({"action": "ticked", "note": note_id})
            return "Done."

        def save_question(text: str) -> str:
            """Save a question to ask at the next visit.

            Args:
                text: The question, worded the way the person would ask it.
            """
            self.save_question(text, who)
            did.append({"action": "saved", "text": text})
            return "Saved."

        context = f"Today is {self.settings.today():%A %d %B %Y}. You are talking to {who}."
        tools = [search_visits, todays_list, tick_off, save_question]
        answer = self.helpers.scribe.ask(question, so_far, tools, context)

        quotes, backing = [], str(self.settings.today())
        for quote in answer.quotes:
            if span := self._find(quote.visit, quote.words):
                visit = self.visit_row(quote.visit)
                backing += f" {span.text} {visit['day']}"
                place = {"visit": quote.visit, "clinician": visit["clinician"], "day": visit["day"]}
                quotes.append(place | {"quote": span.text, "start": span.start, "end": span.end})
        if answer.heard and not (quotes or did or listed):
            return {"answer": CANT_BACK_UP, "quotes": [], "heard": False, "did": []}
        words = answer.answer
        if quotes and not listed and unsaid_numbers(words, backing):
            words = "Here's what was said."  # a number crept in that nobody said, so let the quotes speak
        return {"answer": words, "quotes": quotes, "heard": answer.heard, "did": did}

    def questions(self) -> list[dict]:
        return self.store.rows("SELECT id, text, who FROM questions ORDER BY at")

    def save_question(self, text: str, who: str) -> None:
        self.store.put("questions", {"id": new_id(), "text": text.strip()[:300], "who": who, "at": now()})

    def drop_question(self, question: str) -> None:
        self.store.run("DELETE FROM questions WHERE id = ?", question)

    # ---- Who looked ----

    def look(self, person: Person, action: str, target: str, ip: str = "", agent: str = "") -> None:
        entry = {"id": secrets.token_hex(16), "at": now(), "who": person.name, "who_id": person.id}
        self.store.put("looks", entry | {"action": action, "target": target, "ip": ip, "agent": agent})

    def looks(self, limit: int = 40) -> list[dict]:
        return self.store.rows(
            "SELECT looks.id, looks.at, looks.who, looks.action, visits.title AS visit FROM looks "
            "LEFT JOIN visits ON visits.id = looks.target ORDER BY looks.at DESC LIMIT ?",
            limit,
        )

    # ---- The morning ----

    def pick_up(self) -> int:
        """Bring in recordings dropped in the Box inbox."""
        handled = {row["file"] for row in self.store.rows("SELECT file FROM picked_up")}
        waiting = [file for file in self.helpers.cabinet.inbox() if file["id"] not in handled]
        for file in waiting:
            audio_type = mimetypes.guess_type(file["name"])[0] or "audio/mpeg"
            day = date.fromisoformat(file["day"]) if file.get("day") else self.settings.today()
            visit = self.add(self.helpers.cabinet.fetch(file["id"]), audio_type, day, "Box inbox")
            self.store.put("picked_up", {"file": file["id"]})
            self.process(visit)
        return len(waiting)

    def catch_up(self) -> None:
        """Finish anything a sleep or an outage interrupted."""
        for visit in self.store.rows("SELECT id, step FROM visits WHERE step NOT IN ('ready', 'stuck')"):
            self.process(visit["id"])
        for visit in self.store.rows("SELECT id FROM visits WHERE step = 'ready' AND problem IS NOT NULL"):
            self.finish(visit["id"])

    # ---- Inside ----

    def medicines(self) -> list[str]:
        rows = self.store.rows("SELECT DISTINCT medicine FROM notes WHERE medicine != '' AND set_aside IS NULL")
        return [row["medicine"] for row in rows]

    def utterances(self, visit: str) -> list[Utterance]:
        return [
            Utterance(
                row["speaker"],
                row["start"],
                row["end"],
                row["text"],
                tuple(Word(*w) for w in json.loads(row["words"])),
            )
            for row in self.store.rows("SELECT * FROM utterances WHERE visit = ? ORDER BY n", visit)
        ]

    def passages(self, visit: str) -> list[Passage]:
        """The visit as short exchanges. A reply like "that's fine" only means something next to its question."""
        record = self.visit_row(visit)
        found, asked, reply = [], "", []

        def close() -> None:
            nonlocal asked, reply
            if reply:
                text = f"{asked} {record['clinician']}: {' '.join(reply)}".strip()
                found.append(Passage(visit, len(found), text, record["clinician"], True, record["day"]))
                asked, reply = "", []

        for line in self.store.rows("SELECT * FROM utterances WHERE visit = ? ORDER BY n", visit):
            if line["clinician"]:
                reply.append(line["text"])
                if len(" ".join(reply).split()) >= PASSAGE_WORDS:
                    close()
            else:
                close()
                asked = f"{asked} Patient: {line['text']}".strip()
        close()
        return found

    def _ready(self, but: str = "") -> list[str]:
        return [row["id"] for row in self.store.rows("SELECT id FROM visits WHERE step = 'ready' AND id != ?", but)]

    def _step(self, visit: str, step: str) -> None:
        self.store.run("UPDATE visits SET step = ?, problem = NULL WHERE id = ?", step, visit)

    def _keep(self, record: dict, utterances: list[Utterance], draft: VisitNotes) -> None:
        visit, clinicians = record["id"], set(draft.clinician_speakers)
        for table in ("utterances", "notes"):
            self.store.run(f"DELETE FROM {table} WHERE visit = ?", visit)
        self.store.run(
            "UPDATE visits SET title = ?, clinician = ?, summary = ? WHERE id = ?",
            draft.title,
            draft.clinician,
            draft.summary,
            visit,
        )
        self.store.put(
            "utterances",
            *(
                {
                    "visit": visit,
                    "n": n,
                    "speaker": u.speaker,
                    "who": draft.clinician if u.speaker in clinicians else "You",
                    "clinician": u.speaker in clinicians,
                    "start": u.start,
                    "end": u.end,
                    "text": u.text,
                    "words": json.dumps([[w.text, w.start, w.end] for w in u.words], ensure_ascii=False),
                }
                for n, u in enumerate(utterances)
            ),
        )
        day = date.fromisoformat(record["day"])
        self.store.put(
            "notes",
            *(self._checked(visit, n, note, utterances, clinicians, day) for n, note in enumerate(draft.notes)),
        )

    @staticmethod
    def _checked(visit: str, n: int, note: Note, utterances: list[Utterance], clinicians: set[int], day: date) -> dict:
        span = locate(note.quote, utterances)
        due = note.due_date or (day + timedelta(days=note.due_in_days) if note.due_in_days else None)
        return {
            "id": f"{visit}-{n}",
            "visit": visit,
            "n": n,
            "kind": note.kind,
            "title": note.title,
            "detail": note.detail,
            "medicine": note.medicine,
            "repeats": note.repeats,
            "due": due.isoformat() if due else None,
            "urgent": note.urgent,
            "quote": span.text if span else note.quote,
            "start": span.start if span else None,
            "end": span.end if span else None,
            "set_aside": why_not(note, span, clinicians),
        }

    def _compare(self, visit: str) -> None:
        """Remember this visit, then look for advice from other clinicians that doesn't fit with it."""
        new, trouble = self.passages(visit), None
        try:
            self.helpers.memory.remember(new)
        except ConnectorError as error:
            trouble = error  # compare with what's on the Sprite now, and come back to this
        self._look_for_clashes(visit, new)
        if trouble:
            raise trouble

    def _look_for_clashes(self, visit: str, new: list[Passage]) -> None:
        others = self._ready(but=visit)
        advice = self.store.rows(
            "SELECT title, medicine FROM notes WHERE visit = ? AND kind IN ('do', 'avoid') AND set_aside IS NULL",
            visit,
        )
        earlier = {
            (passage.visit, passage.n): passage
            for note in advice
            for passage in self.helpers.memory.search(f"{note['medicine']} {note['title']}".strip(), others, limit=4)
        }
        self.store.run("DELETE FROM mixed WHERE newer = ?", visit)
        if not earlier:
            return
        for found in self.helpers.scribe.mismatches(new, list(earlier.values())):
            newer = self._find(visit, found.newer_quote)
            older = self._find(found.earlier_visit, found.earlier_quote) if found.earlier_visit in others else None
            if newer and older:  # both sides have to be on tape
                record = {"id": new_id(), "topic": found.topic, "why": found.why, "question": found.question}
                for side, place, span in (("newer", visit, newer), ("earlier", found.earlier_visit, older)):
                    record |= {
                        side: place,
                        f"{side}_quote": span.text,
                        f"{side}_start": span.start,
                        f"{side}_end": span.end,
                    }
                self.store.put("mixed", record)

    def _file(self, visit: str) -> None:
        record = self.visit_row(visit)
        audio = self.audio(visit)
        name = f"{record['day']} {record['title']}, {record['clinician']}".replace("/", "-")
        files = {
            "Visit notes.md": self.notes_page(visit).encode(),
            "Transcript.txt": self.transcript_page(visit).encode(),
            f"Recording{audio.suffix}": audio.read_bytes(),
        }
        link = self.helpers.cabinet.file_visit(name, files)
        self.store.run("UPDATE visits SET box_link = ? WHERE id = ?", link, visit)

    def notes_page(self, visit: str) -> str:
        """The visit as a page you could hand to a relative or the next doctor."""
        shown = self.visit(visit)
        headings = {"do": "To do", "avoid": "Avoid", "watch": "Watch for", "return": "Come back"}
        lines = [
            f"# {shown['title']}",
            f"{shown['clinician']}, {date.fromisoformat(shown['day']):%d %B %Y}",
            "",
            shown["summary"],
        ]
        for kind, heading in headings.items():
            if notes := [note for note in shown["notes"] if note["kind"] == kind]:
                lines += ["", f"## {heading}"]
                for note in notes:
                    due = f" (by {date.fromisoformat(note['due']):%d %B})" if note["due"] else ""
                    lines += [
                        f"- **{note['title']}**{due} {note['detail']}".rstrip(),
                        f"  > \u201c{note['quote']}\u201d ({clock(note['start'])})",
                    ]
        lines += [
            "",
            "Written by Checkup Capy from the recording. It repeats what was said and isn't medical advice.",
        ]
        return "\n".join(lines) + "\n"

    def transcript_page(self, visit: str) -> str:
        return (
            "\n".join(
                f"[{clock(line['start'])}] {line['who']}: {line['text']}" for line in self.visit(visit)["transcript"]
            )
            + "\n"
        )

    def _find(self, visit: str, quote: str) -> Span | None:
        """Find a quote in a visit, but only if a clinician said it."""
        clinicians = {
            row["speaker"]
            for row in self.store.rows("SELECT speaker FROM utterances WHERE visit = ? AND clinician", visit)
        }
        span = locate(quote, self.utterances(visit))
        return span if span and span.speaker in clinicians else None


_VISIT_CARD = ("id", "day", "title", "clinician", "summary", "step", "problem", "box_link", "added_by")


def _note_card(note: dict) -> dict:
    card = {
        key: note[key] for key in ("id", "visit", "kind", "title", "detail", "repeats", "due", "quote", "start", "end")
    }
    return card | {"urgent": bool(note["urgent"])}


def why_not(note: Note, span: Span | None, clinicians: set[int]) -> str | None:
    """The reason a note can't be trusted, or None if the recording backs it up."""
    if span is None:
        return "Capy couldn't find anyone saying this in the recording."
    if span.speaker not in clinicians:
        return "The clinician wasn't the one who said this."
    if unsaid := unsaid_numbers(f"{note.title} {note.detail}", span.text):
        return f"The number {unsaid[0]} isn't in the words Capy heard."
    if not set(tokens(note.medicine)) <= set(tokens(span.text)):
        return f"The words Capy heard don't mention {note.medicine}."
    return None


def morning_words(name: str | None, today: dict) -> str:
    """Today, worded for listening. Built from checked notes, so there is nothing here to make up."""
    todo = [note for note in today["list"] if not note["done"]]
    lines = [f"Good morning, {name}." if name else "Good morning."]
    lines.append(
        {0: "Nothing on your list today.", 1: "One thing for today."}.get(
            len(todo), f"{_count(len(todo))} things for today."
        )
    )
    lines += [_sentence(note["title"]) + (f" {_sentence(note['detail'])}" if note["detail"] else "") for note in todo]
    if soon := [note for note in today["coming"] if note["in_days"] <= 14]:
        lines.append("Coming up.")
        for note in soon:
            due = date.fromisoformat(note["due"])
            when = "around" if note["kind"] == "return" else "by"
            lines.append(f"{note['title']} {when} {due:%A, %B} {due.day}.")
    for mix in today["mixed"]:
        lines.append(
            f"One thing to sort out. {mix['earlier']['clinician']} and {mix['newer']['clinician']} "
            f"said different things about {mix['topic']}. It's worth a call before you decide."
        )
    lines.append("That's everything. Take it slow.")
    return " ".join(lines)


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def new_id() -> str:
    return secrets.token_hex(5)


def stay_awake() -> None:
    """A Sprite sleeps 30 seconds after the last request, even mid-job. Hold it awake if the tab gets closed."""
    if command := shutil.which("sprite-env"):
        subprocess.run([command, "keep-awake", "--for", "10m"], check=False, capture_output=True, timeout=15)


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _count(n: int) -> str:
    return ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")[n] if n < 10 else str(n)
