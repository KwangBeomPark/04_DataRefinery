"""Preview and append one complete month to an existing mart workspace."""

import csv
import hashlib
import json
from contextlib import closing, suppress
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from src.atomic_write import atomic_write_json

from .capacity import SupportedProfile
from .customer_report import monthly_measures
from .engine import _hash_file, _ident, _json, _model, _period_granularity, _period_kind, validate_mart_model
from .model import model_from_dict
from .sql_activity import execute_visible
from .update_backup import backup_before_update


class MonthFormatError(ValueError):
    """The CSV month cannot be added. ``stored`` is the length of the database's own period format."""

    def __init__(self, message, column, value, stored):
        super().__init__(message)
        self.column, self.value, self.stored = column, value, stored


def _check_month(model, period, stored):
    try:
        # Full-width digits would count as another month beside the stored one.
        kind = _period_kind(period) if period.isascii() else None
    except ValueError:
        kind = None
    if kind not in (6, 7):
        raise MonthFormatError('월 열은 YYYYMM 또는 YYYY-MM 형식이어야 합니다.', model.period_column, period, stored)
    if stored not in (None, kind):
        raise MonthFormatError('CSV의 월 형식이 기존 DB와 다릅니다.', model.period_column, period, stored)


def _saved(db):
    meta = dict(db.execute("SELECT key,value FROM mart_meta WHERE key IN ('model','workspace_id','revision')").fetchall())
    if 'model' not in meta:
        raise ValueError('아직 자료가 들어 있지 않은 DB입니다')
    return model_from_dict(json.loads(meta['model'])), meta['workspace_id'], int(meta['revision'])


def _inspect_csv(engine, model, source, stored):
    fields = validate_mart_model(model)
    limit = SupportedProfile()
    period = ''
    rows = 0
    keys = [set() for _ in model.dimensions]
    grain = set()
    blanks = {}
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
                    _check_month(model, period, stored)
                if record[model.period_column] != period:
                    raise ValueError('하나의 CSV에는 한 달의 자료만 넣으세요.')
                engine._validate_row(record, model, {model.period_column: period}, (model.period_column,), reader.line_num)
                for measure in model.measures:
                    if record[measure.column] == '':
                        blanks[measure.column] = blanks.get(measure.column, 0) + 1
                if model.duplicate_grain_policy == 'reject':
                    identity = hashlib.sha256(_json([record[k] for k in model.row_key_columns]).encode()).digest()
                    if identity in grain:
                        raise ValueError(f'CSV {reader.line_num}줄과 앞서 나온 다른 행에서 한 행을 구분하는 열의 값이 모두 같습니다.')
                    grain.add(identity)
                for dim, incoming in zip(model.dimensions, keys):
                    incoming.add(hashlib.sha256(_json([record[k] for k in dim.key_columns]).encode()).digest())
                    if len(incoming) > 100_000:
                        raise ValueError('이 화면은 묶음마다 서로 다른 대상을 100,000개까지 검사합니다.')
        except csv.Error as error:
            raise ValueError(f'CSV {max(1, reader.line_num)}줄 부근의 구분자 또는 따옴표 형식이 다릅니다. '
                             '원본을 다시 내보내거나 CSV 구조 복구에서 사본을 확인하세요.') from error
    if not rows:
        raise ValueError('CSV에 넣을 행이 없습니다.')
    return period, rows, keys, blanks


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
            raise ValueError('이 DB는 월을 여러 분할로 관리합니다. 이 화면에서는 한 달 자료를 파일 하나로 넣습니다.')
        granularity = _period_granularity(db, model.period_column)
        if granularity == 10:
            raise MonthFormatError('이 DB는 날짜별 기간을 사용해 월 자료를 추가할 수 없습니다.', model.period_column, '', granularity)
        digest = _hash_file(source)
        period, rows, keys, blanks = _inspect_csv(engine, model, source, granularity)
        if _hash_file(source) != digest:
            raise ValueError('검사 중 원본 CSV가 변경되었습니다. 다시 검사하세요.')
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
                'rows': rows, 'state': state, 'dimensions': _dimension_changes(db, model, keys),
                # A blank here empties the month's total, so the monthly summary could no longer be saved.
                'blank_measures': [(name, blanks[name]) for name in monthly_measures(db, asdict(model)) if name in blanks]}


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
                raise ValueError('넣으려는 기간이 저장된 DB와 다릅니다.')
            if execute_visible(db, 'month_check', 'SELECT 1 FROM mart_scopes WHERE scope=?',
                               [_json(approval['scope'])]).fetchone():
                raise ValueError('이미 넣은 달입니다. 다시 검사하세요.')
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
            raise ValueError('DB에 남은 자료 기록이 로그와 다릅니다.')
        trail = json.loads(log_path.read_text(encoding='utf-8'))
        if (trail['id'], trail['before_revision'], trail['operation']) != (result['fingerprint'], result['revision'] - 1, 'append_month'):
            raise ValueError('백업 로그가 DB에 남은 자료 기록과 다릅니다.')
        _write_applied_log(log_path, trail, result)
        return {key: value for key, value in result.items() if key != 'log_pending'}
