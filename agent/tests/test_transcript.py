"""The check that keeps Capy honest."""

import pytest

from capy.guest import heard
from capy.transcript import Utterance, Word, locate, unsaid_numbers

PRESSURE = heard("pressure")


def test_finds_the_moment_something_was_said():
    span = locate("no ibuprofen while you're on this", PRESSURE)
    assert span.text == "No ibuprofen while you're on this."
    assert 27 < span.start < span.end < 30
    assert span.speaker == 0


@pytest.mark.parametrize(
    "quote",
    [
        "take lisinopril with food",  # nobody said it
        "start lisinopril once a day",  # skips the dose in the middle
        "lisinopril, 20 milligrams, once a day",  # right medicine, wrong dose
        "Got it. Good. I'll see you back",  # two people, stitched together
        "Alright.",  # real, but proves nothing
        "",
    ],
)
def test_will_not_accept_words_that_were_not_said(quote):
    assert locate(quote, PRESSURE) is None


@pytest.mark.parametrize(
    "quote", ["start lisinopril, ten milligrams", "start lisinopril 10 mg once a day", "a blood test in 2 weeks"]
)
def test_the_same_words_spelled_another_way_still_count(quote):
    assert locate(quote, PRESSURE)


def test_different_units_are_never_the_same():
    assert locate("start lisinopril 10 mcg once a day", PRESSURE) is None


def test_spacing_and_punctuation_do_not_matter():
    said = "Take 10mg, twice a day \u2014 that's 1,000 a week."
    words = tuple(Word(w, i, i + 1) for i, w in enumerate(said.split()))
    line = [Utterance(0, 0, 9, said, words)]
    assert locate("take 10 mg twice a day", line)
    assert locate("that\u2019s 1000 a week", line)


@pytest.mark.parametrize(
    ("claim", "quote", "unsaid"),
    [
        ("Take lisinopril 10 mg", "lisinopril, 10 milligrams", []),
        ("Take lisinopril 20 mg", "lisinopril, 10 milligrams", ["20"]),
        ("Blood test in 2 weeks", "a blood test in two weeks", []),
        ("Take 2.5 mg", "two point five, so 2.5 milligrams", []),
        ("Take 1 pill", "take the pill", ["1"]),
        ("Take twenty mg", "lisinopril, 10 milligrams", ["20"]),
        ("One thing to watch", "if you feel dizzy", []),
    ],
)
def test_every_number_has_to_be_in_the_quote(claim, quote, unsaid):
    assert unsaid_numbers(claim, quote) == unsaid
