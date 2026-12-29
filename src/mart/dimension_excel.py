"""Excel exchange of user-maintained dimension attributes.

A workbook is an editable proposal, never a source of truth. Applying it requires
an unchanged file and database revision after inspection.
"""
import hashlib
import json
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook

from src.atomic_write import atomic_write_json
from .engine import _hash_file, _ident, _json
from .sql_activity import SqlStatement, execute_visible
from .update_backup import backup_before_update

_MAX_ROWS = 100_000
_MAX_ATTRIBUTES = 64
_MAX_FILE = 64 * 1024 * 1024
_LOOKUP = '조회용 키'
_DDL_FIELDS = 'CREATE TABLE IF NOT EXISTS mart_user_fields(dimension VARCHAR, name VARCHAR, PRIMARY KEY(dimension,name))'
_DDL_VALUES = 'CREATE TABLE IF NOT EXISTS mart_user_values(dimension VARCHAR, natural_key VARCHAR, name VARCHAR, value VARCHAR NOT NULL, PRIMARY KEY(dimension,natural_key,name))'
_MAPPING_FIELD = SqlStatement('mapping_field', 'INSERT INTO mart_user_fields VALUES (?,?)')
_MAPPING_REMOVE = SqlStatement('mapping_remove', 'DELETE FROM mart_user_values WHERE dimension=? AND natural_key=? AND name=?')
_MAPPING_SAVE = SqlStatement('mapping_save', 'INSERT INTO mart_user_values VALUES (?,?,?,?)')


def mapping_sql(approval):
    if approval and approval['added_fields']:
        yield _MAPPING_FIELD
    if approval and approval['changes']:
        # Workbook inspection records only nonempty replacement values.
        yield _MAPPING_REMOVE
        yield _MAPPING_SAVE


_digest = _hash_file


def _state(db, dimension):
    row = db.execute("SELECT value FROM mart_meta WHERE key='model'").fetchone()
    if not row:
        raise ValueError('저장된 모델이 없습니다')
    model = json.loads(row[0])
    dim = next((d for d in model['dimensions'] if d['name'] == dimension), None)
    if dim is None:
        raise ValueError('알 수 없는 묶음입니다')
    revision = int(db.execute("SELECT value FROM mart_meta WHERE key='revision'").fetchone()[0])
    exists = db.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='main' AND table_name='mart_user_fields'").fetchone()[0]
    fields = [r[0] for r in db.execute('SELECT name FROM mart_user_fields WHERE dimension=? ORDER BY name', [dimension]).fetchall()] if exists else []
    return model, dim, revision, fields


def export_dimensions(engine, dimension, destination, unmapped_only=False):
    """Write a new workbook exclusively; the caller chooses its destination."""
    destination = Path(destination)
    if destination.suffix.lower() != '.xlsx':
        raise ValueError('xlsx 파일이 필요합니다')
    with engine.workspace.lock(read_only=True):
        db = engine._connect()
        try:
            model, dim, revision, fields = _state(db, dimension)
            count = db.execute('SELECT count(*) FROM mart_dimensions WHERE dimension=?', [dimension]).fetchone()[0]
            if count > _MAX_ROWS:
                raise ValueError('묶음의 항목이 100,000개를 초과합니다')
            rows = execute_visible(db, 'mapping_read',
                                   'SELECT natural_key,attributes FROM mart_dimensions WHERE dimension=? ORDER BY natural_key',
                                   [dimension]).fetchall()
            values = {}
            if fields:
                for key, name, value in db.execute('SELECT natural_key,name,value FROM mart_user_values WHERE dimension=?', [dimension]).fetchall():
                    values.setdefault(key, {})[name] = value
            book = Workbook(write_only=True)
            sheet = book.create_sheet('Members')
            meta = book.create_sheet('_meta')
            meta.sheet_state = 'hidden'
            metadata = {'version': 1, 'workspace': engine.workspace.validate()['id'], 'dimension': dimension,
                        'revision': revision, 'keys': dim['key_columns'], 'source': dim['attributes'], 'fields': fields}
            meta.append([_json(metadata)])
            sheet.append([_LOOKUP, *dim['key_columns'], *dim['attributes'], *fields])
            from openpyxl.cell import WriteOnlyCell
            def text_cell(value):
                c = WriteOnlyCell(sheet, value='' if value is None else str(value))
                c.data_type = 's'
                c.number_format = '@'
                return c
            written = 0
            for key, raw in rows:
                own = values.get(key, {})
                if unmapped_only and fields and all(own.get(f, '') != '' for f in fields):
                    continue
                keys, attrs = json.loads(key), json.loads(raw)
                sheet.append([text_cell(v) for v in [_json(keys), *keys, *(attrs.get(a, '') for a in dim['attributes']), *(own.get(f, '') for f in fields)]])
                written += 1
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Exclusive creation protects previous files and prevents accidental replacement.
            with destination.open('xb') as out:
                try:
                    book.save(out)
                except Exception:
                    out.close()
                    destination.unlink(missing_ok=True)
                    raise
            return {'rows': written, 'revision': revision, 'fields': fields, 'path': str(destination)}
        finally:
            db.close()


