"""Read-only monthly profitability report for Excel."""

import csv
import json
import os
import re
import tempfile
from uuid import uuid4
from contextlib import closing, contextmanager
from dataclasses import dataclass
from decimal import Decimal, localcontext
from pathlib import Path

from src.atomic_write import atomic_write_json

from .database_view import DatabaseView, _json_text
from .engine import _ident
from .model import ExportDefinition
from .recipes import MartRecipe, recipe_from_dict, recipe_to_dict
from .storage import WorkspaceStore


REPORT_FILENAME = 'profit_customer_monthly.csv'
GROUPS = (
    'YYYYMM', 'Subsidiary', 'Subsidiary(R&R)', 'Bill To Customer', 'Bill To Customer Name', 'Others',
    'Division', 'Product Lvl4 Code', 'Product Lvl4', 'Model Suffix',
)
MEASURES = (
    'Sales Qty', 'Gross Sales', 'Sales Deduction', 'Net Sales', 'COGS', 'SG&A', 'Operating Income',
    'Material Cost', 'Conversion Cost', 'Selling', 'Variable COGS', 'Fixed COGS', 'Variable SG&A',
    'Fixed SG&A', 'Marginal Profit', 'Contribution Profit',
)
PREVIEW_LIMIT = 50
PRESET_IDS = frozenset(('profit', 'monthly'))
_MONTHLY_MEASURES = 'monthly_measures'


class ReportChangedError(ValueError):
    """The preview no longer represents the report being saved."""


@dataclass(frozen=True)
class ReportDataset:
    id: str
    filename: str
    recipe: MartRecipe
    number: int | None = None


@dataclass(frozen=True)
class ReportOptions:
    periods: tuple[str, ...]
    dimensions: tuple[str, ...]
    measures: tuple[str, ...]
    datasets: tuple[ReportDataset, ...]
    database_number: int | None = None


@dataclass(frozen=True)
class ReportPreview:
    workspace: Path
    stamp: tuple[str, int]
    dataset: ReportDataset
    start: str
    end: str
    total_rows: int
    blank_key_rows: int
    rows: tuple
    checks: tuple

    @property
    def matches(self):
        return not self.blank_key_rows and all(source == output and missing == 0 for _, source, output, missing in self.checks)


@contextmanager
def _session(engine, *, editing_catalog=False):
    with engine.workspace.lock(read_only=not editing_catalog), closing(engine._connect()) as db:
        db.execute('BEGIN TRANSACTION')
        DatabaseView._model(db)
        yield db, json.loads(db.execute("SELECT value FROM mart_meta WHERE key='model'").fetchone()[0])


def _catalog_path(engine):
    path = engine.workspace.root / WorkspaceStore.REPORT_CATALOG
    if path.resolve() != path:
        raise ValueError('The report catalog cannot be a symbolic link.')
    return path


def _read_catalog(engine):
    path = _catalog_path(engine)
    if not path.is_file():
        return [], 0, None
    payload = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(payload, dict) or payload.get('version') != 1 or not isinstance(payload.get('datasets'), list):
        raise ValueError('Invalid report catalog format.')
    result = []
    database_number = payload.get('database_number')
    if database_number is not None and (type(database_number) is not int or not 1 <= database_number <= 99):
        raise ValueError('Invalid database number.')
    for data in payload['datasets']:
        token = data['id']
        if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
            raise ValueError('Invalid report dataset ID.')
        filename = data['filename']
        number = data.get('number')
        if number is not None and (not database_number or type(number) is not int or not 1 <= number <= 99):
            raise ValueError('Invalid report file number.')
        pattern = (rf'{database_number:02}-{number:02}_[^<>:"/\\|?*\x00-\x1f]+\.csv' if number is not None
                   else r'[^<>:"/\\|?*\x00-\x1f]+_[0-9a-f]{8}\.csv')
        if not isinstance(filename, str) or Path(filename).name != filename or not re.fullmatch(pattern, filename):
            raise ValueError('Invalid report CSV filename.')
        result.append(ReportDataset(token, filename, recipe_from_dict(data['recipe']), number))
    if (len({item.id for item in result}) != len(result)
            or len({item.filename.casefold() for item in result}) != len(result)):
        raise ValueError('Duplicate report dataset ID or CSV filename.')
    numbers = [item.number for item in result if item.number is not None]
    if len(set(numbers)) != len(numbers):
        raise ValueError('Duplicate report file number.')
    position = payload.get('preset_position', 0)
    if type(position) is not int or not 0 <= position <= len(result):
        raise ValueError('Invalid report catalog order.')
    return result, position, database_number


