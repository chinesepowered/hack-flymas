"""Rosa's story, start to finish, with nothing connected."""

from datetime import timedelta

import pytest

from capy import guest
from capy.gateway import Gateway
from capy.scribe import Answer, Quote
from capy.settings import Settings
from capy.store import Store

from .conftest import wait_for


@pytest.fixture
def rosa(visitor):
    """After both visits."""
    assert visitor.post("/api/visits/sample").status_code == 201
    wait_for(visitor, "pressure")
    return visitor


def test_the_story_starts_with_only_the_physio(visitor):
    today = visitor.get("/api/today").json()
    assert [note["title"] for note in today["list"]] == ["Ice your knee for 15 minutes", "Do 10 straight leg raises"]
    assert today["mixed"] == []
    assert visitor.get("/api/me").json()["waiting"] is True


def test_every_note_shown_is_backed_by_the_recording(rosa):
    visit = rosa.get("/api/visits/pressure").json()
    assert len(visit["notes"]) == 7
    assert all(note["start"] < note["end"] for note in visit["notes"])


def test_a_note_nobody_said_is_set_aside_and_never_listed(rosa):
    visit = rosa.get("/api/visits/pressure").json()
    assert [note["title"] for note in visit["set_aside"]] == ["Take lisinopril with food"]
    today = rosa.get("/api/today").json()
    assert "Take lisinopril with food" not in str(today)
    assert "with food" not in rosa.get("/api/visits/pressure/notes.md").text


def test_two_clinicians_who_disagree_are_put_side_by_side(rosa):
    (mix,) = rosa.get("/api/today").json()["mixed"]
    assert (mix["earlier"]["clinician"], mix["earlier"]["quote"]) == ("Priya", "Advil is fine. Just take it with food.")
    assert (mix["newer"]["clinician"], mix["newer"]["quote"]) == ("Dr. Okafor", "No ibuprofen while you're on this.")
    rosa.post(f"/api/mixed/{mix['id']}/sorted")
    assert rosa.get("/api/today").json()["mixed"] == []


def test_dates_are_worked_out_from_the_day_of_the_visit(rosa):
    coming = {note["title"]: note["in_days"] for note in rosa.get("/api/today").json()["coming"]}
    assert coming == {"Get a blood test": 14, "See Priya again": 28, "See Dr. Okafor again": 42}


def test_ticks_last_for_the_day(rosa, monkeypatch):
    note = rosa.get("/api/today").json()["list"][0]
    rosa.post(f"/api/notes/{note['id']}/tick", json={"done": True})
    assert rosa.get("/api/today").json()["list"][0]["done"] is True
    tomorrow = rosa.app.state.capy.settings.today() + timedelta(days=1)
    monkeypatch.setattr(Settings, "today", lambda self: tomorrow)
    assert rosa.get("/api/today").json()["list"][0]["done"] is False


def test_a_one_off_job_stays_done(rosa, monkeypatch):
    test = next(note for note in rosa.get("/api/today").json()["coming"] if note["title"] == "Get a blood test")
    rosa.post(f"/api/notes/{test['id']}/tick", json={"done": True})
    later = rosa.app.state.capy.settings.today() + timedelta(days=20)
    monkeypatch.setattr(Settings, "today", lambda self: later)
    today = rosa.get("/api/today").json()
    assert "Get a blood test" not in [note["title"] for note in today["list"] + today["coming"]]


def test_capy_says_when_it_did_not_hear_something(rosa):
    reply = rosa.post("/api/ask", json={"text": "How much will the blood test cost?"}).json()
    assert reply["heard"] is False
    you, capy = {"who": "You", "text": "How much will the blood test cost?"}, {"who": "Capy", "text": reply["answer"]}
    rosa.post("/api/ask", json={"text": "Save it for next time", "so_far": [you, capy]})
    assert [q["text"] for q in rosa.get("/api/today").json()["questions"]] == ["How much will the blood test cost?"]


def test_the_brief_mentions_the_mismatch(rosa):
    words = rosa.post("/api/brief").json()["text"]
    assert words.startswith("Good morning, Rosa. Four things for today. Take lisinopril 10 mg.")
    assert "Priya and Dr. Okafor said different things about Advil and ibuprofen" in words


def test_guests_have_separate_households(visitor):
    visitor.post("/api/visits/sample")
    wait_for(visitor, "pressure")
    visitor.cookies.clear()
    visitor.get("/api/me")
    assert [visit["id"] for visit in visitor.get("/api/visits").json()] == ["knee"]