def _inspect(engine, db, path):
    path = Path(path)
    if path.stat().st_size > _MAX_FILE:
        raise ValueError('엑셀 파일은 64 MiB 이하여야 합니다')
    # Reject oversized decompressed archives before handing them to openpyxl.
    import zipfile
    with zipfile.ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist()) > 256 * 1024 * 1024:
            raise ValueError('압축 해제 크기가 너무 큽니다')
    before = _digest(path)
    formulas = load_workbook(path, read_only=True, data_only=False)
    cached = load_workbook(path, read_only=True, data_only=True)
    try:
        if 'Members' not in formulas or '_meta' not in formulas:
            raise ValueError('이 앱에서 내보낸 분류 파일이 아닙니다')
        metadata = json.loads(formulas['_meta']['A1'].value)
        model, dim, revision, old_fields = _state(db, metadata['dimension'])
        if metadata.get('version') != 1 or metadata.get('workspace') != engine.workspace.validate()['id']:
            raise ValueError('다른 작업공간의 파일입니다')
        if metadata.get('revision') != revision or metadata.get('keys') != dim['key_columns'] or metadata.get('source') != dim['attributes'] or metadata.get('fields') != old_fields:
            raise ValueError('오래된 파일입니다. 다시 내보내세요')
        ws, cv = formulas['Members'], cached['Members']
        if (ws.max_row is not None and ws.max_row > _MAX_ROWS + 1) or (ws.max_column is not None and ws.max_column > 1 + len(dim['key_columns']) + len(dim['attributes']) + _MAX_ATTRIBUTES):
            raise ValueError('행 또는 열이 허용 범위를 초과합니다')
        it, cit = ws.iter_rows(), cv.iter_rows()
        header = [c.value for c in next(it)]
        next(cit)
        fixed = [_LOOKUP, *dim['key_columns'], *dim['attributes']]
        if header[:len(fixed)] != fixed:
            raise ValueError('Excel의 조회용 키, 대상을 구분하는 열 또는 원본 열의 이름이나 순서가 바뀌었습니다')
        fields = header[len(fixed):]
        while fields and fields[-1] is None:
            fields.pop()
        reserved = {c.casefold() for c in [_LOOKUP, model['period_column'], *model['partition_columns'], *model['row_key_columns'], *(m['column'] for m in model['measures'])]}
        for d in model['dimensions']:
            reserved.update(c.casefold() for c in [*d['key_columns'], *d['attributes']])
        other = db.execute('SELECT dimension,name FROM mart_user_fields').fetchall() if old_fields or db.execute("SELECT count(*) FROM information_schema.tables WHERE table_name='mart_user_fields' AND table_schema='main'").fetchone()[0] else []
        reserved.update(n.casefold() for d, n in other if d != dim['name'])
        if (any(not isinstance(f, str) or not f.strip() or len(f) > 128 or f != f.strip() for f in fields)
                or len({f.casefold() for f in fields}) != len(fields) or any(f.casefold() in reserved for f in fields)
                or any(f not in fields for f in old_fields)):
            raise ValueError('내보낸 분류 열은 이름을 바꾸거나 지울 수 없습니다. 새 분류 열 이름은 앞뒤 공백 없이 1~128자로, 다른 열과 겹치지 않게 입력하세요')
        rows = execute_visible(db, 'mapping_read', 'SELECT natural_key,attributes FROM mart_dimensions WHERE dimension=?',
                               [dim['name']]).fetchall()
        source = {key: json.loads(attributes) for key, attributes in rows}
        existing = {}
        if old_fields:
            existing = {(k, n): v for k, n, v in db.execute('SELECT natural_key,name,value FROM mart_user_values WHERE dimension=?', [dim['name']]).fetchall()}
        seen, changes = set(), []
        for row_number, (row, result) in enumerate(zip(it, cit), start=1):
            if row_number > _MAX_ROWS:
                raise ValueError('행이 허용 범위를 초과합니다')
            vals = [c.value for c in row]
            if all(v is None for v in vals):
                continue
            keys = vals[1:1 + len(dim['key_columns'])]
            if any(not isinstance(v, str) for v in keys):
                raise ValueError('대상을 구분하는 열의 값은 내보낸 파일과 같은 텍스트여야 합니다')
            key = _json(keys)
            if vals[0] != key:
                raise ValueError('조회용 키나 대상을 구분하는 열의 값이 바뀌었습니다: ' + str(keys))
            if key in seen or key not in source:
                raise ValueError('같은 대상이 두 번 나오거나 선택한 묶음에 없는 대상입니다: ' + str(keys))
            seen.add(key)
            attrs = vals[1 + len(keys):len(fixed)]
            expected_attrs = [source[key].get(n) for n in dim['attributes']]
            if any((v if v is not None else '') != ('' if expected is None else str(expected))
                   for v, expected in zip(attrs, expected_attrs)):
                raise ValueError('원본에서 온 열의 값이 바뀌었습니다: ' + str(keys))
            if any(v is not None for v in vals[len(fixed) + len(fields):]):
                raise ValueError('헤더가 없는 열에 값이 있습니다')
            for i, name in enumerate(fields, start=len(fixed)):
                cell, value = row[i], result[i].value
                if cell.data_type == 'e' or result[i].data_type == 'e':
                    raise ValueError('엑셀 오류 값이 있습니다: ' + cell.coordinate)
                if cell.data_type == 'f' and value is None:
                    raise ValueError('저장된 수식 결과가 없습니다. Excel에서 계산 후 저장하세요: ' + cell.coordinate)
                if value is not None and not isinstance(value, str):
                    raise ValueError('분류 값은 텍스트여야 합니다: ' + cell.coordinate)
                value = value or ''
                previous = existing.get((key, name), '')
                # Empty means no instruction; existing mappings are preserved.
                if value and value != previous:
                    changes.append({'key': keys, 'field': name, 'before': previous, 'after': value})
        if _digest(path) != before:
            raise ValueError('검사 중 파일이 변경되었습니다')
        return {'workspace': metadata['workspace'], 'dimension': dim['name'], 'revision': revision, 'sha256': before,
                'rows': len(seen), 'total_members': len(source), 'fields': fields, 'changes': changes,
                'added_fields': [name for name in fields if name not in old_fields],
                'before_nonempty': sum(bool(v) for v in existing.values()),
                'after_nonempty': sum(bool(v) for v in existing.values()) + sum(bool(c['after']) - bool(c['before']) for c in changes)}
    finally:
        formulas.close()
        cached.close()


