"""A stand-in for http://sprite.internal/v1/gateway and the five services behind it.

It answers in the shapes each service documents, keeps every request, and refuses anything the real
gateway wouldn't like. Above all, any request that carries a credential.
"""

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from capy import guest

CONNECTIONS = [
    {"provider": "deepgram", "id": "conn_dg"},
    {"provider": "pinecone", "id": "conn_pc"},
    {"provider": "box", "id": "conn_box"},
    {"provider": "openrouter", "id": "conn_or"},
    {"provider": "custom_api", "id": "conn_wos", "provider_account_name": "workos"},
]


class FakeGateway:
    def __init__(self):
        self.requests: list[dict] = []
        self.connections = [dict(c) for c in CONNECTIONS]
        self.restricted: list[dict] = []
        self.index = False
        self.documents: dict[str, dict] = {}
        self.folders = {"0": "All Files"}
        self.files: dict[str, tuple[str, str]] = {}
        self.inbox: list[dict] = []
        self.events: list[dict] = []
        self.members = {"user_rosa": "admin", "user_mina": "member"}
        self.signing_in = "user_rosa"
        self.down: set[str] = set()
        self.openrouter_starts_at = "/v1"  # Fly.io doesn't document which part of the path the gateway fills in
        self.turns: list[list[dict]] = []  # what the model does next, if a test wants something unusual
        self.hiccups: list[str] = []  # services whose next request goes wrong, once
        self.still_indexing = False  # Pinecone takes up to a minute before new documents can be found
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.root = f"http://127.0.0.1:{self.server.server_port}/v1/gateway"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def sent(self, service: str, path: str = "") -> list[dict]:
        return [r for r in self.requests if r["service"] == service and path in r["path"]]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # ---- Services. Each returns (status, body) or (status, body, content type) ----

    def deepgram(self, r):
        if r["path"] == "/v1/listen":
            assert r["type"].startswith("audio/"), r["type"]
            assert "diarize" not in r["query"], "deprecated, use diarize_model"
            if "utterances" not in r["query"]:
                said = {"transcript": "What did they say about dizziness?"}
                return 200, {"results": {"channels": [{"alternatives": [said]}]}}
            name = "pressure" if r["body"] == guest.recording("pressure") else "knee"
            heard = [
                {
                    "speaker": u.speaker, "start": u.start, "end": u.end, "transcript": u.text,
                    "words": [
                        {"word": re.sub(r"\W", "", w.text).lower(), "punctuated_word": w.text, "start": w.start, "end": w.end}
                        for w in u.words
                    ],
                }
                for u in guest.heard(name)
            ]  # fmt: skip
            return 200, {"results": {"utterances": [] if r["body"] == b"silence" else heard}}
        if r["path"] == "/v2/speak":
            assert len(r["json"]["text"]) <= 2000
            assert r["query"]["model"][0].startswith("flux-")
            return 200, b"ID3 calm capybara noises", "audio/mpeg"

    def pinecone(self, r):
        assert r["headers"].get("x-pinecone-api-version") == "2026-10"
        if r["path"] == "/indexes/checkup-capy" and r["method"] == "GET":
            return (
                (200, {"name": "checkup-capy", "status": {"ready": True}})
                if self.index
                else (404, {"error": {"message": "not found"}})
            )
        if r["path"] == "/indexes" and r["method"] == "POST":
            self.index = True
            return 201, {"name": r["json"]["name"], "status": {"ready": False}}
        namespace, action = re.fullmatch(
            r"/indexes/checkup-capy/namespaces/([\w-]+)/documents/(\w+)", r["path"]
        ).groups()
        if action == "upsert":
            self.documents |= {d["_id"]: d | {"namespace": namespace} for d in r["json"]["documents"]}
            return 200, {"upserted_count": len(r["json"]["documents"])}
        if action == "delete":
            gone = r["json"]["filter"]["visit"]["$eq"]
            self.documents = {k: d for k, d in self.documents.items() if d["visit"] != gone}
            return 200, {}
        if action == "search":
            assert r["json"]["fusion"] == {"type": "rrf"}, "mixing clause types needs fusion"
            visits = [] if self.still_indexing else r["json"]["filter"]["visit"]["$in"]
            found = [d for d in self.documents.values() if d["visit"] in visits and d["namespace"] == namespace]
            matches = [{"_id": d["_id"], "_score": 0.5} | {f: d[f] for f in r["json"]["include_fields"]} for d in found]
            return 200, {"matches": matches[: r["json"]["top_k"]], "namespace": namespace, "usage": {}}

    def box(self, r):
        if r["path"] == "/upload/files/content":
            assert r["body"].index(b'name="attributes"') < r["body"].index(b'name="file"'), (
                "metadata_after_file_contents"
            )
            attributes = json.loads(re.search(rb'name="attributes"\r\n(?:.*\r\n)*?\r\n(.*?)\r\n--', r["body"]).group(1))
            self.files[f"file{len(self.files)}"] = (attributes["parent"]["id"], attributes["name"])
            return 201, {"total_count": 1, "entries": [{"id": "1"}]}
        if not (path := re.fullmatch(r"/2\.0(/.*)", r["path"])):
            return 404, {"message": "Not Found"}
        path = path.group(1)
        if path == "/folders" and r["method"] == "POST":
            name, parent = r["json"]["name"], r["json"]["parent"]["id"]
            if f"{parent}/{name}" in self.folders.values():
                return 409, {"message": "Item with the same name already exists"}
            self.folders[str(len(self.folders))] = f"{parent}/{name}"
            return 201, {"id": str(len(self.folders) - 1), "type": "folder", "name": name}
        if items := re.fullmatch(r"/folders/(\d+)/items", path):
            inside = [
                {"type": "folder", "id": i, "name": n.split("/", 1)[1]}
                for i, n in self.folders.items()
                if n.startswith(f"{items.group(1)}/")
            ]
            if self.folders[items.group(1)].endswith("/Inbox"):
                inside += self.inbox
            return 200, {"entries": inside, "total_count": len(inside)}
        if path.startswith("/files/"):
            return 200, guest.recording("knee"), "audio/mpeg"
        return 200, {"id": "0"}

    def workos(self, r):
        path = r["path"]
        if path == "/user_management/authenticate":
            assert "client_secret" not in r["json"], "PKCE replaces the secret"
            assert len(r["json"]["code_verifier"]) >= 43
            first = {"user_rosa": "Rosa", "user_mina": "Mina"}.get(self.signing_in)
            return 200, {
                "user": {"id": self.signing_in, "first_name": first, "last_name": None, "email": "someone@example.com"}
            }
        if path == "/user_management/organization_memberships":
            who = r["query"].get("user_id", [None])[0]
            data = [
                {"user_id": u, "organization_id": "org_herd", "status": "active", "role": {"slug": role}}
                for u, role in self.members.items()
                if who in (None, u)
            ]
            return 200, {"object": "list", "data": data}
        if path == "/user_management/users":
            return 200, {
                "data": [
                    {"id": u, "first_name": u[5:].title(), "last_name": None, "email": "x@example.com"}
                    for u in self.members
                ]
            }
        if path == "/user_management/invitations":
            return 201, {"object": "invitation"}
        if path == "/audit_logs/events":
            assert r["headers"].get("idempotency-key")
            self.events.append(r["json"])
            return 201, {"success": True}
        if path.startswith("/audit_logs/actions/"):
            return 201, {"object": "audit_log_schema"}

    def openrouter(self, r):
        if r["path"] != f"{self.openrouter_starts_at}/chat/completions":
            return 404, b"<!DOCTYPE html><title>Not Found</title>", "text/html"
        body = r["json"]
        assert body["model"] == "qwen/qwen4-max"
        assert body["stream"], "a silent request gets dropped after 120 seconds"
        assert body["provider"] == {"data_collection": "deny", "require_parameters": True}, "health data"
        assert not (body.get("tools") and body.get("response_format")), "not every provider takes both at once"
        prompt, system = json.dumps(body["messages"][1:]), body["messages"][0]["content"]
        if body.get("tools"):
            for tool in body["tools"]:
                assert tool["type"] == "function" and tool["function"]["description"]
                _assert_strict(tool["function"]["parameters"])
            return 200, _streamed(tool_calls=self._next_calls(body["messages"])), "text/event-stream"
        wanted = body["response_format"]["json_schema"]
        assert wanted["strict"] is True
        _assert_strict(wanted["schema"])
        if "write down" in system:
            reply = (guest.PRESSURE if "lisinopril" in prompt else guest.KNEE).model_dump(mode="json")
        else:
            earlier = re.search(r"\[visit (\w+),[^\]]*\][^\[]*Advil", prompt)
            pair = guest.ADVIL.model_copy(update={"earlier_visit": earlier.group(1)}) if earlier else None
            reply = {"mismatches": [pair.model_dump()] if pair and "ibuprofen" in prompt else []}
        return 200, _streamed(json.dumps(reply)), "text/event-stream"

    def _next_calls(self, messages: list[dict]) -> list[dict]:
        """Searches once, then answers with whatever self.answer says, unless a test has written its own turns."""
        asked = {c["id"] for m in messages for c in m.get("tool_calls", [])}
        assert asked == {m["tool_call_id"] for m in messages if m["role"] == "tool"}, "every call needs its result"
        if self.turns:
            return self.turns.pop(0)
        if messages[-1]["role"] != "tool":
            return [{"name": "search_visits", "arguments": {"query": "dizzy"}}]
        visit = re.search(r"\[visit (\w+),[^\[]*dizzy", messages[-1]["content"])
        return [{"name": "answer", "arguments": self.answer(visit.group(1) if visit else "")}]

    @staticmethod
    def answer(visit: str) -> dict:
        quotes = [{"visit": visit, "words": "If you feel dizzy when you stand up, call the office"}]
        return {"answer": "Call the office.", "quotes": quotes, "heard": True}

    # ---- Plumbing ----

    def _handler(outer):  # noqa: N805
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do(self):
                url = urlsplit(self.path)
                headers = {k.lower(): v for k, v in self.headers.items()}
                if headers.get("transfer-encoding") == "chunked":
                    body = b""
                    while size := int(self.rfile.readline(), 16):
                        body += self.rfile.read(size)
                        self.rfile.readline()
                    self.rfile.readline()
                else:
                    body = self.rfile.read(int(headers.get("content-length", 0)))
                path = url.path.removeprefix("/v1/gateway")
                if path == "/list":
                    return self.reply(
                        200, {"connections": outer.connections, "restricted": outer.restricted, "available": []}
                    )
                provider, connection, rest = re.fullmatch(r"/(\w+)/(\w+)(/.*)", path).groups()
                service = "workos" if provider == "custom_api" else provider
                kind = headers.get("content-type", "")
                request = {
                    "service": service, "method": self.command, "path": rest, "query": parse_qs(url.query), "headers": headers,
                    "type": kind, "body": body, "json": json.loads(body) if "json" in kind and body else None,
                }  # fmt: skip
                outer.requests.append(request)
                if service in outer.hiccups:
                    outer.hiccups.remove(service)
                    return self.reply(502, {"error": "could not resolve the upstream target"})
                if service in outer.down:
                    return self.reply(503, {"message": "the service is having a nap"})
                if {"authorization", "x-api-key", "api-key"} & headers.keys():
                    return self.reply(400, {"message": "the app sent a credential"})
                try:
                    answer = getattr(outer, service)(request)
                except AssertionError as problem:
                    answer = (400, {"message": str(problem)})
                self.reply(*(answer or (404, {"message": f"nothing at {rest}"})))

            do_GET = do_POST = do_DELETE = do_PUT = do

            def reply(self, status, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_): ...

        return Handler


