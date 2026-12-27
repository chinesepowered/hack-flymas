"""Box: Capy's filing cabinet, and yours.

Each visit becomes a folder you own, with the recording, the transcript and the notes as ordinary files.
Share it with family from Box, or drop a phone recording in the Inbox and Capy will pick it up.
"""

from __future__ import annotations

import json

import httpx

from .gateway import ConnectorError, Gateway

HOME, INBOX = "Checkup Capy", "Inbox"
UPLOAD_LIMIT = 49 * 1024 * 1024  # the gateway takes 50 MiB including form overhead
AUDIO = (".mp3", ".m4a", ".wav", ".ogg", ".webm", ".aac", ".flac", ".mp4")

# Fly.io's docs don't spell out how gateway paths map to Box's two hosts, so try each layout once and
# keep the one that answers.
API_ROOTS = ("2.0", "")
UPLOAD_PATHS = ("upload/files/content", "2.0/files/content", "api/2.0/files/content", "files/content")
WRONG_PATH = (403, 404, 405)


class Box:
    def __init__(self, gateway: Gateway):
        self.gateway = gateway
        self.root: str | None = None
        self.upload_path: str | None = None

    def file_visit(self, name: str, files: dict[str, bytes]) -> str:
        """Save a visit's files in their own folder. Returns a link to it."""
        folder = self._folder(name, self._folder(HOME, "0"))
        for filename, content in files.items():
            if len(content) <= UPLOAD_LIMIT:
                self._upload(folder, filename, content)
        return f"https://app.box.com/folder/{folder}"

    def inbox(self) -> list[dict]:
        """Recordings waiting in the Inbox folder, as {id, name, day}."""
        folder = self._folder(INBOX, self._folder(HOME, "0"))
        query = {"fields": "id,type,name,content_created_at", "limit": 200}
        items = self._api("GET", f"folders/{folder}/items", params=query).json()
        return [
            {"id": item["id"], "name": item["name"], "day": (item.get("content_created_at") or "")[:10]}
            for item in items["entries"]
            if item["type"] == "file" and item["name"].lower().endswith(AUDIO)
        ]

    def fetch(self, file_id: str) -> bytes:
        return self._api("GET", f"files/{file_id}/content", follow_redirects=True).content

    def _folder(self, name: str, parent: str) -> str:
        """Create a folder, or find it if it is already there."""
        try:
            return self._api("POST", "folders", json={"name": name, "parent": {"id": parent}}).json()["id"]
        except ConnectorError as error:
            if error.status != 409:
                raise
        items = self._api("GET", f"folders/{parent}/items", params={"fields": "id,type,name", "limit": 1000}).json()
        for item in items["entries"]:
            if item["type"] == "folder" and item["name"].lower() == name.lower():
                return item["id"]
        raise ConnectorError("box", f"a file is already called '{name}', so the folder can't be made")

    def _api(self, method: str, path: str, **kwargs) -> httpx.Response:
        if self.root is None:
            self.root = self._first_that_works(
                API_ROOTS,
                lambda root: self.gateway.call("box", "GET", f"{root}/folders/0", params={"fields": "id"}),
            )[0]
        return self.gateway.call("box", method, f"{self.root}/{path}", **kwargs)

    def _upload(self, folder: str, name: str, content: bytes) -> None:
        # Box wants the attributes part before the file part.
        attributes = json.dumps({"name": name, "parent": {"id": folder}})
        form = [("attributes", (None, attributes)), ("file", (name, content))]
        paths = (self.upload_path,) if self.upload_path else UPLOAD_PATHS
        try:
            self.upload_path = self._first_that_works(paths, lambda p: self.gateway.call("box", "POST", p, files=form))[
                0
            ]
        except ConnectorError as error:
            if error.status != 409:  # already filed by an earlier attempt
                raise

    @staticmethod
    def _first_that_works(options, attempt) -> tuple[str, httpx.Response]:
        for option in options:
            try:
                return option, attempt(option)
            except ConnectorError as error:
                if error.status not in WRONG_PATH or option == options[-1]:
                    raise
        raise AssertionError("options is never empty")
