"""Exchange saved report definitions with a workspace-bound Excel workbook."""

import hashlib
import json
import os
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from .customer_report import (
    PRESET_IDS, ReportDataset, _dataset_name, _options, _session, _validate_recipe, _write_catalog, numbered_filename,
)
from .database_view import DatabaseView


_META = '_DataRefinery'
_FIRST = 5
_ROWS = 20_000
_BYTES = 16 * 1024 * 1024
_NUMBER_LABELS = {'ko': ('DB 번호', '파일 순번'), 'en': ('Database number', 'File number'),
                  'pl': ('Numer bazy', 'Numer pliku')}
_NUMBER_HELP = {
    'ko': 'DB 번호는 한 번 정합니다. 새 이름을 쓸 보고서에만 파일 순번을 입력하세요. 예: 01-02_보고서.csv',
    'en': 'Set the database number once. Enter a file number only for reports that should get a new CSV name.',
    'pl': 'Ustaw numer bazy raz. Numer pliku wpisuj tylko przy raportach, które mają otrzymać nową nazwę CSV.',
}
_LAYOUT = {
    'ko': (
        ('데이터셋 목록', '출력 열 설정'),
        ('보고서 코드', '데이터셋 이름', '실행 순서', '필터 방식', '필터 열', '필터 값', 'CSV 파일명'),
        ('보고서 코드', '데이터셋 이름(참고)', '원본 열', '구분(참고)', '포함 여부', '출력 순서'),
        ('전체', '값 일치', '미분류'), ('포함', '제외'), ('차원', '팩트 합계'),
        ('파란 칸을 편집하세요. 실행 순서는 10, 20, 30처럼 둘 수 있습니다. 기본 템플릿은 순서만 바꿀 수 있습니다.',
         '기존 열은 행을 지우지 말고 제외로 바꾸세요. 새 열은 빈 행에서 고르세요. 출력은 차원 먼저, 팩트 다음입니다.'),
        ('거래선 월간 수익성', '기본 월별 집계'),
    ),
    'en': (
        ('Datasets', 'Output columns'),
        ('Report code', 'Dataset name', 'Run order', 'Filter mode', 'Filter column', 'Filter value', 'CSV filename'),
        ('Report code', 'Dataset name (reference)', 'Source column', 'Role (reference)', 'Include', 'Column order'),
        ('All', 'Exact match', 'Unmapped'), ('Include', 'Exclude'), ('Dimension', 'Fact total'),
        ('Edit the blue cells. Use run order numbers such as 10, 20, 30. For the built-in template change only the run order.',
         'To remove a column, choose Exclude. Use a blank row to add a column. Dimensions are output before fact totals.'),
        ('Monthly customer profitability', 'Monthly summary'),
    ),
    'pl': (
        ('Zestawy danych', 'Kolumny wyjściowe'),
        ('Kod raportu', 'Nazwa zestawu', 'Kolejność', 'Tryb filtra', 'Kolumna filtra', 'Wartość filtra', 'Nazwa pliku CSV'),
        ('Kod raportu', 'Nazwa zestawu (podgląd)', 'Kolumna źródłowa', 'Rola (podgląd)', 'Uwzględnij', 'Kolejność kolumn'),
        ('Wszystko', 'Dokładna wartość', 'Bez mapowania'), ('Uwzględnij', 'Wyklucz'), ('Wymiar', 'Suma faktów'),
        ('Edytuj niebieskie pola. Użyj kolejności 10, 20, 30. W szablonie zmieniaj tylko kolejność.',
         'Aby usunąć kolumnę, wybierz Wyklucz. Nową kolumnę dodaj w pustym wierszu. Najpierw są wymiary, potem sumy.'),
        ('Miesięczna rentowność klientów', 'Podsumowanie miesięczne'),
    ),
}


class WorkbookSettingsError(ValueError):
    def __init__(self, code, location='', value=''):
        super().__init__(code, location, value)
        self.code, self.location, self.value = code, location, value


@dataclass(frozen=True)
class DatasetChange:
    before: ReportDataset
    after: ReportDataset
    previous_position: int
    position: int

    @property
    def caution(self):
        before, after = self.before.recipe, self.after.recipe
        return (self.before.filename != self.after.filename or set(before.group_by) != set(after.group_by)
                or bool(set(before.columns) - set(after.columns)))


