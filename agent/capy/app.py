"""The web app. One process on the Sprite serves the page, the API and the sign-in."""

import logging
import secrets
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from . import guest
from .gateway import ConnectorError, Gateway
from .helpers import live
from .household import Household, Trouble
from .settings import Settings
from .store import Store
from .workos import Door, Person

log = logging.getLogger("capy")

AUDIO_LIMIT = 30 * 1024 * 1024  # Deepgram's connector takes 32 MB
STAY_SIGNED_IN = 14 * 24 * 3600
CHECK_THE_HERD_EVERY = 600  # seconds
TRUST_AN_OLD_CHECK_FOR = 3600  # if WorkOS can't be reached
GUESTS_KEPT = 200
GUEST_LIMITS = {"question": 400, "visit": 150}  # a day, across all guests, so a busy demo can't run up a bill

PARTNERS = {
    "deepgram": ("Deepgram", "Listens, and reads your day aloud"),
    "anthropic": ("Claude", "Writes the notes and answers questions"),
    "pinecone": ("Pinecone", "Remembers every visit"),
    "box": ("Box", "Files each visit in your own folder"),
    "workos": ("WorkOS", "Signs people in and keeps the log"),
}


class Tick(BaseModel):
    done: bool


class Turn(BaseModel):
    who: str = Field(max_length=20)
    text: str = Field(max_length=2000)


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    so_far: list[Turn] = Field(default=[], max_length=20)


class Invitation(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)