def test_guests_cannot_leave_a_real_recording(visitor):
    files = {"audio": ("me.mp3", b"private", "audio/mpeg")}
    assert visitor.post("/api/visits", files=files, data={"day": "2026-12-01", "agreed": "true"}).status_code == 403


# ---- When the language model gets it wrong ----


@pytest.fixture
def household(tmp_path):
    settings = Settings(tmp_path, True, "", "UTC", "http://127.0.0.1:9", "", "", "", "", tmp_path)
    return guest.GuestHouse(settings, Gateway(settings.gateway)).welcome(Store(tmp_path / "rosa"))


def draft_with(household, **changes):
    """Process Dr. Okafor's visit, with the first note changed."""
    first = guest.PRESSURE.notes[0].model_copy(update=changes)
    notes = guest.PRESSURE.model_copy(update={"notes": [first]})
    household.helpers.scribe.notes = lambda utterances, day: notes
    household.process(
        household.add(guest.recording("pressure"), "audio/mpeg", household.settings.today(), "Rosa", "pressure")
    )
    return household.visit("pressure")


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"title": "Take lisinopril 20 mg"}, "The number 20 isn't in the words Capy heard."),
        ({"detail": "2 pills in the morning."}, "The number 2 isn't in the words Capy heard."),
        ({"medicine": "metformin"}, "The words Capy heard don't mention metformin."),
        ({"quote": "My knee's still a bit sore", "medicine": "", "title": "Rest your knee"}, "The clinician wasn't the one who said this."),
        ({"quote": "start lisinopril, ten milligrams, twice a day"}, "Capy couldn't find anyone saying this in the recording."),
    ],
)  # fmt: skip
def test_mistakes_are_set_aside_with_a_reason(household, changes, reason):
    visit = draft_with(household, **changes)
    assert visit["notes"] == []
    assert visit["set_aside"][0]["why"] == reason


def test_a_mismatch_needs_both_sides_on_tape(household):
    invented = guest.ADVIL.model_copy(update={"earlier_quote": "Take as much Advil as you like"})
    household.helpers.scribe.mismatches = lambda new, earlier: [invented]
    draft_with(household)
    assert household.mixed() == []


def test_an_invented_quote_never_reaches_an_answer(household):
    made_up = Answer(answer="Take two.", quotes=[Quote(visit="knee", words="take two Advil every hour")], heard=True)
    household.helpers.scribe.ask = lambda *_: made_up
    reply = household.ask("How much Advil?", [], "Rosa")
    assert "Take two" not in reply["answer"]
    assert reply["quotes"] == [] and reply["heard"] is False


def test_a_number_nobody_said_is_dropped_from_an_answer(household):
    draft_with(household)
    real = Quote(visit="pressure", words="start lisinopril, 10 milligrams")
    for claim, shown in (("Take 20 mg.", "Here's what was said."), ("Take 10 mg.", "Take 10 mg.")):
        household.helpers.scribe.ask = lambda *_, claim=claim: Answer(answer=claim, quotes=[real], heard=True)
        reply = household.ask("How much?", [], "Rosa")
        assert (reply["answer"], reply["quotes"][0]["quote"]) == (shown, "start lisinopril, 10 milligrams")


def test_forgetting_a_visit_leaves_nothing_behind(household):
    draft_with(household)
    audio = household.audio("pressure")
    household.forget("pressure")
    assert not audio.exists()
    for table in ("visits", "utterances", "notes", "passages", "mixed"):
        assert "lisinopril" not in str(household.store.rows(f"SELECT * FROM {table}"))


def test_an_interrupted_visit_is_picked_up_again(household):
    household.add(guest.recording("pressure"), "audio/mpeg", household.settings.today(), "Rosa", "pressure")
    household.store.run("UPDATE visits SET step = 'writing' WHERE id = 'pressure'")
    guest.GuestHouse(household.settings, Gateway("")).welcome(Store(household.store.folder)).catch_up()
    assert household.visit("pressure")["step"] == "ready"


@pytest.mark.parametrize("who", ["Dr. Okafor", "doctor Okafor", "the doctor"])
def test_a_spoken_question_works_like_a_typed_one(rosa, who):
    reply = rosa.post("/api/ask", json={"text": f"What did {who} say about dizziness?"}).json()
    assert (reply["answer"], reply["heard"]) == ("Here's what was said.", True)