@dataclass(frozen=True)
class WorkbookReview:
    workspace: str
    settings_hash: str
    file_hash: str
    changes: tuple[DatasetChange, ...]
    datasets: tuple[ReportDataset, ...]
    before_database_number: int | None
    database_number: int | None

    @property
    def has_changes(self):
        return bool(self.changes or self.before_database_number != self.database_number)


def _settings_hash(options):
    # Monthly data revisions and periods do not change report settings.
    encoded = json.dumps([options.dimensions, options.measures, options.database_number,
                          [asdict(item) for item in options.datasets]],
                         ensure_ascii=False, sort_keys=True).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def _codes(options):
    return {f'R{number:02}': item for number, item in enumerate(options.datasets, 1)}


def _display_name(dataset, titles):
    return {'profit': titles[0], 'monthly': titles[1]}.get(dataset.id, dataset.recipe.name)


def _filter_cells(recipe, modes):
    if not recipe.filters:
        return modes[0], None, None
    field, value = recipe.filters[0]
    return (modes[1], field, value) if value != '' else (modes[2], field, None)


def _sheet(book, title, help_text, headers, widths):
    page = book.create_sheet(title)
    page.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
    page['A1'] = help_text
    page['A1'].alignment = Alignment(wrap_text=True, vertical='center')
    page.row_dimensions[1].height = 30
    page.freeze_panes = f'C{_FIRST}'
    for column, (header, width) in enumerate(zip(headers, widths), 1):
        cell = page.cell(_FIRST - 1, column, header)
        cell.fill = PatternFill('solid', fgColor='254963')
        cell.font = Font(color='FFFFFF', bold=True)
        page.column_dimensions[get_column_letter(column)].width = width
    return page


