"""Prepare verified report files locally and publish them into a shared folder."""

import csv
import json
import os
import re
import shutil
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from src.atomic_write import atomic_write_json

from .customer_report import save_report_batch
from .engine import _hash_file


def _outbox(store):
    identity = str(store.validate()['id'])
    if not re.fullmatch(r'[0-9a-f-]{36}', identity):
        raise ValueError('Invalid workspace identity.')
    path = store.root.parent / '.share_staging' / identity
    if path.resolve() != path:
        raise ValueError('The staging folder must be local to the database workspace.')
    return path


def prepare_share_batch(engine, datasets, start, end):
    root = _outbox(engine.workspace)
    root.mkdir(parents=True, exist_ok=True)
    batch = root / (datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + uuid4().hex[:8])
    batch.mkdir()
    outcomes = save_report_batch(engine, datasets, start, end, batch)
    by_id = {item.id: item for item in datasets}
    entries = [{'file': by_id[token].filename, 'sha256': _hash_file(path) if path else None, 'error': error}
               for token, path, error in outcomes]
    record = {'version': 1, 'start': start, 'end': end, 'files': entries}
    atomic_write_json(batch / 'batch.json', record, windows_user_owned=True)
    return batch.name, entries


def _batch(store, name):
    if not isinstance(name, str) or not re.fullmatch(r'\d{8}_\d{6}_[a-f0-9]{8}', name):
        raise ValueError('Invalid staged batch ID.')
    path = _outbox(store) / name
    if path.resolve() != path or (path / 'batch.json').is_symlink():
        raise ValueError('Invalid staged batch path.')
    record = json.loads((path / 'batch.json').read_text(encoding='utf-8'))
    if not isinstance(record, dict) or record.get('version') != 1 or not isinstance(record.get('files'), list):
        raise ValueError('Invalid staged batch record.')
    if any(not isinstance(item, dict) or not isinstance(item.get('file'), str)
           or not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+\.csv', item['file'])
           or Path(item['file']).name != item['file'] for item in record['files']):
        raise ValueError('Invalid staged CSV name.')
    if len(record['files']) != len({item['file'].casefold() for item in record['files']}):
        raise ValueError('Duplicate staged CSV name.')
    return path, record


def share_batches(store):
    result = []
    for path in sorted(_outbox(store).glob('*/batch.json'), reverse=True):
        _, record = _batch(store, path.parent.name)
        result.append((path.parent.name, record))
    return result


def share_destination(store):
    record = store.root / 'share_destination.json'
    if record.is_symlink():
        raise ValueError('Invalid destination settings path.')
    return json.loads(record.read_text(encoding='utf-8'))['folder'] if record.is_file() else ''


@contextmanager
def _lock_destination(folder):
    path = folder / '.data-refinery-publish.lock'
    if path.is_symlink():
        raise ValueError('Invalid destination lock path.')
    with path.open('a+b') as handle:
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the handle releases the OS lock, including after an error.


def _destination(folder, store):
    if not folder or not Path(folder).is_absolute():
        raise ValueError('Choose an absolute shared folder path.')
    try:
        target = Path(folder).resolve(strict=True)
    except FileNotFoundError as error:
        raise FileNotFoundError('The shared folder could not be found.') from error
    if not target.is_dir():
        raise ValueError('The shared folder could not be found.')
    if target == store.root.parent or store.root.parent in target.parents:
        raise ValueError('Choose a shared folder outside the Data Refinery workspaces.')
    return target


def _replace(source, target, had_file):
    if os.name == 'nt' and had_file:
        import ctypes
        from ctypes import wintypes

        # ReplaceFile preserves the existing file's Windows access control list.
        replace_file = ctypes.WinDLL('kernel32', use_last_error=True).ReplaceFileW
        replace_file.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                 wintypes.DWORD, wintypes.LPVOID, wintypes.LPVOID)
        replace_file.restype = wintypes.BOOL
        if not replace_file(str(target), str(source), None, 0, None, None):
            raise ctypes.WinError(ctypes.get_last_error())
    elif os.name == 'nt':
        os.rename(source, target)
    elif had_file:
        os.replace(source, target)
    else:
        os.link(source, target)


