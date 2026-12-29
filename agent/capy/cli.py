"""capy serve | morning | setup | check"""

from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from . import pinecone
from .app import Capy, create_app
from .box import Box
from .gateway import CONNECTORS, ConnectorError
from .settings import Settings

NEEDED = ("deepgram", "openrouter", "workos")
STATES = {
    "connected": "ready",
    "restricted": "set up, but this Sprite isn't on its access list",
    "missing": "not set up",
}


def main() -> None:
    parser = argparse.ArgumentParser(prog="capy", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the web app")
    serve.add_argument("--port", type=int, default=8080)
    commands.add_parser("morning", help="pick up new recordings, finish anything stuck, write today's brief")
    commands.add_parser("setup", help="prepare the Pinecone index, the audit log and the Box folder")
    commands.add_parser("check", help="see which connectors this Sprite can use")
    options = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    for chatty in ("httpx", "httpx2"):
        logging.getLogger(chatty).setLevel(logging.WARNING)
    settings = Settings.load()
    if options.command == "serve":
        uvicorn.run(
            create_app(settings),
            host="0.0.0.0",
            port=options.port,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
    else:
        sys.exit({"morning": morning, "setup": set_up, "check": check}[options.command](Capy(settings)))


def morning(capy: Capy) -> int:
    """What the Sprite wakes up for. It goes straight back to sleep afterwards."""
    if not capy.home:
        print("Guests don't get a morning brief.")
        return 0
    try:
        print(f"Picked up {capy.home.pick_up()} new recording(s) from Box.")
    except ConnectorError as error:
        print(f"Couldn't check the Box inbox: {error}")
    capy.home.catch_up()
    capy.send_looks()
    print(capy.home.write_brief()["text"])
    return 0


def set_up(capy: Capy) -> int:
    jobs = {
        "pinecone": lambda: pinecone.set_up(capy.gateway),
        "workos": capy.door.set_up,
        "box": lambda: Box(capy.gateway).inbox(),
    }
    failed = False
    for name, job in jobs.items():
        if not capy.gateway.has(name) and name not in NEEDED:
            print(f"{name:10} skipped, no connector")
            continue
        try:
            job()
            print(f"{name:10} ready")
        except ConnectorError as error:
            failed = True
            print(f"{name:10} {error}")
    return int(failed)


def check(capy: Capy) -> int:
    for name in CONNECTORS:
        print(
            f"{name:10} {STATES[capy.gateway.state[name]]}{' (needed)' if name in NEEDED and not capy.settings.guest else ''}"
        )
    if capy.settings.guest:
        return 0
    if not (capy.settings.workos_client_id and capy.settings.workos_org_id):
        print("\nWORKOS_CLIENT_ID and WORKOS_ORG_ID aren't set, so nobody can sign in yet.")
        return 1
    return int(any(not capy.gateway.has(name) for name in NEEDED))