def _row(page, values, editable):
    page.append(values)
    for cell in page[page.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = 's'
        cell.fill = PatternFill('solid', fgColor='EAF4FD' if cell.column in editable else 'F2F4F6')


def _choices(book, meta, page, name, values, index, range_):
    if not values:
        return
    for row, value in enumerate(values, 1):
        cell = meta.cell(row, index, value)
        cell.data_type = 's'
    col = get_column_letter(index)
    book.defined_names.add(DefinedName(name, attr_text=f"'{_META}'!${col}$1:${col}${len(values)}"))
    check = DataValidation(type='list', formula1=name, allow_blank=True, showErrorMessage=True, errorStyle='stop')
    page.add_data_validation(check)
    check.add(range_)


def _make_workbook(options, workspace, language):
    names, list_headers, column_headers, filters, include, roles, help_text, titles = _LAYOUT[language]
    db_label, file_label = _NUMBER_LABELS[language]
    book = Workbook()
    book.remove(book.active)
    summary = _sheet(book, names[0], help_text[0], (*list_headers, file_label), (17, 33, 14, 18, 30, 25, 45, 14))
    summary['A2'] = db_label
    summary['B2'] = options.database_number
    summary['B2'].fill = PatternFill('solid', fgColor='F2F4F6' if options.database_number else 'EAF4FD')
    summary['A3'] = _NUMBER_HELP[language]
    columns = _sheet(book, names[1], help_text[1], column_headers, (14, 33, 33, 18, 15, 15))
    meta = book.create_sheet(_META)
    meta.sheet_state = 'veryHidden'
    meta.append((2, workspace, _settings_hash(options), language))
    options_codes = _codes(options)
    custom = []
    summary.column_dimensions['F'].number_format = '@'
    for order, (code, item) in enumerate(options_codes.items(), 1):
        preset = item.id in PRESET_IDS
        name = _display_name(item, titles)
        editable = (3,) if preset else (2, 3, 4, 5, 6) if item.number else (2, 3, 4, 5, 6, 8)
        _row(summary, (code, name, order * 10, *_filter_cells(item.recipe, filters), item.filename, item.number), editable)
        summary.cell(summary.max_row, 6).number_format = '@'
        if preset:
            continue
        custom.append(code)
        count = [0, 0]
        for field in item.recipe.columns:
            kind = int(field not in item.recipe.group_by)
            count[kind] += 10
            _row(columns, (code, name, field, roles[kind], include[0], count[kind]), (5, 6))
        _row(columns, (code, name, None, None, None, None), (3, 5, 6))
    for page, end_column in ((summary, 'H'), (columns, 'F')):
        page.auto_filter.ref = f'A{_FIRST - 1}:{end_column}{page.max_row}'
    last = _FIRST + _ROWS - 1
    for index, (page, name, values, col) in enumerate((
        (summary, 'FilterMode', filters, 'D'), (summary, 'DimensionNames', options.dimensions, 'E'),
        (columns, 'ReportCodes', custom, 'A'), (columns, 'SourceFields', (*options.dimensions, *options.measures), 'C'),
        (columns, 'IncludeChoice', include, 'E'),
    ), 6):
        _choices(book, meta, page, name, values, index, f'{col}{_FIRST}:{col}{last}')
    if max(summary.max_row, columns.max_row) > last:
        raise WorkbookSettingsError('limit')
    return book


def export_settings(engine, path, language):
    target = Path(path).resolve()
    if target.suffix.casefold() != '.xlsx' or engine.workspace.root in target.parents:
        raise WorkbookSettingsError('destination')
    if target.exists():
        raise FileExistsError(target)
    with _session(engine) as (db, model):
        workbook = _make_workbook(_options(engine, db, model), DatabaseView._stamp(db)[0], language)
    fd, filename = tempfile.mkstemp(suffix='.xlsx', dir=target.parent)
    os.close(fd)
    temp = Path(filename)
    try:
        workbook.save(temp)
        if os.name == 'nt':
            os.rename(temp, target)
        else:
            os.link(temp, target)
    finally:
        workbook.close()
        temp.unlink(missing_ok=True)
    return target


def _rows(page, headers):
    last = _FIRST + _ROWS - 1
    if page.max_row is not None and page.max_row > last:
        raise WorkbookSettingsError('limit', page.title)
    head = next(page.iter_rows(min_row=_FIRST - 1, max_row=_FIRST - 1, max_col=len(headers), values_only=True), ())
    if head != headers:
        raise WorkbookSettingsError('layout', f'{page.title}!{_FIRST - 1}')
    for index, cells in enumerate(page.iter_rows(min_row=_FIRST, max_col=len(headers)), _FIRST):
        if index > last:
            raise WorkbookSettingsError('limit', page.title)
        if any(cell.data_type in ('f', 'e') for cell in cells):
            raise WorkbookSettingsError('formula', f'{page.title}!{index}')
        values = tuple(cell.value for cell in cells)
        if any(value is not None for value in values):
            yield f'{page.title}!{index}', values


def _position(value, location):
    if type(value) is not int or not 1 <= value <= 1_000_000:
        raise WorkbookSettingsError('position', location)
    return value


def _read_datasets(page, headers, options, codes, modes, titles, database_number):
    result, positions, custom_names = {}, set(), set()
    numbers = set()
    for location, (code, name, position, mode, field, value, filename, number) in _rows(page, headers):
        if code not in codes or code in result:
            raise WorkbookSettingsError('report_code', location)
        item = codes[code]
        order = _position(position, location)
        if order in positions:
            raise WorkbookSettingsError('duplicate_position', location, order)
        positions.add(order)
        if filename != item.filename:
            raise WorkbookSettingsError('protected', location)
        if item.id in PRESET_IDS:
            if number is not None or name != _display_name(item, titles) or (mode, field, value) != _filter_cells(item.recipe, modes):
                raise WorkbookSettingsError('protected', location)
            result[code] = location, order, item
            continue
        try:
            name = _dataset_name(name if isinstance(name, str) else '')
        except ValueError as error:
            raise WorkbookSettingsError('name', location) from error
        if name.casefold() in custom_names:
            raise WorkbookSettingsError('duplicate_name', location, name)
        custom_names.add(name.casefold())
        if mode == modes[0] and field is None and value is None:
            filters = ()
        elif mode == modes[2] and field in options.dimensions and value is None:
            filters = ((field, ''),)
        elif mode == modes[1] and field in options.dimensions and isinstance(value, str) and value != '':
            filters = ((field, value),)
        else:
            raise WorkbookSettingsError('filter', location)
        if item.number is not None and number != item.number:
            raise WorkbookSettingsError('fixed_number', location)
        if number is not None:
            if not database_number or type(number) is not int or not 1 <= number <= 99 or number in numbers:
                raise WorkbookSettingsError('file_number', location, number)
            numbers.add(number)
            if item.number is None:
                item = replace(item, number=number, filename=numbered_filename(database_number, number, name))
        result[code] = location, order, replace(item, recipe=replace(item.recipe, name=name, filters=filters))
    if result.keys() != codes.keys():
        raise WorkbookSettingsError('missing_dataset', page.title, ', '.join(sorted(codes.keys() - result.keys())))
    return result


def _read_columns(page, headers, options, codes, include):
    fields = {**dict.fromkeys(options.dimensions, 0), **dict.fromkeys(options.measures, 1)}
    result = {code: {} for code, item in codes.items() if item.id not in PRESET_IDS}
    positions = set()
    for location, (code, _, field, _, action, order) in _rows(page, headers):
        if field is None and action is None and order is None:
            continue
        if code not in result:
            raise WorkbookSettingsError('report_code', location)
        if not isinstance(field, str) or field in result[code] or action not in include:
            raise WorkbookSettingsError('column', location, field)
        if action == include[1]:
            # A formerly assigned field may be explicitly excluded after removal from the DB.
            if field not in fields and field not in codes[code].recipe.columns:
                raise WorkbookSettingsError('column', location, field)
            result[code][field] = None
            continue
        if field not in fields:
            raise WorkbookSettingsError('column', location, field)
        position = _position(order, location)
        key = code, fields[field], position
        if key in positions:
            raise WorkbookSettingsError('duplicate_position', location, order)
        positions.add(key)
        result[code][field] = fields[field], position
    for code, rows in result.items():
        missing = set(codes[code].recipe.columns) - rows.keys()
        if missing:
            raise WorkbookSettingsError('missing_columns', f'{page.title} · {code}', ', '.join(sorted(missing)))
        result[code] = [field for field, order in sorted(
            ((field, order) for field, order in rows.items() if order is not None), key=lambda pair: pair[1],
        )]
    return result


def _read_book(path, options, workspace):
    with Path(path).open('rb') as stream:
        data = stream.read(_BYTES + 1)
    if len(data) > _BYTES:
        raise WorkbookSettingsError('limit')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 4 * _BYTES:
                raise WorkbookSettingsError('limit')
        book = load_workbook(BytesIO(data), read_only=True, keep_links=False)
    except (BadZipFile, KeyError, ValueError, OSError) as error:
        if isinstance(error, WorkbookSettingsError):
            raise
        raise WorkbookSettingsError('layout') from error
    with closing(book):
        try:
            version, original, stamp, language = next(book[_META].iter_rows(max_row=1, max_col=4, values_only=True))
            names, main_headers, column_headers, filters, include, _, _, titles = _LAYOUT[language]
            summary, columns = (book[name] for name in names)
        except (KeyError, StopIteration, ValueError) as error:
            raise WorkbookSettingsError('layout') from error
        if version != 2:
            raise WorkbookSettingsError('layout')
        if original != workspace:
            raise WorkbookSettingsError('different_db')
        if stamp != _settings_hash(options):
            raise WorkbookSettingsError('stale')
        database_number = summary['B2'].value
        if (database_number is not None and (type(database_number) is not int or not 1 <= database_number <= 99)
                or options.database_number is not None and database_number != options.database_number):
            raise WorkbookSettingsError('db_number', f'{summary.title}!B2')
        codes = _codes(options)
        datasets = _read_datasets(summary, (*main_headers, _NUMBER_LABELS[language][1]), options, codes, filters, titles, database_number)
        selected = _read_columns(columns, column_headers, options, codes, include)
    ordered, changes = [], []
    previous = {code: index for index, code in enumerate(codes, 1)}
    for position, (code, (location, _, item)) in enumerate(sorted(datasets.items(), key=lambda pair: pair[1][1]), 1):
        if code in selected:
            columns = tuple(selected[code])
            groups = tuple(field for field in columns if field in options.dimensions)
            recipe = replace(item.recipe, group_by=groups, columns=columns)
            try:
                _validate_recipe(recipe, options)
            except ValueError as error:
                raise WorkbookSettingsError('recipe', location) from error
            item = replace(item, recipe=recipe)
        ordered.append(item)
        if item != codes[code] or position != previous[code]:
            changes.append(DatasetChange(codes[code], item, previous[code], position))
    return WorkbookReview(workspace, stamp, hashlib.sha256(data).hexdigest(), tuple(changes), tuple(ordered),
                          options.database_number, database_number)


def preview_settings(engine, path):
    with _session(engine) as (db, model):
        return _read_book(path, _options(engine, db, model), DatabaseView._stamp(db)[0])


def apply_settings(engine, path, approved):
    with _session(engine, editing_catalog=True) as (db, model):
        options = _options(engine, db, model)
        current = _read_book(path, options, DatabaseView._stamp(db)[0])
        if current != approved:
            raise WorkbookSettingsError('changed_file')
        if current.has_changes:
            _write_catalog(engine, current.datasets, current.database_number)
        return replace(options, datasets=current.datasets, database_number=current.database_number)
