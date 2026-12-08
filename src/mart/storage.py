"""Ownership marker and cross-process writer lock for mart workspaces."""
import errno
import json
import os
import uuid
from contextlib import contextmanager
from pathlib import Path


class WorkspaceBusyError(OSError):
    """The workspace is currently reserved by another operation."""


class WorkspaceStore:
    ENGINE = "data-refinery-mart"
    SCHEMA = 1
    REPORT_CATALOG = 'report_catalog.json'
    BLUEPRINT_FILES = ("model.json", "mappings.json", "recipes.json", "ui.json")

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.marker = self.root / "workspace.json"
        self.database = self.root / "mart.duckdb"

    def create(self):
        self.root.mkdir(parents=True, exist_ok=True)
        # Never adopt a pre-existing database or populated folder.
        if self.marker.exists() or any(self.root.iterdir()):
            raise ValueError("Workspace directory must be empty")
        data = {"engine": self.ENGINE, "schema": self.SCHEMA, "id": str(uuid.uuid4())}
        with self.marker.open("x", encoding="utf-8") as out:
            json.dump(data, out)
        return data

    def validate(self):
        with self.marker.open(encoding="utf-8") as source:
            data = json.load(source)
        if data.get("engine") != self.ENGINE or data.get("schema") != self.SCHEMA or not data.get("id"):
            raise ValueError("Not a supported mart workspace")
        return data

    @contextmanager
    def lock(self, *, read_only=False):
        self.validate()
        path = self.root / ".writer.lock"
        try:
            lock_file = path.open("rb" if read_only else "a+b")
        except FileNotFoundError:
            if not read_only:
                raise
            # A copied workspace may have no lock file. DuckDB still enforces
            # its database-file lock, and browsing must not create new files.
            yield
            return
        with lock_file as lock:
            if os.name == "nt":
                import msvcrt
                lock.seek(0)
                if not read_only and not lock.read(1):
                    lock.write(b"0")
                    lock.flush()
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as error:
                    if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise WorkspaceBusyError('Workspace is in use') from error
                    raise
            else:
                import fcntl
                try:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as error:
                    raise WorkspaceBusyError('Workspace is in use') from error
            try:
                yield
            finally:
                if os.name == "nt":
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
