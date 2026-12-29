"""Deepgram: Capy's ears and voice."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from .gateway import Gateway
from .transcript import Utterance, Word

A_BREATH = 110  # characters to read out per request. Deepgram takes up to 2,000.
READERS = 6
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\bDr\.)(?<!\bMr\.)(?<!\bMs\.)(?<!\bMrs\.)\s+")


def transcribe(gateway: Gateway, audio: bytes, content_type: str, medicines: list[str]) -> list[Utterance]:
    """Who said what, and when. Medicines from earlier visits are passed as hints, so Capy gets better at yours."""
    params = [
        ("model", "nova-3-medical"),
        ("smart_format", "true"),
        ("diarize_model", "latest"),
        ("utterances", "true"),
        ("mip_opt_out", "true"),  # keep health recordings out of model training
        *(("keyterm", name) for name in medicines[:40]),
    ]
    body = gateway.call(
        "deepgram", "POST", "v1/listen", params=params, content=audio, headers={"Content-Type": content_type}
    ).json()
    return [
        Utterance(
            speaker=heard.get("speaker", 0),
            start=heard["start"],
            end=heard["end"],
            text=heard["transcript"],
            words=tuple(Word(w.get("punctuated_word", w["word"]), w["start"], w["end"]) for w in heard["words"]),
        )
        for heard in body["results"].get("utterances", [])
        if heard["transcript"].strip()
    ]


def hear_question(gateway: Gateway, audio: bytes, content_type: str) -> str:
    params = {"model": "nova-3-medical", "smart_format": "true", "mip_opt_out": "true"}
    body = gateway.call(
        "deepgram", "POST", "v1/listen", params=params, content=audio, headers={"Content-Type": content_type}
    ).json()
    return body["results"]["channels"][0]["alternatives"][0]["transcript"].strip()


def speak(gateway: Gateway, text: str, voice: str) -> bytes:
    """Read something aloud as MP3, turned one step towards the calm end. Capybaras don't rush.

    The voice takes nearly as long to make as it does to hear, so a few sentences are read side by side.
    """
    params = {"model": voice, "expressivity": "-1", "mip_opt_out": "true"}

    def read(part: str) -> bytes:
        return gateway.call("deepgram", "POST", "v2/speak", params=params, json={"text": part}).content

    with ThreadPoolExecutor(READERS) as readers:
        return b"".join(readers.map(read, _breaths(text)))


def _breaths(text: str) -> list[str]:
    """Whole sentences, a few at a time."""
    parts = [""]
    for sentence in SENTENCE_END.split(text.strip()):
        if parts[-1] and len(parts[-1]) + len(sentence) >= A_BREATH:
            parts.append("")
        parts[-1] = f"{parts[-1]} {sentence}".strip()
    return [part for part in parts if part]
