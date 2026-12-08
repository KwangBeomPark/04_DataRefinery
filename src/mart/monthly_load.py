"""Preview and append one complete month to an existing mart workspace."""

import csv
import hashlib
import json
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path

from src.atomic_write import atomic_write_json

from .capacity import SupportedProfile
from .engine import _hash_file, _ident, _json, _model, _period_granularity, _period_kind, validate_mart_model
from .model import model_from_dict
from .sql_activity import execute_visible
from .update_backup import backup_before_update


def _saved(db):
    meta = dict(db.execute("SELECT key,value FROM mart_meta WHERE key IN ('model','workspace_id','revision')").fetchall())
    if 'model' not in meta:
        raise ValueError('아직 자료가 적재되지 않은 DB입니다')
    return model_from_dict(json.loads(meta['model'])), meta['workspace_id'], int(meta['revision'])


def _inspect_csv(engine, model, source):
    fields = validate_mart_model(model)
    limit = SupportedProfile()
    period = ''
    rows = 0
    keys = [set() for _ in model.dimensions]
    grain = set()
    with source.open(encoding=model.source_encoding or 'utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream, delimiter=model.source_delimiter or ',', strict=True)
        try:
            header = reader.fieldnames or []
            missing = sorted(fields - set(header))
            extra = sorted(set(header) - fields)
            if missing or extra or len(header) != len(set(header)):
                details = []
                if missing:
                    details.append('빠진 열 ' + ', '.join(missing[:8]))
                if extra:
                    details.append('추가 열 ' + ', '.join(name[:60] for name in extra[:8]))
                raise ValueError('CSV 헤더가 저장된 DB와 다릅니다. ' + ' · '.join(details))
            for record in reader:
                rows += 1
                if None in record or None in record.values():
                    raise ValueError(f'CSV {reader.line_num}줄의 열 개수가 헤더와 다릅니다.')
                if rows > limit.rows:
                    raise ValueError(f'검사 범위를 초과했습니다. 한 파일은 최대 {limit.rows:,}행까지 확인합니다.')
                if any(len(value.encode('utf-8')) > limit.cell_bytes for value in record.values()):
                    raise ValueError(f'CSV {reader.line_num}줄에서 허용 범위를 넘는 긴 값이 있습니다.')
                if not period:
                    period = record[model.period_column]
                    if _period_kind(period) not in (6, 7):
                        raise ValueError('월 열은 YYYYMM 또는 YYYY-MM 형식이어야 합니다.')
                if record[model.period_column] != period:
                    raise ValueError('하나의 CSV에는 한 달의 자료만 넣으세요.')
                engine._validate_row(record, model, {model.period_column: period}, (model.period_column,), reader.line_num)
                if model.duplicate_grain_policy == 'reject':
                    identity = hashlib.sha256(_json([record[k] for k in model.row_key_columns]).encode()).digest()
                    if identity in grain:
                        raise ValueError(f'CSV {reader.line_num}줄의 팩트 행 기준이 앞 행과 중복됩니다.')
                    grain.add(identity)
                for dim, incoming in zip(model.dimensions, keys):
                    incoming.add(hashlib.sha256(_json([record[k] for k in dim.key_columns]).encode()).digest())
                    if len(incoming) > 100_000:
                        raise ValueError('차원당 100,000개를 넘는 고유 키는 이 화면의 검사 범위를 초과합니다.')
        except csv.Error as error:
            raise ValueError(f'CSV {max(1, reader.line_num)}줄 부근의 구분자 또는 따옴표 형식이 다릅니다. '
                             '원본을 다시 내보내거나 CSV 구조 복구에서 사본을 확인하세요.') from error
    if not rows:
        raise ValueError('CSV에 적재할 행이 없습니다.')
    return period, rows, keys


def _dimension_changes(db, model, keys):
    summaries = []
    has_fields = db.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='main' AND table_name='mart_user_fields'").fetchone()[0]
    for dim, incoming in zip(model.dimensions, keys):
        existing = {key for (key,) in db.execute('SELECT unhex(sha256(natural_key)) FROM mart_dimensions WHERE dimension=?', [dim.name]).fetchall()}
        count = db.execute('SELECT count(*) FROM mart_user_fields WHERE dimension=?', [dim.name]).fetchone()[0] if has_fields else 0
        unmapped = None
        if count:
            mapped = {key for (key,) in db.execute(
                "SELECT unhex(sha256(natural_key)) FROM mart_user_values WHERE dimension=? AND value<>'' GROUP BY natural_key HAVING count(*)=?",
                [dim.name, count],
            ).fetchall()}
            unmapped = len(incoming - mapped)
        summaries.append({'name': dim.name, 'new': len(incoming - existing), 'unmapped': unmapped})
    return summaries


def preview_month(engine, path):
    source = Path(path).resolve()
    with engine.workspace.lock(read_only=True), closing(engine._connect()) as db:
        model, workspace, revision = _saved(db)
        if model.partition_columns:
            raise ValueError('이 DB는 월을 여러 분할로 관리합니다. 이 화면은 한 월을 하나의 파일로 적재합니다.')
        digest = _hash_file(source)
        period, rows, keys = _inspect_csv(engine, model, source)
        if _hash_file(source) != digest:
            raise ValueError('검사 중 원본 CSV가 변경되었습니다. 다시 검사하세요.')
        if _period_granularity(db, model.period_column) not in (None, _period_kind(period)):
            raise ValueError('CSV의 월 형식이 기존 DB와 다릅니다.')
        scope = {model.period_column: period}
        fingerprint = hashlib.sha256(_json([_model(model), [digest]]).encode()).hexdigest()
        stored = execute_visible(db, 'month_check', 'SELECT fingerprint FROM mart_scopes WHERE scope=?',
                                 [_json(scope)]).fetchone()
        has_rows = execute_visible(db, 'month_facts',
                                   'SELECT 1 FROM ' + _ident('fact_' + model.fact_table) + ' WHERE scope=? LIMIT 1',
                                   [_json(scope)]).fetchone()
        state = ('duplicate' if stored[0] == fingerprint else 'existing') if stored else ('existing' if has_rows else 'new')
        return {'path': str(source), 'workspace_path': str(engine.workspace.root), 'workspace': workspace,
                'revision': revision, 'sha256': digest, 'fingerprint': fingerprint, 'period': period, 'scope': scope,
                'rows': rows, 'state': state, 'dimensions': _dimension_changes(db, model, keys)}


def _write_applied_log(log_path, trail, result):
    atomic_write_json(log_path, {**trail, 'status': 'applied', 'after_revision': result['revision'],
                                 'loaded_rows': result['rows'], 'close_warning': result.get('close_warning'),
                                 'finished_at': datetime.now().astimezone().isoformat()})


def append_month(engine, approval):
    if approval['state'] != 'new' or approval['workspace_path'] != str(engine.workspace.root):
        raise ValueError('선택한 DB와 신규 월 파일을 다시 검사하세요.')
    source = Path(approval['path'])
    with engine.workspace.lock():
        with closing(engine._connect()) as db:
            model, workspace, revision = _saved(db)
            if (workspace, revision) != (approval['workspace'], approval['revision']):
                raise ValueError('검사 후 DB가 변경되었습니다. 다시 검사하세요.')
            if model.partition_columns or set(approval['scope']) != {model.period_column}:
                raise ValueError('적재 범위가 저장된 DB와 다릅니다.')
            if execute_visible(db, 'month_check', 'SELECT 1 FROM mart_scopes WHERE scope=?',
                               [_json(approval['scope'])]).fetchone():
                raise ValueError('이미 적재한 월입니다. 다시 검사하세요.')
        if _hash_file(source) != approval['sha256']:
            raise ValueError('검사 후 원본 CSV가 변경되었습니다. 다시 검사하세요.')
        destination, trail = backup_before_update(engine, approval, approval['fingerprint'], {
            'operation': 'append_month', 'period': approval['period'], 'scope': approval['scope'],
            'source': source.name, 'source_sha256': approval['sha256'], 'source_rows': approval['rows'],
        })
        log_path = destination / 'update-log.json'
        try:
            result = engine._load_snapshot_locked(model, [source], approval['scope'], [source.name],
                                                  complete=True, append_guard=approval)
        except Exception as error:
            with suppress(OSError):
                atomic_write_json(log_path, {**trail, 'status': 'apply_failed', 'error': str(error),
                                             'finished_at': datetime.now().astimezone().isoformat()})
            raise
        result.update(backup=str(destination), period=approval['period'], fingerprint=approval['fingerprint'],
                      workspace=workspace, workspace_path=str(engine.workspace.root), scope=approval['scope'])
        try:
            _write_applied_log(log_path, trail, result)
        except (OSError, ValueError, TypeError):
            result['log_pending'] = True
        return result


def retry_month_log(engine, result):
    destination = Path(result['backup'])
    log_path = destination / 'update-log.json'
    if destination.parent != engine.workspace.root / 'backups' or log_path.resolve() != log_path:
        raise ValueError('백업 로그 경로가 현재 DB와 다릅니다.')
    with engine.workspace.lock(), closing(engine._connect()) as db:
        _, workspace, _ = _saved(db)
        record = db.execute('SELECT scope,fingerprint,row_count FROM mart_history WHERE revision=?', [result['revision']]).fetchone()
        if workspace != result['workspace'] or record != (_json(result['scope']), result['fingerprint'], result['rows']):
            raise ValueError('적재 이력이 로그와 다릅니다.')
        trail = json.loads(log_path.read_text(encoding='utf-8'))
        if (trail['id'], trail['before_revision'], trail['operation']) != (result['fingerprint'], result['revision'] - 1, 'append_month'):
            raise ValueError('백업 로그가 적재 이력과 다릅니다.')
        _write_applied_log(log_path, trail, result)
        return {key: value for key, value in result.items() if key != 'log_pending'}
