"""What was said, who said it and when. Also the check that keeps Capy honest.

A note only counts if its words are really in the recording. `locate` finds them, and the times it
returns are what let you tap a note and hear the clinician say it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NUMBER_WORDS = {
    word: str(value)
    for value, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen twenty".split()
    )
} | {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "ninety": "90", "hundred": "100"}

UNITS = {"mg": "milligrams", "mcg": "micrograms", "ml": "milliliters"} | {
    f"{unit}": f"{unit}s" for unit in ("milligram", "microgram", "milliliter")
}

SHORTEST_QUOTE = 3  # words. "Okay" is in every recording and proves nothing.


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Utterance:
    speaker: int
    start: float
    end: float
    text: str
    words: tuple[Word, ...]


@dataclass(frozen=True)
class Span:
    start: float
    end: float
    speaker: int
    text: str  # as it appears in the transcript


def tokens(text: str) -> list[str]:
    """Lowercase words and numbers, so punctuation and '10mg' versus '10 mg' don't matter."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", text.lower().replace("\u2019", "'"))
    return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+(?:'[^\W\d_]+)?", text)


def spoken(text: str) -> list[str]:
    """Tokens in one spelling, because "ten milligrams" can be written down as "10 mg"."""
    return [(NUMBER_WORDS | UNITS).get(token, token) for token in tokens(text)]


def locate(quote: str, utterances: list[Utterance]) -> Span | None:
    """Find the quote word for word, said by one person. None means nobody said it."""
    wanted = spoken(quote)
    if len(wanted) < SHORTEST_QUOTE:
        return None
    heard = [
        (token, utterance.speaker, word)
        for utterance in utterances
        for word in utterance.words
        for token in spoken(word.text)
    ]
    for i in range(len(heard) - len(wanted) + 1):
        window = heard[i : i + len(wanted)]
        if [token for token, _, _ in window] == wanted and len({speaker for _, speaker, _ in window}) == 1:
            words = list(dict.fromkeys(word for _, _, word in window))
            return Span(words[0].start, words[-1].end, window[0][1], " ".join(word.text for word in words).rstrip(",;"))
    return None


def unsaid_numbers(claim: str, quote: str) -> list[str]:
    """Numbers in a note that aren't in the words it quotes. A wrong dose is the worst mistake to make."""
    said = {NUMBER_WORDS.get(token, token) for token in tokens(quote)}
    # "One" is left alone, because people say "one thing to watch" as often as "one pill".
    claimed = [NUMBER_WORDS.get(token, token) if token != "one" else token for token in tokens(claim)]
    return [token for token in claimed if token[0].isdigit() and token not in said]
