"""The real code path: every connector, sign-in and the morning job, against the fake gateway."""

import time
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from capy import cli, deepgram, guest
from capy.app import Capy, create_app

from .conftest import add_visit, settings, sign_in


@pytest.fixture
def rosa(live, gateway):
    assert sign_in(live, gateway) == "/"
    return live


def test_a_visit_goes_through_every_partner(rosa, gateway):
    add_visit(rosa, "knee", weeks_ago=4)
    visit = add_visit(rosa, "pressure")
    assert (visit["step"], visit["problem"]) == ("ready", None)
    assert [note["title"] for note in visit["set_aside"]] == ["Take lisinopril with food"]
    assert visit["mixed"][0]["topic"] == "Advil and ibuprofen"
    assert visit["box_link"].startswith("https://app.box.com/folder/")

    listen = gateway.sent("deepgram", "/v1/listen")[-1]["query"]
    assert listen["model"] == ["nova-3-medical"]
    assert listen["diarize_model"] == ["latest"]
    assert listen["mip_opt_out"] == ["true"]
    assert listen["keyterm"] == ["Advil"], "medicines from earlier visits should be passed as hints"

    folder = next(i for i, name in gateway.folders.items() if name.endswith("Blood pressure check, Dr. Okafor"))
    assert {name for parent, name in gateway.files.values() if parent == folder} == {
        "Visit notes.md", "Transcript.txt", "Recording.mp3",
    }  # fmt: skip


def test_no_request_ever_carries_a_key(rosa, gateway):
    add_visit(rosa, "knee")
    rosa.post("/api/ask", json={"text": "Is Advil OK?"})
    rosa.post("/api/brief")
    assert {r["service"] for r in gateway.requests} == {"deepgram", "pinecone", "box", "openrouter", "workos"}
    for request in gateway.requests:
        assert not {"authorization", "x-api-key", "api-key"} & request["headers"].keys()


def test_memory_only_searches_the_visits_you_still_have(rosa, gateway):
    knee, _ = add_visit(rosa, "knee", weeks_ago=4), add_visit(rosa, "pressure")
    rosa.delete(f"/api/visits/{knee['id']}")
    assert knee["id"] not in {d["visit"] for d in gateway.documents.values()}
    rosa.post("/api/ask", json={"text": "What about dizziness?"})
    assert knee["id"] not in gateway.sent("pinecone", "/search")[-1]["json"]["filter"]["visit"]["$in"]


def test_asking_searches_then_answers_with_a_quote_you_can_play(rosa, gateway):
    add_visit(rosa, "pressure")
    reply = rosa.post("/api/ask", json={"text": "What if I feel dizzy?"}).json()
    assert reply["quotes"][0]["quote"] == "If you feel dizzy when you stand up, call the office."
    assert gateway.sent("pinecone", "/search")[-1]["json"]["score_by"] == [
        {"type": "text", "fields": ["text"], "query": "dizzy"},
        {"type": "embed", "fields": ["text"], "query": "dizzy"},
    ]


def test_a_question_can_be_spoken(rosa):
    heard = rosa.post("/api/hear", files={"audio": ("q", b"webm", "audio/webm;codecs=opus")}).json()
    assert heard["text"] == "What did they say about dizziness?"


def test_a_partner_being_down_does_not_lose_the_notes(rosa, gateway):
    gateway.down = {"box"}
    visit = add_visit(rosa, "pressure")
    assert visit["step"] == "ready" and len(visit["notes"]) == 7
    assert visit["problem"] == "This visit isn't in your Box folder yet."
    gateway.down = set()
    rosa.app.state.capy.home.catch_up()
    assert rosa.get(f"/api/visits/{visit['id']}").json()["problem"] is None


@pytest.mark.parametrize("start", ["/v1", "/api/v1", ""])
def test_openrouter_is_found_wherever_the_gateway_puts_it(rosa, gateway, start):
    gateway.openrouter_starts_at = start
    assert add_visit(rosa, "pressure")["step"] == "ready"
    before = len(gateway.sent("openrouter"))
    rosa.post("/api/ask", json={"text": "What about dizziness?"})
    assert {r["path"] for r in gateway.sent("openrouter")[before:]} == {f"{start}/chat/completions"}, "and remembered"


def test_the_model_can_fumble_a_tool_and_try_again(rosa, gateway):
    visit = add_visit(rosa, "pressure")["id"]
    search, answer = {"name": "search_visits", "arguments": {"query": "dizzy"}}, gateway.answer(visit)
    gateway.turns = [
        [{"name": "look_it_up", "arguments": {}}],  # no such tool
        [{"name": "search_visits", "arguments": {"words": "dizzy"}}],  # wrong details
        [search, {"name": "answer", "arguments": {"answer": "A guess", "quotes": [], "heard": True}}],  # too soon
        [],  # just talks
        [{"name": "answer", "arguments": answer}],
    ]
    reply = rosa.post("/api/ask", json={"text": "What if I feel dizzy?"}).json()
    assert reply["answer"] == "Call the office." and reply["quotes"]
    assert gateway.turns == []