def _assert_strict(schema: dict) -> None:
    """Strict mode wants every object closed and every field required."""
    for part in (schema, *schema.get("$defs", {}).values()):
        assert part["additionalProperties"] is False, part
        assert set(part.get("required", [])) == set(part["properties"]), part


def _streamed(text: str = "", tool_calls: list[dict] | None = None) -> bytes:
    """Server-sent events the way OpenRouter sends them: keep-alive comments, small pieces, then the usage."""
    pieces = [{"content": text[i : i + 40]} for i in range(0, len(text), 40)]
    for n, call in enumerate(tool_calls or []):
        details = json.dumps(call["arguments"])
        start = {
            "index": n,
            "id": f"call_{id(call)}_{n}",
            "type": "function",
            "function": {"name": call["name"], "arguments": ""},
        }
        pieces.append({"content": None, "tool_calls": [start]})
        pieces += [
            {"tool_calls": [{"index": n, "function": {"arguments": details[i : i + 9]}}]}
            for i in range(0, len(details), 9)
        ]
    events = [
        {"choices": [{"index": 0, "delta": {"role": "assistant"} | piece, "finish_reason": None}]} for piece in pieces
    ]
    events.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if tool_calls else "stop"}]})
    events.append({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0.01}})
    lines = [": OPENROUTER PROCESSING", *(f"data: {json.dumps(event)}" for event in events), "data: [DONE]"]
    return "".join(f"{line}\n\n" for line in lines).encode()