def _write_catalog(engine, datasets, database_number=None):
    saved = [item for item in datasets if item.id not in PRESET_IDS]
    position = next((index for index, item in enumerate(datasets) if item.id in PRESET_IDS), 0)
    atomic_write_json(_catalog_path(engine), {'version': 1, 'preset_position': position, 'database_number': database_number, 'datasets': [
        {'id': item.id, 'filename': item.filename, 'recipe': recipe_to_dict(item.recipe), 'number': item.number} for item in saved
    ]}, windows_user_owned=True)


def choose_monthly_measures(engine, *, excluded=()):
    """Fix the monthly summary's columns once, while the database is being created.

    One blank amount empties that month's total and blocks saving, so columns with blanks stay out.
    Databases without this entry keep their single-column summary, because team files may use it.
    """
    with engine.workspace.lock(), closing(engine._connect(create=True)) as db:
        model = json.loads(db.execute("SELECT value FROM mart_meta WHERE key='model'").fetchone()[0])
        measures = [m for m in model['measures'] if not {m['column'], m['name']} & set(excluded)]
        if not measures:
            return
        counts = ','.join('COUNT(' + _ident(m['name']) + ')' for m in measures)
        total, *filled = db.execute('SELECT COUNT(*),' + counts + ' FROM ' + _ident('fact_' + model['fact_table'])).fetchone()
        # With blanks everywhere, one column is still better than falling back to an excluded subtotal.
        columns = [m['column'] for m, count in zip(measures, filled) if count == total] or [measures[0]['column']]
        db.execute('INSERT INTO mart_meta VALUES (?, ?)', [_MONTHLY_MEASURES, json.dumps(columns, ensure_ascii=False)])


def _sum_measures(model):
    available = {m['column']: m for m in model['measures'] if m.get('aggregation', 'sum') == 'sum'}
    return available, tuple(dict.fromkeys([*(m for m in MEASURES if m in available), *available]))


def monthly_measures(db, model):
    """The monthly summary's columns: the ones fixed at creation, or one for a database without that entry."""
    _, measures = _sum_measures(model)
    saved = db.execute('SELECT value FROM mart_meta WHERE key=?', [_MONTHLY_MEASURES]).fetchone()
    chosen = json.loads(saved[0]) if saved else ()
    return tuple(name for name in measures if name in chosen) or measures[:1]


def _options(engine, db, model):
    fields = [model['period_column'], *model.get('partition_columns', ()), *model.get('row_key_columns', ())]
    managed = {}
    for dim in model['dimensions']:
        fields.extend((*dim['key_columns'], *dim.get('attributes', ())))
    used = {name.casefold() for name in fields} | {m['column'].casefold() for m in model['measures']}
    for dim in model['dimensions']:
        for field in DatabaseView._user_fields(db, dim['name']):
            if field.casefold() in used:
                raise ValueError(f'A managed field conflicts with another report field: {field}')
            used.add(field.casefold())
            fields.append(field)
            managed[field] = dim
    groups = tuple(dict.fromkeys([*(field for field in GROUPS if field in fields), *fields]))
    available, measures = _sum_measures(model)
    period = model['period_column']
    periods = tuple(sorted({json.loads(scope)[period] for scope, in db.execute('SELECT scope FROM mart_scopes').fetchall()}))
    saved, position, database_number = _read_catalog(engine)
    customer = managed.get('Others', {})
    compatible = (period == 'YYYYMM' and 'Ship To Customer' in customer.get('key_columns', ())
                  and {'Bill To Customer', 'Bill To Customer Name'} <= set(customer.get('attributes', ()))
                  and set(GROUPS) <= set(groups) and set(MEASURES) <= set(measures)
                  and all(available[m].get('unit', '').strip().casefold() == ('qty' if m == 'Sales Qty' else 'usd')
                          for m in MEASURES))
    if compatible:
        base = ReportDataset('profit', REPORT_FILENAME, MartRecipe('profit', group_by=GROUPS, columns=GROUPS+MEASURES))
        saved.insert(position, base)
    elif measures:
        shown = monthly_measures(db, model)
        base = ReportDataset('monthly', 'monthly_summary.csv', MartRecipe('monthly', group_by=(period,), columns=(period, *shown)))
        saved.insert(position, base)
    return ReportOptions(periods, groups, measures, tuple(saved), database_number)


def _validate_recipe(recipe, options):
    groups = tuple(recipe.group_by)
    measures = tuple(field for field in recipe.columns if field not in groups)
    if (recipe.mode != 'wide_raw' or not groups or not measures or len(set(recipe.columns)) != len(recipe.columns)
            or len(set(groups)) != len(groups) or recipe.columns != groups + measures
            or not set(groups) <= set(options.dimensions) or not set(measures) <= set(options.measures)
            or len(groups) > 16 or len(recipe.filters) > 1
            or any(field not in options.dimensions for field, _ in recipe.filters)):
        raise ValueError('Choose valid dimension and SUM measure columns and at most one dimension filter.')
    return measures


