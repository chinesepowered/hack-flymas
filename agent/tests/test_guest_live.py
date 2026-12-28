"""The public demo with real connectors attached, and what happens when they let it down."""

import pytest
from fastapi.testclient import TestClient

from capy import guest
from capy.app import create_app

from .conftest import settings, wait_for

EVERYONE = {"deepgram", "pinecone", "box", "anthropic", "custom_api"}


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


def test_with_everything_connected_guests_use_the_real_partners(tmp_path, gateway):
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    assert {"deepgram", "pinecone", "anthropic"} <= {r["service"] for r in gateway.requests}
    assert visit["stand_ins"] == ["Box"]
    client.__exit__()


def test_guests_never_touch_the_owners_box_or_workos(tmp_path, gateway):
    client, _ = visit_rosa(tmp_path, gateway)
    assert gateway.sent("box") == [] and gateway.sent("workos") == []
    states = {partner["name"]: partner["state"] for partner in client.get("/api/herd").json()["partners"]}
    assert (states["Deepgram"], states["Box"], states["WorkOS"]) == ("connected", "stand-in", "stand-in")
    client.__exit__()


def test_the_clash_is_found_even_while_pinecone_is_still_indexing(tmp_path, gateway):
    gateway.still_indexing = True
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    client.__exit__()


def test_the_free_setup_without_claude(tmp_path, gateway):
    client, visit = visit_rosa(tmp_path, gateway, {"deepgram", "pinecone"})
    assert_the_whole_story_works(client, visit)
    assert visit["stand_ins"] == ["Box", "Claude", "Deepgram"], "sample notes only fit the sample transcript"
    client.post("/api/brief")
    assert gateway.sent("deepgram", "/v2/speak") and gateway.sent("pinecone", "/search")
    client.__exit__()


@pytest.mark.parametrize("down", [{"anthropic"}, {"pinecone"}, {"deepgram"}, {"anthropic", "pinecone", "deepgram"}])
def test_a_partner_failing_never_stops_a_guest(tmp_path, gateway, down):
    gateway.down = down
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    names = {"anthropic": "Claude", "pinecone": "Pinecone", "deepgram": "Deepgram"}
    assert {names[name] for name in down} <= set(visit["stand_ins"]), "and the page says who was covered for"
    client.__exit__()


def test_a_busy_day_switches_to_stand_ins_instead_of_running_up_a_bill(tmp_path, gateway, monkeypatch):
    monkeypatch.setattr(guest, "A_DAY", dict.fromkeys(guest.A_DAY, 0))
    client, visit = visit_rosa(tmp_path, gateway)
    assert_the_whole_story_works(client, visit)
    assert gateway.sent("anthropic") == [] and gateway.sent("deepgram") == []
    client.__exit__()