def _publish_file(source, expected, target, batch):
    if source.is_symlink() or _hash_file(source) != expected or target.is_symlink():
        raise ValueError('The staged CSV changed or the destination is a link.')
    old_hash = _hash_file(target) if target.exists() else None
    if old_hash == expected:
        return ''
    temp = target.parent / f'.refinery-{uuid4().hex}.tmp'
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0)
    fd = os.open(temp, flags, 0o666)
    backup = None
    backup_temp = None
    installed = False
    try:
        with os.fdopen(fd, 'wb') as copied, source.open('rb') as original:
            shutil.copyfileobj(original, copied)
            copied.flush()
            os.fsync(copied.fileno())
        if _hash_file(temp) != expected:
            raise OSError('The shared copy differs from the verified CSV.')
        if old_hash is not None:
            if os.name != 'nt':
                previous = target.stat()
                staged = temp.stat()
                if previous.st_gid != staged.st_gid:
                    try:
                        os.chown(temp, -1, previous.st_gid)
                    except PermissionError as error:
                        raise PermissionError('Cannot preserve the shared file group. Ask the folder owner to publish.') from error
                shutil.copystat(target, temp)
                os.utime(temp, None)
            archive = target.parent / '.DataRefinery-backups'
            if archive.resolve() != archive:
                raise ValueError('Invalid backup folder.')
            archive.mkdir(exist_ok=True)
            backup = archive / f'{batch}_{uuid4().hex[:8]}_{target.name}'
            backup_temp = backup.with_suffix('.tmp')
            with backup_temp.open('xb') as saved, target.open('rb') as original:
                shutil.copyfileobj(original, saved)
                saved.flush()
                os.fsync(saved.fileno())
            if _hash_file(backup_temp) != old_hash or target.is_symlink() or _hash_file(target) != old_hash:
                raise OSError('The shared file changed during backup. Try again after checking it.')
            os.rename(backup_temp, backup)
        installed = True
        _replace(temp, target, old_hash is not None)
        if _hash_file(target) != expected:
            raise OSError('The new shared file could not be verified.')
        return str(backup or '')
    except (OSError, ValueError) as error:
        if installed and backup is not None:
            raise OSError(f'{error} · Previous file backup: {backup}') from error
        raise
    finally:
        with suppress(OSError):
            temp.unlink(missing_ok=True)
        if backup_temp is not None:
            with suppress(OSError):
                backup_temp.unlink(missing_ok=True)


def _header(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return next(csv.reader(stream), [])


def changed_columns(store, name, files, folder):
    """List files whose columns differ from the shared copy, because team workbooks read those columns.

    Anything unreadable is left out here. Publishing checks it again and reports the reason.
    """
    changed = []
    with suppress(OSError, ValueError):
        batch, _ = _batch(store, name)
        target = _destination(folder, store)
        for filename in files:
            with suppress(OSError):
                if (target / filename).is_file():
                    try:
                        same = _header(target / filename) == _header(batch / filename)
                    except (ValueError, csv.Error):
                        same = False  # Another encoding or format is also a change for the workbooks.
                    if not same:
                        changed.append(filename)
    return changed


def publish_shared(store, name, files, folder):
    batch, record = _batch(store, name)
    requested = set(files)
    entries = [item for item in record['files'] if item['file'] in requested and item.get('sha256')]
    if not entries or requested != {item['file'] for item in entries}:
        raise ValueError('Choose verified staged CSVs.')
    target = _destination(folder, store)
    out = []
    with store.lock(), _lock_destination(target):
        share_destination(store)  # Reject a linked settings file before writing.
        atomic_write_json(store.root / 'share_destination.json', {'folder': str(target)}, windows_user_owned=True)
        for item in entries:
            filename = item['file']
            try:
                backup = _publish_file(batch / filename, item['sha256'], target / filename, name)
            except (OSError, ValueError) as error:
                out.append((filename, False, str(error)))
            else:
                out.append((filename, True, backup))
        warning = ''
        try:
            atomic_write_json(batch / 'last_publication.json', {'folder': str(target), 'results': out,
                              'published_at': datetime.now().astimezone().isoformat()}, windows_user_owned=True)
        except OSError as error:
            warning = str(error)
    return str(target), record['start'], record['end'], out, warning