def _dataset_name(name):
    normalized = name.strip()
    if not normalized or any(ord(char) < 32 for char in normalized) or len(normalized) > 100:
        raise ValueError('Choose a dataset name of 1 to 100 characters.')
    return normalized


def numbered_filename(database_number, number, name):
    stem = re.sub(r'[^\w-]+', '_', name).strip('_')[:48] or 'dataset'
    return f'{database_number:02}-{number:02}_{stem}.csv'


def save_dataset(engine, recipe, previous=None):
    """Store a definition. Concurrent edits may not replace an older copy silently."""
    with _session(engine, editing_catalog=True) as (db, model):
        options = _options(engine, db, model)
        _validate_recipe(recipe, options)
        normalized = _dataset_name(recipe.name)
        saved = [item for item in options.datasets if item.id not in PRESET_IDS]
        ordered = list(options.datasets)
        if previous is not None and previous not in saved:
            raise ReportChangedError('The saved dataset changed. Refresh before editing it again.')
        if any(item.recipe.name.casefold() == normalized.casefold() and item != previous for item in saved):
            raise ValueError('A dataset with this name already exists.')
        recipe = MartRecipe(normalized, group_by=recipe.group_by, columns=recipe.columns, filters=recipe.filters)
        if previous is None:
            token = uuid4().hex
            stem = re.sub(r'[^\w-]+', '_', normalized).strip('_')[:48] or 'dataset'
            dataset = ReportDataset(token, f'{stem}_{token[:8]}.csv', recipe)
            if any(item.filename.casefold() == dataset.filename.casefold() for item in saved):
                raise ValueError('The generated CSV filename already exists. Save the settings again.')
            ordered.append(dataset)
        else:
            dataset = ReportDataset(previous.id, previous.filename, recipe, previous.number)
            ordered[ordered.index(previous)] = dataset
        _write_catalog(engine, ordered, options.database_number)
        return dataset


def report_options(engine):
    with _session(engine) as (db, model):
        return _options(engine, db, model)


def _read_checks(db, engine, model, measures, start, end, filters):
    sum_sql = ','.join('SUM(' + _ident(field) + ')' for field in measures)
    from_sql, args = engine._build_filtered_source(db, model, measures, (), start, end, None)
    joined = db.execute('SELECT COUNT(*),' + sum_sql + from_sql, args).fetchone()
    measure_ids = {m['column']: m['name'] for m in model['measures']}
    raw_sums = ','.join('SUM(' + _ident(measure_ids[name]) + ')' for name in measures)
    raw = db.execute('SELECT COUNT(*),' + raw_sums + ' FROM ' + _ident('fact_' + model['fact_table'])
                     + ' WHERE ' + _json_text('scope', model['period_column']) + ' BETWEEN ? AND ?', [start, end]).fetchone()
    if raw != joined:
        raise ValueError('The fact totals do not match the totals after joining dimensions.')
    if not filters:
        return raw[1:]
    from_sql, args = engine._build_filtered_source(db, model, measures, filters, start, end, None)
    return db.execute('SELECT ' + sum_sql + from_sql, args).fetchone()