def describe_dimensions(engine):
    with engine.workspace.lock(read_only=True), closing(engine._connect()) as db:
        row = db.execute("SELECT value FROM mart_meta WHERE key='model'").fetchone()
        if not row:
            raise ValueError('저장된 모델이 없습니다')
        counts = dict(db.execute('SELECT dimension, count(*) FROM mart_dimensions GROUP BY dimension').fetchall())
        exists = db.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='main' AND table_name='mart_user_fields'").fetchone()[0]
        fields = {}
        if exists:
            for name, field in db.execute('SELECT dimension,name FROM mart_user_fields ORDER BY dimension,name').fetchall():
                fields.setdefault(name, []).append(field)
        result = []
        for dim in json.loads(row[0])['dimensions']:
            name = dim['name']
            total = counts.get(name, 0)
            managed = fields.get(name, [])
            mapped = 0
            if managed:
                mapped = db.execute(
                    'SELECT count(*) FROM (SELECT v.natural_key FROM mart_user_values v'
                    ' JOIN mart_dimensions d USING (dimension,natural_key) WHERE v.dimension=? AND v.value<>\'\''
                    ' GROUP BY v.natural_key HAVING count(*)=?)', [name, len(managed)],
                ).fetchone()[0]
            result.append({'name': name, 'members': total, 'keys': dim['key_columns'],
                           'fields': managed, 'unmapped': total - mapped})
        return result


