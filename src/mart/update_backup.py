"""Verified snapshots and local logs for updates to an existing mart."""

from contextlib import suppress
from datetime import datetime
from pathlib import Path
from tempfile import mkdtemp

from src.atomic_write import atomic_write_json

from .engine import _hash_file


def backup_before_update(engine, current, receipt, details):
    root = engine.workspace.root / 'backups'
    if root.resolve() != root:
        raise ValueError('백업 폴더에 연결된 경로를 사용할 수 없습니다')
    root.mkdir(exist_ok=True)
    now = datetime.now().astimezone()
    stamp = now.strftime('%Y%m%d_%H%M%S')
    prefix = f'{engine.workspace.root.name[:48]}_{stamp}_r{current["revision"]}_'
    destination = Path(mkdtemp(prefix=prefix, dir=root))
    log = {**details, 'id': receipt, 'started_at': now.isoformat(),
           'before_revision': current['revision'], 'status': 'backup_pending'}
    log_file = destination / 'update-log.json'
    try:
        manifest = engine._backup_locked(destination)
        if manifest['revision'] != current['revision'] or manifest['workspace_id'] != current['workspace']:
            raise ValueError('백업 기준과 적용하려는 DB가 다릅니다')
        sidecars = dict(manifest.get('sidecars', {}))
        for name in ('model.json', 'mappings.json', 'recipes.json'):
            source = engine.workspace.root / name
            if source.is_file() and source.resolve() == source:
                target = destination / name
                with source.open('rb') as inp, target.open('xb') as out:
                    engine._copy_checked(inp, out, destination)
                if _hash_file(target) != _hash_file(source):
                    raise ValueError('백업 설정 파일이 복사 중 변경되었습니다')
                sidecars[name] = _hash_file(target)
        atomic_write_json(destination / 'manifest.json', {**manifest, 'sidecars': sidecars})
        log['status'] = 'backup_verified'
        atomic_write_json(log_file, log)
    except Exception as error:
        with suppress(OSError):
            atomic_write_json(log_file, {**log, 'status': 'backup_failed', 'error': str(error),
                              'finished_at': datetime.now().astimezone().isoformat()})
        raise
    return destination, log
