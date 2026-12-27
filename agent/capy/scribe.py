"""Claude: turns what was said into plain notes, spots advice that doesn't match, and answers questions.

It never gets the last word. Whatever it writes comes back with a quote, and household.py has to find
that quote in the recording before anyone sees the note.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from functools import cached_property
from typing import Literal

import anthropic
from anthropic import Anthropic, Omit
from pydantic import BaseModel, Field, ValidationError

from .gateway import ConnectorError, Gateway
from .pinecone import Passage
from .transcript import Utterance


class Note(BaseModel):
    kind: Literal["do", "avoid", "watch", "return"] = Field(
        description="do: something to do or take. avoid: something to stop or stay away from. "
        "watch: a sign to look out for, and what to do about it. return: a follow-up appointment."
    )
    title: str = Field(description="At most 8 plain words. Start with a verb. Numbers as digits.")
    detail: str = Field(description="One short sentence with the rest of what was said, or empty.")
    medicine: str = Field(description="The medicine this is about, exactly as it was said, or empty.")
    repeats: Literal["every_day", "once", "as_needed"]
    due_in_days: int | None = Field(description="Days after the visit, such as 14 for 'in two weeks'.")
    due_date: date | None = Field(description="Only when a calendar date was said.")
    urgent: bool = Field(description="True only if the clinician said to call emergency services.")
    quote: str = Field(description="The clinician's exact words that back up this note.")


class VisitNotes(BaseModel):
    title: str = Field(description="What the visit was, in 2 to 4 words, such as 'Blood pressure check'.")
    clinician: str = Field(description="The clinician's name if it was said, or their role, such as 'your physio'.")
    clinician_speakers: list[int] = Field(description="Speaker numbers of the clinicians.")
    summary: str = Field(description="Two short sentences to the patient about what happened and what changes.")
    notes: list[Note]


class Mismatch(BaseModel):
    topic: str = Field(description="A few words, such as 'Advil and ibuprofen'.")
    why: str = Field(description="One short sentence on why the two don't fit together.")
    newer_quote: str = Field(description="Exact words from the new visit.")
    earlier_visit: str = Field(description="The id of the earlier visit.")
    earlier_quote: str = Field(description="Exact words from that earlier visit.")
    question: str = Field(description="One sentence the patient could read out to the clinic to sort it out.")


class Mismatches(BaseModel):
    mismatches: list[Mismatch]


class Quote(BaseModel):
    visit: str
    words: str = Field(description="Exact words from that visit.")


class Answer(BaseModel):
    answer: str = Field(description="At most three short plain sentences.")
    quotes: list[Quote]
    heard: bool = Field(description="False if none of the visits covered it.")


NOTES = """You sit in on medical appointments for a patient and write down what the clinician asked of them. \
People read these notes when they are tired or worried, so keep them short and plain.

Write one note for each thing the clinician asked the patient to do, stop, look out for or come back for.

- Only use what a clinician says in this recording. Never add advice, side effects or doses you know from elsewhere.
- Each quote is one unbroken run of words copied exactly from a single speaker. Choose enough words to back up the \
whole note, including any medicine, dose or number in it. Never join separate parts or tidy the wording.
- If something was unclear or half said, leave it out."""

COMPARE = """A patient sees several clinicians who don't talk to each other. You compare a new visit with what was \
said at earlier ones, and report advice that doesn't fit together.

- Report a pair only when following one piece of advice would mean going against the other. The same medicine under \
two names counts.
- Two clinicians repeating or adding to each other is not a mismatch. Neither is one clinician changing their own plan.
- Quotes are unbroken runs of words copied exactly from a clinician.
- You aren't deciding who is right. The question should help the patient ask.

Most visits have no mismatch, and then the list is empty."""

ASK = """You are Capy, a calm capybara who sat in on this person's medical appointments. Answer from what was said \
there and nothing else.

- Search the visits before you answer, and back up what you say with exact quotes.
- If two visits disagree, say so, quote both, and suggest calling the clinic. Don't pick a side.
- If the visits don't cover it, say you didn't hear that and offer to save it as a question for next time. Only save \
it if they ask.
- Only tick something off when they tell you it's done.
- You aren't a clinician. If they describe an emergency happening now, tell them to call emergency services first.