class NewQuestion(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class Capy:
    """What the running app holds on to between requests."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.gateway = Gateway(settings.gateway)
        self.gateway.discover()
        self.door = Door(
            self.gateway,
            settings.workos_client_id,
            settings.workos_org_id,
            f"{settings.public_url}/auth/callback",
        )
        self.jobs = ThreadPoolExecutor(max_workers=3, thread_name_prefix="capy")
        self.guests: dict[str, Household] = {}
        self.moving_in = threading.Lock()
        self.guest_use: dict[tuple[str, str], int] = {}
        self.home: Household | None = None
        if not settings.guest:
            store = Store(settings.home / "household")
            self.home = Household(store, settings, live(self.gateway, settings, store))

    def guest_household(self, session: dict) -> Household:
        name = session.get("guest")
        if not name or not name.isalnum():
            name = session["guest"] = secrets.token_hex(12)
        with self.moving_in:
            if name not in self.guests:
                folder = self.settings.home / "guests"
                self._tidy(folder)
                self.guests[name] = guest.move_in(Store(folder / name), self.settings, self.gateway)
            return self.guests[name]

    def allow_guest(self, kind: str) -> None:
        key = (self.settings.today().isoformat(), kind)
        self.guest_use[key] = self.guest_use.get(key, 0) + 1
        if self.guest_use[key] > GUEST_LIMITS[kind]:
            raise HTTPException(429, "Capy has had a lot of visitors today. Please come back tomorrow.")

    def _tidy(self, folder: Path) -> None:
        old = sorted(folder.glob("*"), key=lambda path: path.stat().st_mtime, reverse=True)[GUESTS_KEPT:]
        for path in old:
            self.guests.pop(path.name, None)
            shutil.rmtree(path, ignore_errors=True)

    def send_looks(self) -> None:
        """Copy new log entries to WorkOS. Anything that doesn't get there is sent again next time."""
        if not self.home or not self.gateway.has("workos"):
            return
        for entry in self.home.store.rows("SELECT * FROM looks WHERE sent = 0 ORDER BY at LIMIT 100"):
            try:
                self.door.write_down(entry)
            except ConnectorError as error:
                log.warning("audit log: %s", error)
                return
            self.home.store.run("UPDATE looks SET sent = 1 WHERE id = ?", entry["id"])


def session_key(home: Path) -> str:
    """Signs the session cookie. Made on first start and kept on the Sprite's disk."""
    path = home / "session.key"
    if not path.exists():
        home.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.touch(mode=0o600)
        path.write_text(secrets.token_urlsafe(48))
    return path.read_text()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.load()
    capy = Capy(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if capy.home:
            capy.jobs.submit(capy.home.catch_up)
        yield
        capy.jobs.shutdown(wait=False, cancel_futures=True)

    app = FastAPI(title="Checkup Capy", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.capy = capy

    # ---- Who is asking ----

    def person(request: Request) -> Person:
        if settings.guest:
            return guest.ROSA
        saved = request.session.get("person")
        if not saved:
            raise HTTPException(401, "Please sign in.")
        age = time.time() - saved["checked"]
        if age > CHECK_THE_HERD_EVERY:
            try:
                still_in = capy.door.recognise(saved["id"], saved["name"])
            except ConnectorError as error:
                if age > TRUST_AN_OLD_CHECK_FOR:
                    raise HTTPException(
                        503, "Capy can't check who you are right now. Please try again soon."
                    ) from error
            else:
                if not still_in:
                    request.session.clear()
                    raise HTTPException(401, "You're no longer in this herd.")
                saved = request.session["person"] = _remember_person(still_in)
        return Person(saved["id"], saved["name"], saved["owner"])

    def owner(who: Annotated[Person, Depends(person)]) -> Person:
        if not who.owner:
            raise HTTPException(403, "Only the person whose visits these are can do that.")
        return who

    def household(request: Request, _: Annotated[Person, Depends(person)]) -> Household:
        return capy.home or capy.guest_household(request.session)

    Who = Annotated[Person, Depends(person)]
    Owner = Annotated[Person, Depends(owner)]
    Home = Annotated[Household, Depends(household)]

    def look(request: Request, later: BackgroundTasks, home: Household, who: Person, action: str, target: str) -> None:
        """Write down who looked at what. Tapping three clips from one visit is still one look."""
        recent = home.store.row(
            "SELECT id FROM looks WHERE who_id = ? AND action = ? AND target = ? AND at > strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-10 minutes')",
            who.id, action, target,
        )  # fmt: skip
        if recent and action in ("visit.opened", "recording.played"):
            return
        ip = request.client.host if request.client else ""
        home.look(who, action, target, ip, request.headers.get("user-agent", ""))
        later.add_task(capy.send_looks)

    # ---- The front door ----

    @app.get("/auth/login")
    def login(request: Request):
        if settings.guest:
            return RedirectResponse("/")
        if not (settings.workos_client_id and settings.workos_org_id):
            return RedirectResponse("/?door=not-set-up")
        url, state, verifier = capy.door.knock()
        request.session["knock"] = {"state": state, "verifier": verifier}
        return RedirectResponse(url)

    @app.get("/auth/callback")
    def callback(request: Request, code: str = "", state: str = ""):
        knock = request.session.pop("knock", None)
        if not code or not knock or not secrets.compare_digest(knock["state"], state):
            return RedirectResponse("/?door=try-again")
        try:
            who = capy.door.welcome(code, knock["verifier"])
        except ConnectorError as error:
            log.warning("sign-in failed: %s", error)
            return RedirectResponse("/?door=try-again")
        if not who:
            return RedirectResponse("/?door=not-in-herd")
        request.session["person"] = _remember_person(who)
        if who.owner and capy.home and not capy.home.store.fact("name"):
            capy.home.store.put("facts", {"name": "name", "value": who.name.split()[0]})
        return RedirectResponse("/")

    @app.post("/auth/logout")
    def logout(request: Request):
        request.session.clear()
        return {"ok": True}

    @app.get("/api/me")
    def me(request: Request):
        try:
            who = person(request)
        except HTTPException as error:
            return {"guest": False, "signed_in": False, "why": error.detail}
        home = household(request, who)
        return {
            "guest": settings.guest,
            "signed_in": True,
            "name": who.name,
            "owner": who.owner,
            "for": home.store.fact("name"),
            "hour": settings.now().hour,
            "hears": capy.gateway.has("deepgram"),
            "stand_ins": settings.guest and not capy.gateway.bases,
            "waiting": settings.guest and not home.store.row("SELECT id FROM visits WHERE id = 'pressure'"),
        }

    # ---- Today ----

    @app.get("/api/today")
    def today(home: Home):
        brief = home.brief()
        return home.today() | {
            "brief": brief and {"text": brief["text"], "audio": bool(brief["audio"]), "made_at": brief["made_at"]},
            "questions": home.questions(),
        }

    @app.post("/api/notes/{note}/tick")
    def tick(note: str, body: Tick, home: Home, who: Who, request: Request, later: BackgroundTasks):
        home.tick(note, body.done, who.name)
        if body.done:
            look(request, later, home, who, "note.ticked", note)
        return {"ok": True}

    @app.post("/api/brief")
    def write_brief(home: Home):
        brief = home.write_brief()
        return {"text": brief["text"], "audio": bool(brief["audio"]), "made_at": brief["made_at"]}

    @app.get("/api/brief/audio")
    def brief_audio(home: Home):
        brief = home.brief()
        if not brief or not brief["audio"]:
            raise HTTPException(404, "There's no recording of today's brief.")
        return FileResponse(home.store.folder / brief["audio"], media_type="audio/mpeg")

    @app.post("/api/mixed/{mixed}/sorted")
    def sort_out(mixed: str, home: Home, who: Who):
        home.sort_out(mixed, who.name)
        return {"ok": True}

    # ---- Visits ----

    @app.get("/api/visits")
    def visits(home: Home):
        return home.visits()

    @app.get("/api/visits/{visit}")
    def visit_page(visit: str, home: Home, who: Who, request: Request, later: BackgroundTasks):
        shown = home.visit(visit)
        if shown["step"] == "ready":
            look(request, later, home, who, "visit.opened", visit)
        return shown

    @app.post("/api/visits", status_code=201)
    def add_visit(
        home: Home, who: Owner, request: Request, later: BackgroundTasks,
        audio: Annotated[UploadFile, File()], day: Annotated[date, Form()], agreed: Annotated[bool, Form()] = False,
    ):  # fmt: skip
        if settings.guest:
            raise HTTPException(
                403, "Guests can only play with Rosa's visits, so nobody's real recording ends up here."
            )
        if not agreed:
            raise HTTPException(400, "Please check that everyone in the room was happy to be recorded.")
        kind = (audio.content_type or "").split(";")[0]
        if not kind.startswith("audio/") and kind not in ("video/webm", "video/mp4"):
            raise HTTPException(415, "That doesn't look like a sound recording.")
        recording = audio.file.read(AUDIO_LIMIT + 1)
        if len(recording) > AUDIO_LIMIT:
            raise HTTPException(413, "That recording is over 30 MB. Try saving it as an MP3 or M4A first.")
        if day > settings.today():
            raise HTTPException(400, "That date is in the future.")
        visit = home.add(recording, kind, day, who.name)
        look(request, later, home, who, "visit.added", visit)
        capy.jobs.submit(home.process, visit)
        return {"id": visit}

    @app.post("/api/visits/sample", status_code=201)
    def add_sample(home: Home, who: Who, request: Request, later: BackgroundTasks):
        if not settings.guest:
            raise HTTPException(404)
        capy.allow_guest("visit")
        visit = home.add(guest.recording("pressure"), "audio/mpeg", settings.today(), who.name, visit="pressure")
        look(request, later, home, who, "visit.added", visit)
        capy.jobs.submit(home.process, visit)
        return {"id": visit}

    @app.post("/api/visits/{visit}/again")
    def try_again(visit: str, home: Home, who: Owner):
        if home.visit_row(visit)["step"] not in ("ready", "stuck"):
            raise HTTPException(409, "Capy is still working on this one.")
        home.store.run("UPDATE visits SET step = 'listening', problem = NULL WHERE id = ?", visit)
        capy.jobs.submit(home.process, visit)
        return {"ok": True}

    @app.delete("/api/visits/{visit}")
    def forget(visit: str, home: Home, who: Owner, request: Request, later: BackgroundTasks):
        home.forget(visit)
        look(request, later, home, who, "visit.forgotten", visit)
        return {"ok": True}

    @app.get("/api/visits/{visit}/audio")
    def audio(visit: str, home: Home, who: Who, request: Request, later: BackgroundTasks):
        path, kind = home.audio(visit), home.visit_row(visit)["audio_type"]
        look(request, later, home, who, "recording.played", visit)
        return FileResponse(path, media_type=kind, background=later)

    @app.get("/api/visits/{visit}/{page}")
    def page(visit: str, page: str, home: Home):
        pages = {"notes.md": home.notes_page, "transcript.txt": home.transcript_page}
        if page not in pages:
            raise HTTPException(404)
        return Response(pages[page](visit), media_type="text/plain; charset=utf-8")

    @app.post("/api/inbox")
    def inbox(home: Home, who: Owner):
        return {"found": home.pick_up()}

    # ---- Questions ----

    @app.post("/api/ask")
    def ask(body: Question, home: Home, who: Who, request: Request, later: BackgroundTasks):
        if settings.guest:
            capy.allow_guest("question")
        look(request, later, home, who, "question.asked", "household")
        return home.ask(body.text, [turn.model_dump() for turn in body.so_far], who.name)

    @app.post("/api/hear")
    def hear(home: Home, audio: Annotated[UploadFile, File()]):
        if settings.guest:
            capy.allow_guest("question")
        spoken = audio.file.read(AUDIO_LIMIT)
        return {"text": home.helpers.hear(spoken, (audio.content_type or "audio/webm").split(";")[0])}

    @app.post("/api/questions", status_code=201)
    def save_question(body: NewQuestion, home: Home, who: Who):
        home.save_question(body.text, who.name)
        return home.questions()

    @app.delete("/api/questions/{question}")
    def drop_question(question: str, home: Home):
        home.drop_question(question)
        return home.questions()

    # ---- The herd ----

    @app.get("/api/herd")
    def herd(home: Home):
        state = capy.gateway.state
        partners = [
            {
                "name": name,
                "job": job,
                "state": state[key] if state[key] != "missing" or not settings.guest else "stand-in",
            }
            for key, (name, job) in PARTNERS.items()
        ]
        if settings.guest:
            people = [{"name": "Rosa", "owner": True}, {"name": "Mina, her daughter", "owner": False}]
        else:
            people = capy.door.herd()
        return {"people": people, "looks": home.looks(), "partners": partners}

    @app.post("/api/herd", status_code=201)
    def invite(body: Invitation, who: Owner):
        if settings.guest:
            raise HTTPException(403, "Rosa's herd is made up, so there's nobody to invite.")
        capy.door.invite(body.email)
        return {"ok": True}

    @app.post("/api/guest/start-over")
    def start_over(request: Request):
        if not settings.guest:
            raise HTTPException(404)
        request.session.clear()
        return {"ok": True}

    # ---- Trouble ----

    @app.exception_handler(KeyError)
    def not_found(_: Request, __: KeyError):
        return JSONResponse({"detail": "Capy can't find that."}, 404)

    @app.exception_handler(ConnectorError)
    def connector_trouble(_: Request, error: ConnectorError):
        log.warning("%s", error)
        name = PARTNERS[error.connector][0]
        return JSONResponse({"detail": f"Capy couldn't get through to {name}. Please try again in a moment."}, 502)

    @app.exception_handler(Trouble)
    def trouble(_: Request, error: Trouble):
        return JSONResponse({"detail": str(error)}, 400)

    @app.middleware("http")
    async def keep_it_private(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(
        SessionMiddleware,
        secret_key=session_key(settings.home),
        session_cookie="capy",
        max_age=STAY_SIGNED_IN,
        same_site="lax",
        https_only=settings.public_url.startswith("https://"),
    )

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    if settings.web.is_dir():
        app.mount("/", StaticFiles(directory=settings.web, html=True))
    return app


def _remember_person(who: Person) -> dict:
    return {"id": who.id, "name": who.name, "owner": who.owner, "checked": time.time()}
