"""Prepare a new mart privately and publish it only after full validation."""
import csv
import io
import json
import os
import re
import shutil
import tempfile
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path

from .capacity import ResourcePreflight
from .customer_report import choose_monthly_measures
from .engine import MartEngine, _hash_file, _ident, _period_kind, validate_mart_model
from .storage import WorkspaceStore

_SAMPLE_CHARS = 2 * 1024 * 1024
_RESERVED = re.compile(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$', re.IGNORECASE)


def name_problem(name):
    """Say why a name cannot become a database folder, or return an empty string."""
    if not isinstance(name, str) or not name or name != name.strip():
        return 'empty'
    if any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name):
        return 'characters'
    if name.endswith('.'):
        return 'dot'
    return 'reserved' if _RESERVED.fullmatch(name) else ''


def _name(name):
    if name_problem(name):
        raise ValueError('사용할 수 없는 DB 폴더 이름입니다')
    return name


def sample_csv(path, encoding='utf-8-sig', delimiter=',', limit=100):
    """Read at most 2 Mi characters and bind the preview to the whole file hash."""
    if not 1 <= limit <= 1000 or len(delimiter) != 1:
        raise ValueError('표본 크기 또는 구분자가 올바르지 않습니다')
    path = Path(path)
    before = _hash_file(path)
    with path.open(encoding=encoding, newline='') as source:
        data = source.read(_SAMPLE_CHARS + 1)
    truncated = len(data) > _SAMPLE_CHARS
    data = data[:_SAMPLE_CHARS]
    complete_lines = len(re.findall(r'\r\n|\r|\n', data)) if truncated else None
    reader = csv.reader(io.StringIO(data, newline=''), delimiter=delimiter, strict=True)
    header = next(reader, None)
    if (not header or any(not col for col in header) or len({c.casefold() for c in header}) != len(header)
            or complete_lines is not None and reader.line_num > complete_lines):
        raise ValueError('CSV 헤더가 비어 있거나 중복되었습니다')
    rows = []
    try:
        for row in reader:
            if complete_lines is not None and reader.line_num > complete_lines:
                break
            if len(row) != len(header):
                raise ValueError('표본 행의 열 수가 헤더와 다릅니다')
            rows.append(dict(zip(header, row)))
            if len(rows) >= limit:
                break
    except csv.Error:
        if complete_lines is None or reader.line_num < complete_lines:
            raise
    if _hash_file(path) != before:
        raise ValueError('표본을 읽는 동안 원본이 변경되었습니다')
    return {'header': header, 'rows': rows, 'source_hash': before, 'truncated': truncated}


def _scan(model, path):
    required = validate_mart_model(model)
    scope_columns = (model.period_column, *model.partition_columns)
    kinds = set()
    scopes = set()
    rows = 0
    with path.open(encoding=model.source_encoding or 'utf-8-sig', newline='') as source:
        reader = csv.DictReader(source, delimiter=model.source_delimiter or ',', strict=True)
        header = reader.fieldnames
        if (not header or len({c.casefold() for c in header}) != len(header) or
                set(header) != required):
            raise ValueError('원본 CSV의 열 이름이 없거나 중복되었거나, 앞에서 설정한 열 이름과 다릅니다')
        for row in reader:
            rows += 1
            if None in row or any(v is None for v in row.values()):
                raise ValueError('원본 행의 열 수가 다릅니다')
            values = tuple(row[c] for c in scope_columns)
            if any(not v or v != v.strip() for v in values):
                raise ValueError('기간 또는 분할 값이 비어 있거나 앞뒤 공백이 있습니다')
            kinds.add(_period_kind(values[0]))
            if not values[0].isascii():
                raise ValueError('기간의 숫자는 반각으로 입력해야 합니다')
            scopes.add(values)
    if not rows:
        raise ValueError('원본에 데이터 행이 없습니다')
    if len(kinds) != 1:
        raise ValueError('기간 형식이 섞여 있습니다')
    return rows, scopes


def _rename_no_replace(source, target):
    if os.name == 'nt':
        os.rename(source, target)
        return
    # POSIX rename may replace an empty directory. Require atomic no-replace.
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    renameat2 = getattr(libc, 'renameat2', None)
    if renameat2 is None:
        raise OSError('안전한 폴더 게시를 지원하지 않는 운영체제입니다')
    renameat2.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    renameat2.restype = ctypes.c_int
    if renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