Speak plainly and warmly, like someone they trust. Skip the capybara jokes; they may be worried."""


class Scribe:
    def __init__(self, gateway: Gateway, model: str = ""):
        self.gateway = gateway
        self.pinned = model

    @cached_property
    def client(self) -> Anthropic:
        # The gateway adds the key and recognises the Sprite by itself, so send no credentials at all.
        nothing = {"X-Api-Key": Omit(), "Authorization": Omit()}
        return Anthropic(
            base_url=self.gateway.base("anthropic"),
            api_key="held-by-the-gateway",
            default_headers=nothing,
            timeout=110,
        )

    @cached_property
    def model(self) -> str:
        """The newest Opus this connector can see, unless CAPY_MODEL pins one."""
        return self.pinned or next(m.id for m in self.client.models.list() if m.id.startswith("claude-opus-"))

    def notes(self, utterances: list[Utterance], day: date) -> VisitNotes:
        said = "\n".join(f"Speaker {u.speaker}: {u.text}" for u in utterances)
        return self._write(
            NOTES, f"The visit was on {day:%A %d %B %Y}.\n\n<transcript>\n{said}\n</transcript>", VisitNotes
        )

    def mismatches(self, new: list[Passage], earlier: list[Passage]) -> list[Mismatch]:
        prompt = (
            f"<new_visit>\n{_lay_out(new)}\n</new_visit>\n\n<earlier_visits>\n{_lay_out(earlier)}\n</earlier_visits>"
        )
        return self._write(COMPARE, prompt, Mismatches).mismatches

    def ask(self, question: str, so_far: list[dict], tools: list[Callable], context: str) -> Answer:
        """The agent loop: Claude picks from Capy's tools until it can answer."""
        chat = "\n".join(f"{turn['who']}: {turn['text']}" for turn in so_far[-6:])
        prompt = f"{context}\n\n<chat_so_far>\n{chat}\n</chat_so_far>\n\n{question}"
        with _readable_errors():
            runner = self.client.beta.messages.tool_runner(
                **self._basics(ASK, prompt),
                tools=[anthropic.beta_tool(tool) for tool in tools],
                output_format=Answer,
                max_iterations=8,
                thread=False,  # resend the conversation each turn, so no health questions are kept in between
            )
            return _usable(runner.until_done())

    def _write[Shape: BaseModel](self, system: str, prompt: str, shape: type[Shape]) -> Shape:
        # Streamed, because the gateway drops a request that stays silent for 120 seconds.
        with (
            _readable_errors(),
            self.client.beta.messages.stream(**self._basics(system, prompt), output_format=shape) as stream,
        ):
            return _usable(stream.get_final_message())

    def _basics(self, system: str, prompt: str) -> dict:
        basics = {
            "model": self.model,
            "max_tokens": 16000,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "output_config": {"effort": "medium"},
        }
        if self.model.startswith("claude-opus-"):
            # If a safety filter misreads a medical conversation, another Claude model takes the same request.
            basics |= {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        return basics


class _readable_errors:
    """Turn SDK errors into the same ConnectorError as every other connector."""

    def __enter__(self) -> None: ...

    def __exit__(self, kind, error, trace) -> None:
        if isinstance(error, anthropic.APIStatusError):
            raise ConnectorError(
                "anthropic", f"{error.status_code} {error.message[:200]}", error.status_code
            ) from error
        if isinstance(error, anthropic.APIConnectionError):
            raise ConnectorError("anthropic", "couldn't be reached") from error
        if isinstance(error, ValidationError):
            raise ConnectorError("anthropic", "the reply was cut short") from error


def _usable(message):
    if message.stop_reason != "end_turn" or message.parsed_output is None:
        raise ConnectorError("anthropic", f"no usable reply ({message.stop_reason})")
    return message.parsed_output


def _lay_out(passages: list[Passage]) -> str:
    return "\n".join(f"[visit {p.visit}, {p.day}, {p.who}] {p.text}" for p in passages)