def _impact(db, current):
    keys = sorted({_json(change['key']) for change in current['changes']})
    if not keys:
        return []
    model = json.loads(db.execute("SELECT value FROM mart_meta WHERE key='model'").fetchone()[0])
    fact = _ident('fact_' + model['fact_table'])
    fk = _ident('dim_' + current['dimension'] + '_sk')
    rows = db.execute('SELECT scope,count(*) FROM ' + fact + ' WHERE ' + fk
                      + ' IN (SELECT sk FROM mart_dimensions WHERE dimension=? AND natural_key IN (SELECT unnest(?::VARCHAR[])))'
                      + ' GROUP BY scope ORDER BY scope', [current['dimension'], keys]).fetchall()
    result = []
    for scope, count in rows:
        values = json.loads(scope)
        result.append({'scope': values, 'period': values[model['period_column']], 'rows': count})
    return result


def preview_dimensions(engine, path, *, dimension=None):
    with engine.workspace.lock(read_only=True), closing(engine._connect()) as db:
        current = _inspect(engine, db, path)
        if dimension is not None:
            if current['dimension'] != dimension:
                raise ValueError('선택한 묶음과 Excel 파일의 묶음이 다릅니다')
            current['impact'] = _impact(db, current)
            current['workspace_path'] = str(engine.workspace.root)
        return current


def _backup_for_import(engine, path, current, receipt):
    return backup_before_update(engine, current, receipt, {
        'operation': 'dimension_excel', 'dimension': current['dimension'],
        'workbook': Path(path).name, 'workbook_sha256': current['sha256'],
        'changes': len(current['changes']), 'impact': current['impact'],
    })


def _finalize_import_log(destination, receipt, revision, close_warning=None):
    path = destination / 'update-log.json'
    if path.resolve() != path:
        raise ValueError('백업 로그에 연결된 파일을 사용할 수 없습니다')
    log = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(log, dict) or log.get('id') != receipt or log.get('before_revision') != revision - 1:
        raise ValueError('백업 로그가 현재 작업 기록과 일치하지 않습니다')
    if log.get('status') == 'applied' and log.get('after_revision') == revision:
        return
    atomic_write_json(path, {**log, 'status': 'applied', 'after_revision': revision,
                            'close_warning': close_warning, 'finished_at': datetime.now().astimezone().isoformat()})


def _import_receipt(db, receipt):
    columns = {name for (name,) in db.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema='main' AND table_name='mart_user_imports'"
    ).fetchall()}
    if not columns:
        return None
    backup_expression = 'backup_name' if 'backup_name' in columns else 'NULL'
    return db.execute('SELECT revision,changed,' + backup_expression + ' FROM mart_user_imports WHERE receipt=?', [receipt]).fetchone()


def _resume_import_log(engine, previous, receipt, close_warning):
    revision, changed, name = previous
    result = {'changed': changed, 'revision': revision, 'retried': True}
    if close_warning is not None:
        result['close_warning'] = close_warning
    if name:
        snapshots = engine.workspace.root / 'backups'
        result['backup'] = str(snapshots)
        try:
            if Path(name).name != name or name in ('.', '..'):
                raise ValueError('백업 폴더 이름이 올바르지 않습니다')
            snapshot = snapshots / name
            result['backup'] = str(snapshot)
            _finalize_import_log(snapshot, receipt, revision, close_warning)
        except (OSError, ValueError):
            result['log_pending'] = True
    return result


def retry_import_log(engine, approval, pending):
    if approval.get('workspace_path') != str(engine.workspace.root):
        raise ValueError('백업 로그 경로가 현재 DB와 다릅니다')
    receipt = hashlib.sha256(_json(approval).encode('utf-8')).hexdigest()
    destination = Path(pending['backup'])
    backups = engine.workspace.root / 'backups'
    with engine.workspace.lock(read_only=True), closing(engine._connect()) as db:
        previous = _import_receipt(db, receipt)
        if (previous is None or not previous[2]
                or previous[0] != pending['revision'] or destination.parent != backups
                or destination.name != previous[2]):
            raise ValueError('Excel 분류의 적용 기록을 현재 DB에서 찾을 수 없습니다')
        _finalize_import_log(destination, receipt, previous[0], pending.get('close_warning'))
    return {'changed': previous[1], 'revision': previous[0], 'retried': True, 'backup': str(destination)}