class PendingDatabase:
    def __init__(self, staging_parent, store, target, source, source_hash, result, catalog, reconcile, sample, tables):
        self._staging_parent = staging_parent
        self._store = store
        self._target = target
        self._source = source
        self._source_hash = source_hash
        self.result = result
        self.catalog = catalog
        self.reconcile = reconcile
        self.sample = sample
        self.tables = tables
        self._done = False

    def publish(self):
        if self._done:
            raise ValueError('이미 게시 또는 취소된 작업입니다')
        if _hash_file(self._source) != self._source_hash:
            raise ValueError('검사 후 원본이 변경되었습니다')
        _rename_no_replace(self._store.root, self._target)
        self._done = True
        # The move above commits the new workspace. Removing its empty staging
        # parent must not make the caller retry a successful publication.
        with suppress(OSError):
            self._staging_parent.rmdir()
        return self._target

    def cleanup(self):
        if not self._done:
            self._done = True
            shutil.rmtree(self._staging_parent)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.cleanup()


def prepare_new_database(registry_root, directory_name, model, source_path, *, expected_source_hash,
                         preflight=None, account_mappings=(), on_phase=None):
    """Build and reconcile every source scope in a private sibling directory."""
    account_mappings = tuple(account_mappings)
    if on_phase is not None:
        on_phase('source')
    root = Path(registry_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = root / _name(directory_name)
    if target.exists():
        raise FileExistsError('같은 이름의 DB 폴더가 이미 있습니다')
    source = Path(source_path).resolve(strict=True)
    if not expected_source_hash or _hash_file(source) != expected_source_hash:
        raise ValueError('표본 확인 후 원본이 변경되었습니다')
    stage = Path(tempfile.mkdtemp(prefix='.mart-new-', dir=root.parent))
    try:
        store = WorkspaceStore(stage / 'workspace')
        store.create()
        with (store.root / 'model.json').open('x', encoding='utf-8') as out:
            json.dump(asdict(model), out, ensure_ascii=False, indent=2)
        input_rows, scopes = _scan(model, source)
        if _hash_file(source) != expected_source_hash:
            raise ValueError('전체 검사 중 원본이 변경되었습니다')
        engine = MartEngine(store, preflight=preflight if preflight is not None else ResourcePreflight())
        if on_phase is not None:
            on_phase('staging')
        result = engine.load_all_scopes(model, [source], [source.name], complete=True)
        if _hash_file(source) != expected_source_hash:
            raise ValueError('자료를 넣는 중 원본이 변경되었습니다')
        if account_mappings:
            engine.save_account_mapping(account_mappings)
        choose_monthly_measures(engine, excluded={
            entry.source_column for entry in account_mappings if entry.measure_type == 'subtotal_excluded'})
        if on_phase is not None:
            on_phase('totals')
        catalog = engine.catalog()
        reconciliation = engine.reconcile()
        scope_columns = (model.period_column, *model.partition_columns)
        loaded = {tuple(item['scope'][column] for column in scope_columns) for item in catalog['scopes']}
        if not reconciliation['matches'] or loaded != scopes:
            raise ValueError('넣은 자료의 검증에 실패했습니다')
        db = engine._connect()
        try:
            input_hashes = db.execute('SELECT input_hashes FROM mart_history').fetchall()
            if len(input_hashes) != len(scopes) or any(
                    json.loads(item[0]) != [expected_source_hash] for item in input_hashes):
                raise ValueError('기간별로 자료를 넣는 중 원본 내용이 달라졌습니다')
            tables = {}
            names = [('dim_' + dim.name, 'sk') for dim in model.dimensions]
            names.append(('fact_' + model.fact_table, 'scope,row_key'))
            for table, order in names:
                cursor = db.execute('SELECT * FROM ' + _ident(table) + ' ORDER BY ' + order + ' LIMIT 60')
                tables[table] = (tuple(col[0] for col in cursor.description), cursor.fetchall())
        finally:
            db.close()
        if model.duplicate_grain_policy == 'reject' and sum(x['rows'] for x in catalog['scopes']) != input_rows:
            raise ValueError('원본과 DB에 든 행 수가 다릅니다')
        result = dict(result, input_rows=input_rows, scopes_loaded=len(scopes))
        return PendingDatabase(stage, store, target, source, expected_source_hash, result,
                               catalog, reconciliation, engine.sample(limit=100), tables)
    except BaseException:
        with suppress(OSError):
            shutil.rmtree(stage)
        raise
