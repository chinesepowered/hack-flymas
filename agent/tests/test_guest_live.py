"""The public demo with real connectors attached, and what happens when they let it down."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from capy import guest
from capy.app import create_app

from .conftest import settings, wait_for

EVERYONE = {"deepgram", "pinecone", "box", "openrouter", "custom_api"}


def visit_rosa(tmp_path, gateway, connected=EVERYONE):
    """Open the demo and hand Capy the recording. Returns the client and the finished visit."""
    gateway.connections = [c for c in gateway.connections if c["provider"] in connected]
    client = TestClient(create_app(settings(tmp_path, gateway.root, guest=True)))
    client.__enter__()
    client.get("/api/me")
    client.post("/api/visits/sample")
    return client, wait_for(client, "pressure")


def assert_the_whole_story_works(client, visit):
    assert (visit["step"], visit["problem"], len(visit["notes"])) == ("ready", None, 7)
    assert [note["title"] for note in visit["set_aside"]] == ["Take lisinopril with food"]
    assert [mix["topic"] for mix in visit["mixed"]] == ["Advil and ibuprofen"], "the clash is the whole point"
    reply = client.post("/api/ask", json={"text": "What did Dr. Okafor say about dizziness?"})
    assert reply.status_code == 200 and reply.json()["quotes"]


def test_guests_use_the_real_deepgram_and_pinecone(tmp_path, gateway):
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    client.post("/api/brief")
    assert gateway.sent("deepgram", "/v1/listen") and gateway.sent("deepgram", "/v2/speak")
    assert gateway.sent("pinecone", "/upsert") and gateway.sent("pinecone", "/search")
    assert visit["stand_ins"] == ["Box", "OpenRouter"]
    client.__exit__()


def test_guests_never_run_a_paid_model_or_touch_the_owners_box_or_workos(tmp_path, gateway):
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    client.post("/api/brief")
    for off_limits in ("openrouter", "box", "workos"):
        assert gateway.sent(off_limits) == [], f"{off_limits} is connected here, and guests still can't use it"
    states = {partner["name"]: partner["state"] for partner in client.get("/api/herd").json()["partners"]}
    assert states == {
        "Deepgram": "connected", "Pinecone": "connected",
        "OpenRouter": "stand-in", "Box": "stand-in", "WorkOS": "stand-in",
    }  # fmt: skip
    client.__exit__()


@pytest.mark.parametrize("change", ["other words", "other speaker"])
def test_if_deepgram_hears_it_differently_the_sample_transcript_steps_in(tmp_path, gateway, monkeypatch, change):
    def misheard(*_):
        swap = {"dizzy": "busy"} if change == "other words" else {}
        return [
            replace(
                u,
                speaker=u.speaker if swap else 1 - u.speaker,
                words=tuple(replace(w, text=swap.get(w.text, w.text)) for w in u.words),
            )
            for u in guest.heard("pressure")
        ]

    monkeypatch.setattr("capy.deepgram.transcribe", misheard)
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    assert "Deepgram" in visit["stand_ins"]
    client.__exit__()


def test_the_clash_is_found_even_while_pinecone_is_still_indexing(tmp_path, gateway):
    gateway.still_indexing = True
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    client.__exit__()


def test_one_hiccup_from_the_gateway_goes_unnoticed(tmp_path, gateway):
    gateway.hiccups = ["pinecone"]
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    assert visit["stand_ins"] == ["Box", "OpenRouter"], "Pinecone answered the second time"
    client.__exit__()


def test_when_pinecone_is_down_nobody_waits_for_it_again_and_again(tmp_path, gateway):
    gateway.down = {"pinecone"}
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    assert "Pinecone" in visit["stand_ins"]
    assert len(gateway.sent("pinecone")) <= 4, "two tries at startup, two for the visit, none for each search"
    client.__exit__()


@pytest.mark.parametrize("down", [{"pinecone"}, {"deepgram"}, {"pinecone", "deepgram"}])
def test_a_partner_failing_never_stops_a_guest(tmp_path, gateway, down):
    gateway.down = down
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    names = {"pinecone": "Pinecone", "deepgram": "Deepgram"}
    assert {names[name] for name in down} <= set(visit["stand_ins"]), "and the page says who was covered for"
    client.__exit__()


def test_a_busy_day_switches_to_stand_ins_instead_of_using_up_the_credit(tmp_path, gateway, monkeypatch):
    monkeypatch.setattr(guest, "A_DAY", dict.fromkeys(guest.A_DAY, 0))
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    assert gateway.sent("deepgram") == []
    client.__exit__()