def test_the_brief_is_read_a_few_sentences_at_a_time_in_order(rosa, gateway):
    add_visit(rosa, "knee", weeks_ago=4)
    add_visit(rosa, "pressure")
    brief = rosa.post("/api/brief").json()
    read = [r["json"]["text"] for r in gateway.sent("deepgram", "/v2/speak")]
    assert len(read) > 3 and all(len(part) <= deepgram.A_BREATH + 60 for part in read)
    assert deepgram._breaths(brief["text"]) == sorted(read, key=brief["text"].index)
    assert " ".join(deepgram._breaths(brief["text"])) == brief["text"], "nothing lost, nothing out of order"
    assert not any(part.endswith("Dr.") for part in read), "a name shouldn't be cut in half"


def test_a_model_that_never_answers_is_stopped(rosa, gateway):
    add_visit(rosa, "pressure")
    gateway.turns = [[{"name": "todays_list", "arguments": {}}] for _ in range(20)]
    reply = rosa.post("/api/ask", json={"text": "What now?"})
    assert reply.status_code == 502 and "OpenRouter" in reply.json()["detail"]
    assert len(gateway.turns) == 12, "eight tries is plenty"


def test_two_visits_added_back_to_back_are_still_compared(rosa, gateway):
    gateway.still_indexing = True
    add_visit(rosa, "knee", weeks_ago=4)
    assert add_visit(rosa, "pressure")["mixed"], "the first visit isn't searchable in Pinecone yet"


def test_pinecone_being_down_does_not_hide_a_clash(rosa, gateway):
    add_visit(rosa, "knee", weeks_ago=4)
    gateway.down = {"pinecone"}
    visit = add_visit(rosa, "pressure")
    assert visit["mixed"] and "again in the morning" in visit["problem"]
    gateway.down = set()
    rosa.app.state.capy.home.catch_up()
    assert rosa.get(f"/api/visits/{visit['id']}").json()["problem"] is None
    assert visit["id"] in {document["visit"] for document in gateway.documents.values()}


def test_if_capy_cannot_hear_it_says_so_and_keeps_the_recording(rosa, gateway):
    gateway.down = {"deepgram"}
    visit = add_visit(rosa, "pressure")
    assert (visit["step"], visit["problem"]) == ("stuck", "Capy couldn't get through to Deepgram.")
    assert rosa.get(f"/api/visits/{visit['id']}/audio").content == guest.recording("pressure")


# ---- The front door ----


@pytest.mark.parametrize(
    "path", ["/api/today", "/api/visits", "/api/visits/x", "/api/visits/x/audio", "/api/herd", "/api/brief/audio"]
)
def test_nothing_is_visible_without_signing_in(live, path):
    assert live.get(path).status_code == 401
    assert live.get("/api/me").json()["signed_in"] is False


def test_sign_in_uses_pkce_and_checks_the_state(live, gateway):
    door = live.get("/auth/login", follow_redirects=False).headers["location"]
    asked = parse_qs(urlsplit(door).query)
    assert asked["code_challenge_method"] == ["S256"] and asked["organization_id"] == ["org_herd"]
    forged = live.get("/auth/callback?code=abc&state=forged", follow_redirects=False)
    assert forged.headers["location"] == "/?door=try-again"
    assert gateway.sent("workos") == []


def test_a_stranger_with_a_real_account_is_turned_away(live, gateway):
    assert sign_in(live, gateway, "user_stranger") == "/?door=not-in-herd"
    assert live.get("/api/today").status_code == 401


def test_a_helper_can_look_and_tick_but_not_add_or_forget(live, gateway):
    sign_in(live, gateway)
    visit = add_visit(live, "knee")
    sign_in(live, gateway, "user_mina")
    note = live.get("/api/today").json()["list"][0]
    assert live.post(f"/api/notes/{note['id']}/tick", json={"done": True}).status_code == 200
    assert live.delete(f"/api/visits/{visit['id']}").status_code == 403
    files = {"audio": ("a.mp3", b"x", "audio/mpeg")}
    assert live.post("/api/visits", files=files, data={"day": "2026-01-01", "agreed": "true"}).status_code == 403
    assert live.post("/api/herd", json={"email": "a@example.com"}).status_code == 403


def test_someone_removed_from_the_herd_loses_access(live, gateway, monkeypatch):
    sign_in(live, gateway, "user_mina")
    assert live.get("/api/today").status_code == 200
    del gateway.members["user_mina"]
    later = time.time() + 700
    monkeypatch.setattr(time, "time", lambda: later)
    assert live.get("/api/today").status_code == 401


