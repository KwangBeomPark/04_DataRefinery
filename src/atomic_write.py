"""Replace settings only after a complete, durable sibling file is closed."""

from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any
from uuid import uuid4


def _open_windows_user_owned(path: str, _flags: int) -> int:
    """Create a new temporary file with the process user as its owner."""
    from ctypes import WinError
    from msvcrt import open_osfhandle

    import pywintypes
    import win32api
    import win32con
    import win32file
    import win32security

    try:
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            user, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
        finally:
            token.Close()
        # Specify only the owner at creation. Windows inherits the parent's DACL.
        descriptor = win32security.SECURITY_DESCRIPTOR()
        descriptor.SetSecurityDescriptorOwner(user, False)
        security = pywintypes.SECURITY_ATTRIBUTES()
        security.bInheritHandle = False
        security.SECURITY_DESCRIPTOR = descriptor
        handle = win32file.CreateFile(
            path, win32con.GENERIC_WRITE, 0, security,
            win32con.CREATE_NEW, win32con.FILE_ATTRIBUTE_NORMAL, None,
        )
        try:
            descriptor_number = open_osfhandle(int(handle), os.O_WRONLY | os.O_BINARY | os.O_NOINHERIT)
        except OSError:
            handle.Close()
            try:
                os.unlink(path)
            except OSError:
                pass
            raise
        handle.Detach()  # The returned file descriptor owns the Windows handle.
        return descriptor_number
    except pywintypes.error as error:
        raise WinError(error.winerror) from error


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8", *, windows_user_owned: bool = False) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        stream = open(
            path.with_name(f".{path.name}.{uuid4().hex}.tmp"), "x", encoding=encoding,
            opener=_open_windows_user_owned,
        ) if windows_user_owned and os.name == "nt" else tempfile.NamedTemporaryFile(
            mode="w", encoding=encoding, dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        )
        with stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        for delay in (0.05, 0.15, 0.35, None):
            try:
                os.replace(temporary, path)
                break
            except OSError as exc:
                if os.name != 'nt' or getattr(exc, 'winerror', None) not in (5, 32, 33) or delay is None:
                    raise
                time.sleep(delay)
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                # Preserve the original failure when a temporary file is locked.
                pass


def atomic_write_json(path: Path, value: Any, *, windows_user_owned: bool = False) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2), windows_user_owned=windows_user_owned)