def _run_report(engine, db, model, options, dataset, start, end, *, expected=None, destination=None, writer=None):
    if dataset not in options.datasets:
        raise ReportChangedError('The saved dataset changed. Refresh and preview it again.')
    recipe = dataset.recipe
    measures = _validate_recipe(recipe, options)
    if start not in options.periods or end not in options.periods or start > end:
        raise ValueError('Select a valid stored month range.')
    definition = ExportDefinition(recipe.name, recipe.columns, group_by=recipe.group_by,
                                  filters=recipe.filters, period_start=start, period_end=end)
    keys = {model['period_column'], 'Bill To Customer', *model.get('row_key_columns', ())}
    for dim in model['dimensions']:
        keys.update(dim['key_columns'])
    required = tuple(i for i, field in enumerate(recipe.group_by) if field in keys)
    measure_start = len(recipe.group_by)
    with localcontext() as decimal:
        decimal.prec = 100
        stamp = DatabaseView._stamp(db)
        if expected is not None and (expected.workspace != engine.workspace.root or expected.stamp != stamp):
            raise ReportChangedError('The database changed. Preview the report again before saving.')
        if destination is not None:
            if any(destination == Path(path).resolve() for path, in db.execute('SELECT path FROM mart_inputs').fetchall()):
                raise ValueError('Choose a report filename that differs from the original CSV.')
        decision = engine._capacity('export', engine.workspace.database.stat().st_size, definition=definition,
                                    scope=None, model=model, db=db, destination=destination or engine.workspace.root)
        if not isinstance(decision, dict) or decision.get('allowed') is not True:
            reason = decision.get('reason') if isinstance(decision, dict) else None
            raise ValueError('Report capacity check failed: ' + (reason or 'unknown'))
        source = _read_checks(db, engine, model, measures, start, end, recipe.filters)
        cursor = engine._export_query(db, model, definition, None, order_groups=True)
        sample = []
        totals = [Decimal(0) for _ in measures]
        blanks = [0 for _ in measures]
        count = blank_key_rows = 0
        if writer is not None:
            writer.writerow(definition.columns)
        while batch := cursor.fetchmany(1000):
            engine._remaining(destination or engine.workspace.root)
            sample.extend(batch[:max(0, PREVIEW_LIMIT - len(sample))])
            count += len(batch)
            for record in batch:
                if any(record[i] is None or not record[i].strip() for i in required):
                    blank_key_rows += 1
                for index, value in enumerate(record[measure_start:]):
                    if value is None:
                        blanks[index] += 1
                    else:
                        totals[index] += value
            if writer is not None:
                writer.writerows(tuple(format(value, 'f') if isinstance(value, Decimal) else value for value in row)
                                 for row in batch)
        checks = tuple((name, original if original is not None else Decimal(0), total, blank)
                       for name, original, total, blank in zip(measures, source, totals, blanks))
        return ReportPreview(engine.workspace.root, stamp, dataset, start, end, count, blank_key_rows, tuple(sample), checks)


def preview_report(engine, start, end, dataset=None):
    with _session(engine) as (db, model):
        options = _options(engine, db, model)
        if not options.datasets:
            raise ValueError('The database has no available datasets.')
        default = next((item for item in options.datasets if item.id in PRESET_IDS), options.datasets[0])
        return _run_report(engine, db, model, options, dataset or default, start, end)


def _save_csv(engine, db, model, options, dataset, start, end, filename, preview=None):
    if dataset not in options.datasets:
        raise ReportChangedError('The saved dataset changed. Refresh and preview it again.')
    target = Path(filename)
    if target.is_symlink():
        raise ValueError('Choose a CSV filename that is not a symbolic link.')
    target = target.resolve()
    if target.suffix.casefold() != '.csv' or engine.workspace.root in target.parents:
        raise ValueError('Choose a CSV destination outside the workspace.')
    if target.exists():
        raise FileExistsError('Choose a new CSV filename. The existing file was kept.')
    fd, name = tempfile.mkstemp(suffix='.tmp', prefix='.profit-', dir=target.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8-sig', newline='') as handle:
            current = _run_report(engine, db, model, options, dataset, start, end,
                                  expected=preview, destination=target, writer=csv.writer(handle))
            if preview is not None and current != preview:
                raise ReportChangedError('The report changed. Preview it again before saving.')
            if not current.total_rows or not current.matches:
                raise ValueError('The report has no rows or its totals or keys failed validation.')
            handle.flush()
            os.fsync(handle.fileno())
        if os.name == 'nt':
            os.rename(temp, target)  # Windows refuses to overwrite an existing destination.
        else:
            os.link(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target


def save_report_csv(engine, preview, filename):
    if not preview.total_rows or not preview.matches:
        raise ValueError('The report has no rows or its totals or keys failed validation.')
    with _session(engine) as (db, model):
        return _save_csv(engine, db, model, _options(engine, db, model), preview.dataset,
                         preview.start, preview.end, filename, preview)


def save_report_batch(engine, datasets, start, end, folder):
    """Save in selected order under one DB snapshot, leaving failed items separate."""
    import duckdb

    outcomes = []
    with _session(engine) as (db, model):
        options = _options(engine, db, model)
        stamp = DatabaseView._stamp(db)
        stopped = False
        for dataset in datasets:
            if stopped:
                outcomes.append((dataset.id, None, 'Skipped because the database snapshot could not be verified.'))
                continue
            try:
                path = _save_csv(engine, db, model, options, dataset, start, end, Path(folder) / dataset.filename)
            except (OSError, ValueError, duckdb.Error) as error:
                outcomes.append((dataset.id, None, str(error)))
                try:
                    stopped = DatabaseView._stamp(db) != stamp
                except duckdb.Error:
                    try:
                        # The workspace lock and read-only connection still exclude writers.
                        db.execute('ROLLBACK')
                        db.execute('BEGIN TRANSACTION')
                        stopped = DatabaseView._stamp(db) != stamp
                    except duckdb.Error:
                        stopped = True
            else:
                outcomes.append((dataset.id, path, ''))
    return outcomes