def test_the_owner_can_invite_a_helper(rosa, gateway):
    assert rosa.post("/api/herd", json={"email": "mina@example.com"}).status_code == 201
    assert gateway.sent("workos", "/invitations")[0]["json"] == {
        "email": "mina@example.com", "organization_id": "org_herd", "role_slug": "member",
    }  # fmt: skip
    assert rosa.post("/api/herd", json={"email": "not an email"}).status_code == 422


def test_the_audit_log_says_who_looked_but_nothing_about_health(rosa, gateway):
    add_visit(rosa, "pressure")
    for _ in range(3):
        rosa.get(f"/api/visits/{rosa.get('/api/visits').json()[0]['id']}/audio")
    actions = [event["event"]["action"] for event in gateway.events]
    assert actions.count("recording.played") == 1, "three clips from one visit is one look"
    assert {"visit.added", "visit.opened"} <= set(actions)
    assert not any(word in str(gateway.events) for word in ("lisinopril", "Blood pressure", "Okafor"))


def test_audit_events_wait_until_workos_is_back(rosa, gateway):
    gateway.down = {"workos"}
    add_visit(rosa, "knee")
    assert gateway.events == []
    gateway.down = set()
    rosa.app.state.capy.send_looks()
    assert gateway.events


# ---- Adding a recording ----


@pytest.mark.parametrize(
    ("kind", "size", "data", "status"),
    [
        ("audio/mpeg", 10, {"day": "2026-01-01"}, 400),  # nobody asked the clinician
        ("application/pdf", 10, {"day": "2026-01-01", "agreed": "true"}, 415),
        ("audio/mpeg", 31 * 1024 * 1024, {"day": "2026-01-01", "agreed": "true"}, 413),
        ("audio/mpeg", 10, {"day": "2999-01-01", "agreed": "true"}, 400),
    ],
)
def test_recordings_that_are_refused(rosa, kind, size, data, status):
    assert rosa.post("/api/visits", files={"audio": ("a", b"x" * size, kind)}, data=data).status_code == status


# ---- The morning ----


def test_the_morning_job_picks_up_box_recordings_and_reads_the_day(tmp_path, gateway, capsys):
    gateway.inbox = [
        {"type": "file", "id": "77", "name": "physio.m4a", "content_created_at": "2026-12-01T09:00:00-08:00"}
    ]
    capy = Capy(settings(tmp_path, gateway.root))
    assert cli.morning(capy) == 0
    (visit,) = capy.home.visits()
    assert (visit["title"], visit["day"]) == ("Knee physio", "2026-12-01")
    assert capy.home.brief()["audio"]
    speech = gateway.sent("deepgram", "/v2/speak")[-1]
    assert speech["query"]["expressivity"] == ["-1"]
    read = [r["json"]["text"] for r in gateway.sent("deepgram", "/v2/speak")]
    assert any(part.startswith("Good morning") for part in read) and any("Take it slow" in part for part in read)
    cli.morning(capy)
    assert len(capy.home.visits()) == 1, "the same recording shouldn't be picked up twice"


def test_setup_and_check(tmp_path, gateway, capsys):
    capy = Capy(settings(tmp_path, gateway.root))
    assert cli.check(capy) == 0
    assert cli.set_up(capy) == 0
    assert gateway.index and len(gateway.sent("workos", "/schemas")) == 6
    assert "0/Checkup Capy" in gateway.folders.values()


def test_a_connector_that_is_not_shared_is_explained(tmp_path, gateway, capsys):
    gateway.restricted = [c for c in gateway.connections if c["provider"] == "box"]
    gateway.connections = [c for c in gateway.connections if c["provider"] not in ("box", "deepgram")]
    assert cli.check(Capy(settings(tmp_path, gateway.root))) == 1
    told = capsys.readouterr().out
    assert "set up, but this Sprite isn't on its access list" in told
    assert "not set up (needed)" in told


def test_a_partner_can_also_be_a_custom_api_connector(tmp_path, gateway):
    gateway.connections[0] = {
        "provider": "custom_api",
        "id": "conn_dg",
        "provider_info": {"base_url": "https://api.deepgram.com"},
    }
    capy = Capy(settings(tmp_path, gateway.root))
    assert capy.gateway.bases["deepgram"].endswith("/custom_api/conn_dg")
    assert capy.gateway.bases["workos"].endswith("/custom_api/conn_wos")


def test_without_pinecone_or_box_it_still_works_on_the_sprite(tmp_path, gateway):
    gateway.connections = [c for c in gateway.connections if c["provider"] not in ("box", "pinecone")]
    with TestClient(create_app(settings(tmp_path, gateway.root))) as client:
        sign_in(client, gateway)
        visit = add_visit(client, "pressure")
        assert (visit["step"], visit["problem"], visit["box_link"]) == ("ready", None, None)
