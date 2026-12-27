"""Deepgram: Capy's ears and voice."""

from __future__ import annotations

import re

from .gateway import Gateway
from .transcript import Utterance, Word

SPEECH_LIMIT = 2000  # characters per Flux TTS request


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
    """Read something aloud as MP3, turned one step towards the calm end. Capybaras don't rush."""
    params = {"model": voice, "expressivity": "-1", "mip_opt_out": "true"}
    return b"".join(
        gateway.call("deepgram", "POST", "v2/speak", params=params, json={"text": part}).content
        for part in _split(text)
    )


def _split(text: str) -> list[str]:
    parts = [""]
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        if len(parts[-1]) + len(sentence) + 1 > SPEECH_LIMIT:
            parts.append("")
        parts[-1] = f"{parts[-1]} {sentence}".strip()
    return [part[:SPEECH_LIMIT] for part in parts if part]