def apply_dimensions(engine, path, approval, *, backup=False):
    if backup and ('impact' not in approval or approval.get('workspace_path') != str(engine.workspace.root)):
        raise ValueError('선택한 DB에서 변경 영향을 다시 확인하세요')
    with engine.workspace.lock():
        if not engine.workspace.database.exists():
            raise FileNotFoundError('Mart database does not exist')
        receipt = hashlib.sha256(_json(approval).encode('utf-8')).hexdigest()
        db = engine._connect()
        try:
            previous = _import_receipt(db, receipt)
            if previous is None:
                current = _inspect(engine, db, path)
                if 'impact' in approval:
                    current['impact'] = _impact(db, current)
                    current['workspace_path'] = str(engine.workspace.root)
                if current != approval:
                    raise ValueError('미리보기 이후 파일이나 작업공간이 바뀌었습니다')
        except Exception:
            with suppress(Exception):
                db.close()
            raise
        close_warning = None
        try:
            db.close()
        except Exception as error:
            if previous is None:
                raise
            close_warning = str(error)
        if previous is not None:
            return _resume_import_log(engine, previous, receipt, close_warning)
        if not current['changes'] and not current['added_fields']:
            return {'changed': 0, 'revision': current['revision']}
        destination, log = _backup_for_import(engine, path, current, receipt) if backup else (None, None)
        try:
            db = engine._connect(create=True)
            try:
                db.execute('BEGIN TRANSACTION')
                meta = dict(db.execute("SELECT key,value FROM mart_meta WHERE key IN ('workspace_id','revision')").fetchall())
                revision = int(meta['revision'])
                if meta['workspace_id'] != current['workspace'] or revision != current['revision'] or _digest(path) != current['sha256']:
                    raise ValueError('백업 중 파일이나 작업공간이 바뀌었습니다')
                db.execute(_DDL_FIELDS)
                db.execute(_DDL_VALUES)
                for field in current['added_fields']:
                    execute_visible(db, _MAPPING_FIELD.purpose, _MAPPING_FIELD.sql, [current['dimension'], field])
                for change in current['changes']:
                    params = [current['dimension'], _json(change['key']), change['field']]
                    execute_visible(db, _MAPPING_REMOVE.purpose, _MAPPING_REMOVE.sql, params)
                    execute_visible(db, _MAPPING_SAVE.purpose, _MAPPING_SAVE.sql, [*params, change['after']])
                final_revision = revision + 1
                db.execute("UPDATE mart_meta SET value=? WHERE key='revision'", [str(final_revision)])
                db.execute('CREATE TABLE IF NOT EXISTS mart_user_imports(receipt VARCHAR PRIMARY KEY, revision BIGINT, changed BIGINT, backup_name VARCHAR)')
                db.execute('ALTER TABLE mart_user_imports ADD COLUMN IF NOT EXISTS backup_name VARCHAR')
                db.execute('INSERT INTO mart_user_imports(receipt,revision,changed,backup_name) VALUES (?,?,?,?)',
                           [receipt, final_revision, len(current['changes']), destination.name if destination else None])
                db.execute('COMMIT')
            except Exception:
                with suppress(Exception):
                    db.execute('ROLLBACK')
                raise
            finally:
                try:
                    db.close()
                except Exception as error:
                    close_warning = str(error)
        except Exception as error:
            if destination is not None:
                with suppress(OSError):
                    atomic_write_json(destination / 'update-log.json', {**log, 'status': 'apply_failed', 'error': str(error),
                                      'close_warning': close_warning, 'finished_at': datetime.now().astimezone().isoformat()})
            raise
        result = {'changed': len(current['changes']), 'revision': final_revision}
        if close_warning is not None:
            result['close_warning'] = close_warning
        if destination is not None:
            result['backup'] = str(destination)
            try:
                _finalize_import_log(destination, receipt, final_revision, close_warning)
            except (OSError, ValueError):
                result['log_pending'] = True
        return result
