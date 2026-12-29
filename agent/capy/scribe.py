"""OpenRouter: runs the language model that writes the notes, spots advice that doesn't match, and answers questions.

The model never gets the last word. Whatever it writes comes back with a quote, and household.py has to
find that quote in the recording before anyone sees the note.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from inspect import getdoc
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from .gateway import ConnectorError, Gateway, first_that_works
from .pinecone import Passage
from .transcript import Utterance

ROOTS = ("v1", "api/v1", "")  # where OpenRouter's API might start, seen through the gateway
MOST_TURNS = 8


class Form(BaseModel):
    # Something for the model to fill in. A strict schema has to rule out extra fields.
    model_config = ConfigDict(json_schema_extra={"additionalProperties": False})


class Note(Form):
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


class VisitNotes(Form):
    title: str = Field(description="What the visit was, in 2 to 4 words, such as 'Blood pressure check'.")
    clinician: str = Field(description="The clinician's name if it was said, or their role, such as 'your physio'.")
    clinician_speakers: list[int] = Field(description="Speaker numbers of the clinicians.")
    summary: str = Field(description="Two short sentences to the patient about what happened and what changes.")
    notes: list[Note]


class Mismatch(Form):
    topic: str = Field(description="A few words, such as 'Advil and ibuprofen'.")
    why: str = Field(description="One short sentence on why the two don't fit together.")
    newer_quote: str = Field(description="Exact words from the new visit.")
    earlier_visit: str = Field(description="The id of the earlier visit.")
    earlier_quote: str = Field(description="Exact words from that earlier visit.")
    question: str = Field(description="One sentence the patient could read out to the clinic to sort it out.")


class Mismatches(Form):
    mismatches: list[Mismatch]


class Quote(Form):
    visit: str
    words: str = Field(description="Exact words from that visit.")


class Answer(Form):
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
- Always finish by calling the answer tool.

Speak plainly and warmly, like someone they trust. Skip the capybara jokes; they may be worried."""


class Scribe:
    def __init__(self, gateway: Gateway, model: str):
        self.gateway, self.model = gateway, model
        self.root: str | None = None

    def notes(self, utterances: list[Utterance], day: date) -> VisitNotes:
        said = "\n".join(f"Speaker {u.speaker}: {u.text}" for u in utterances)
        return self._fill_in(
            VisitNotes, NOTES, f"The visit was on {day:%A %d %B %Y}.\n\n<transcript>\n{said}\n</transcript>"
        )

    def mismatches(self, new: list[Passage], earlier: list[Passage]) -> list[Mismatch]:
        prompt = (
            f"<new_visit>\n{_lay_out(new)}\n</new_visit>\n\n<earlier_visits>\n{_lay_out(earlier)}\n</earlier_visits>"
        )
        return self._fill_in(Mismatches, COMPARE, prompt).mismatches

    def ask(self, question: str, so_far: list[dict], tools: list[Callable], context: str) -> Answer:
        """The agent loop: the model picks from Capy's tools until it can answer, and answering is a tool too."""
        chat = "\n".join(f"{turn['who']}: {turn['text']}" for turn in so_far[-6:])
        messages = _open(ASK, f"{context}\n\n<chat_so_far>\n{chat}\n</chat_so_far>\n\n{question}")
        ready = {tool.__name__: TypeAdapter(tool) for tool in tools}
        offered = [_tool(tool.__name__, getdoc(tool), ready[tool.__name__].json_schema()) for tool in tools]
        offered.append(_tool("answer", "Give your answer. Call this on its own, last.", Answer.model_json_schema()))

        for _ in range(MOST_TURNS):
            said = self._say(messages, tools=offered)
            messages.append(said)
            calls = said.get("tool_calls", [])
            for call in calls:
                name, details = call["function"]["name"], call["function"]["arguments"] or "{}"
                try:
                    if name != "answer":
                        result = ready[name].validate_json(details)  # checks the details, then runs the tool
                    elif len(calls) == 1:
                        return Answer.model_validate_json(details)
                    else:
                        result = "Read the other results first, then answer."
                except (KeyError, ValidationError) as problem:
                    result = f"That didn't work: {problem}"
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
            if not calls:
                messages.append({"role": "user", "content": "Please give me that with the answer tool."})
        raise ConnectorError("openrouter", f"no answer after {MOST_TURNS} turns")

    def _fill_in[Shape: Form](self, form: type[Shape], system: str, prompt: str) -> Shape:
        schema = {"name": form.__name__, "strict": True, "schema": form.model_json_schema()}
        said = self._say(_open(system, prompt), response_format={"type": "json_schema", "json_schema": schema})
        try:
            return form.model_validate_json(said["content"])
        except ValidationError as error:
            raise ConnectorError("openrouter", f"the {form.__name__} form came back filled in wrong") from error

    def _say(self, messages: list[dict], **extras) -> dict:
        """The model's next message, ready to add to the conversation."""
        request = {
            "model": self.model,
            "messages": messages,
            "max_tokens": 16000,
            "reasoning": {"effort": "low"},  # thinking costs money, and every quote gets checked anyway
            # Only companies that don't train on what they're sent.
            "provider": {"data_collection": "deny", "require_parameters": True},
            "stream": True,
        }
        roots = ROOTS if self.root is None else (self.root,)
        self.root, said = first_that_works(
            roots, lambda root: self._listen(f"{root}/chat/completions", request | extras)
        )
        return said

    def _listen(self, path: str, request: dict) -> dict:
        """Put a streamed reply back together."""
        words, calls, ending = "", {}, None
        for event in self.gateway.stream("openrouter", path, json=request):
            if problem := event.get("error"):  # it can still go wrong after a 200
                raise ConnectorError("openrouter", str(problem.get("message"))[:200])
            for choice in event.get("choices", []):
                delta = choice.get("delta") or {}
                words += delta.get("content") or ""
                for piece in delta.get("tool_calls") or []:
                    call = calls.setdefault(piece["index"], {"id": "", "name": "", "arguments": ""})
                    named = piece.get("function") or {}
                    call["id"] = call["id"] or piece.get("id") or ""
                    call["name"] = call["name"] or named.get("name") or ""
                    call["arguments"] += named.get("arguments") or ""
                ending = choice.get("finish_reason") or ending
        if ending not in ("stop", "tool_calls"):
            raise ConnectorError("openrouter", f"no usable reply ({ending})")
        said = {"role": "assistant", "content": words}
        if calls:
            said["tool_calls"] = [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for _, c in sorted(calls.items())
            ]
        return said


def _open(system: str, prompt: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": prompt}]


def _tool(name: str, what_for: str, details: dict) -> dict:
    return {"type": "function", "function": {"name": name, "description": what_for, "parameters": details}}


def _lay_out(passages: list[Passage]) -> str:
    return "\n".join(f"[visit {p.visit}, {p.day}, {p.who}] {p.text}" for p in passages)
