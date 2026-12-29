"""Browse the loaded fact, dimensions and checks of an existing database."""

from decimal import Decimal

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QPushButton, QSplitter, QTabWidget, QTableView, QVBoxLayout, QWidget,
)

from src.background_jobs import JobCallbacks
from src.mart.database_view import DatabaseView, PAGE_SIZE, managed_label, saved_workspaces
from src.mart.storage import WorkspaceBusyError


_TEXT = {
    'db': ('DB 선택', 'Select database', 'Wybierz bazę'),
    'refresh': ('새로고침', 'Refresh', 'Odśwież'),
    'choose': ('확인할 DB를 선택하세요.', 'Select a database to inspect.', 'Wybierz bazę do sprawdzenia.'),
    'empty': ('저장된 DB가 없습니다. 새 DB를 만든 뒤 여기서 다시 열 수 있습니다.',
              'No saved databases. Once created, a database can be opened here.',
              'Brak zapisanych baz. Utworzoną bazę można otworzyć tutaj.'),
    'reading': ('DB를 확인하고 있습니다…', 'Reading database…', 'Odczyt bazy…'),
    'locked': ('다른 작업이 이 DB를 사용 중입니다. 잠시 뒤 새로고침하세요.',
               'Another job is using this database. Refresh in a moment.',
               'Baza jest używana przez inne zadanie. Odśwież za chwilę.'),
    'close_wait': ('조회가 끝나면 창을 닫을 수 있습니다.', 'You can close the window when the query finishes.',
                   'Okno można zamknąć po zakończeniu zapytania.'),
    'error': ('DB를 읽을 수 없습니다. 이 메시지에 마우스를 올리면 상세 원인이 나옵니다.',
              'Could not read the database. Point to this message for details.',
              'Nie można odczytać bazy. Wskaż ten komunikat, aby zobaczyć szczegóły.'),
    'changed': ('DB가 변경됐습니다. 새로고침해 최신 결과를 확인하세요.',
                'The database changed. Refresh to see the latest results.',
                'Baza uległa zmianie. Odśwież, aby zobaczyć aktualny wynik.'),
    'missing_table': ('해당 묶음을 찾을 수 없습니다. 왼쪽 목록에서 확인할 표를 선택하세요.',
                      'The group could not be found. Select a table on the left.',
                      'Nie znaleziono grupy. Wybierz tabelę z listy po lewej.'),
    'missing_database': ('해당 DB를 찾을 수 없습니다. 새로고침하거나 목록에서 DB를 선택하세요.',
                         'The requested database could not be found. Refresh or select a database.',
                         'Nie znaleziono wybranej bazy. Odśwież widok lub wybierz bazę.'),
    'summary': ('자료 {actual:,}행 · 넣은 기록 {recorded:,}행 · 숫자 열 {measures}개',
                '{actual:,} rows · {recorded:,} rows in the records · {measures} number columns',
                'Wiersze: {actual:,} · w zapisach: {recorded:,} · kolumny liczbowe: {measures}'),
    'fact': ('자료', 'Data', 'Dane'),
    'dimension': ('대상별 묶음', 'Group', 'Grupa'),
    'data': ('데이터', 'Data', 'Dane'),
    'columns': ('열·키', 'Columns and keys', 'Kolumny i klucze'),
    'relationships': ('관계도', 'Relationships', 'Relacje'),
    'verify': ('행 수·합계 비교', 'Compare totals', 'Porównanie sum'),
    'history': ('자료 넣은 기록', 'Added data', 'Dodane dane'),
    'history_head': ('변경 번호|기간|넣은 행 수', 'Revision|Period|Rows added', 'Rewizja|Okres|Dodane wiersze'),
    'history_help': ('최근에 자료를 넣은 기록을 최대 50건 표시합니다.', 'Shows up to 50 recent additions.', 'Do 50 ostatnich wpisów.'),
    'all_periods': ('전체 기간', 'All periods', 'Wszystkie okresy'),
    'find_row': ('월, 구분 열, 묶음의 값 검색', 'Search periods, keys or group values', 'Szukaj okresu, klucza lub wartości grupy'),
    'find_measure': ('숫자 열 검색', 'Find a number column', 'Znajdź kolumnę liczbową'),
    'search': ('검색', 'Search', 'Szukaj'),
    'all_measures': ('숫자 열 모두 보기', 'Show all number columns', 'Pokaż wszystkie kolumny liczbowe'),
    'previous': ('이전', 'Previous', 'Wstecz'),
    'next': ('다음', 'Next', 'Dalej'),
    'page': ('{total:,}행 중 {start:,}–{end:,}행', 'Rows {start:,}–{end:,} of {total:,}', 'Wiersze {start:,}–{end:,} z {total:,}'),
    'no_rows': ('조건에 맞는 행이 없습니다.', 'No rows match the filters.', 'Brak wierszy pasujących do filtrów.'),
    'no_measures': ('검색한 숫자 열이 없습니다. 행을 구분하는 열만 표시합니다.', 'No matching number columns. Showing only the columns that identify a row.', 'Brak pasujących kolumn liczbowych. Widoczne są tylko kolumny identyfikujące wiersz.'),
    'unmapped_hint': ('조회 결과 중 분류가 빈 항목 {count:,}개',
                      '{count:,} items without a classification in these results', 'Wyniki bez klasyfikacji: {count:,}'),
    'map_missing': ('빈 분류 채우기', 'Fill in classifications', 'Uzupełnij klasyfikację'),
    'column_head': ('열|저장 형식|역할|원본 열 또는 단위', 'Column|Storage type|Role|Source column or unit', 'Kolumna|Typ zapisu|Rola|Kolumna źródłowa lub jednostka'),
    'grain': ('한 행을 구분하는 열 · {keys}', 'Columns that identify a row · {keys}', 'Kolumny identyfikujące wiersz · {keys}'),
    'natural_key': ('대상 구분 열', 'Identifies an item', 'Identyfikuje element'),
    'source_attr': ('원본 설명 열', 'Column from the source', 'Kolumna ze źródła'),
    'managed_attr': ('분류 열', 'Classification column', 'Kolumna klasyfikacji'),
    'measure': ('숫자 열', 'Number column', 'Kolumna liczbowa'),
    'relation_head': ('출발 테이블|연결 키 (FK)|→|도착 테이블|기본 키 (PK)',
                      'From table|Foreign key|→|To table|Primary key', 'Tabela źródłowa|Klucz obcy|→|Tabela docelowa|Klucz podstawowy'),
    'relation_help': ('DuckDB에 저장된 실제 연결입니다. 연결 행을 더블클릭하면 묶음의 자료를 엽니다.',
                      'These links are stored in DuckDB. Double-click a link to open its group.',
                      'To relacje zapisane w DuckDB. Kliknij dwukrotnie, aby otworzyć grupę.'),
    'verify_help': ('자료를 넣을 때 기록한 행 수와 숫자 열의 합계를 현재 DB와 비교합니다.',
                    'Compare the row counts and totals recorded when data was added against the current database.',
                    'Porównaj liczby wierszy i sumy zapisane przy dodawaniu danych z bieżącą bazą.'),
    'run_verify': ('저장 기록과 비교', 'Compare with saved records', 'Porównaj z zapisami'),
    'verify_head': ('기간|넣은 파일|항목|저장 기록|현재 DB|결과',
                     'Period|Added file|Check|Recorded|Current DB|Result',
                     'Okres|Dodany plik|Pozycja|Zapis|Bieżąca baza|Wynik'),
    'verify_summary': ('{period} · 비교 {matched:,}/{checks:,}개 일치 · 넣은 기록이 없는 행 {untracked:,}개',
                       '{period} · {matched:,}/{checks:,} checks match · {untracked:,} rows without a record',
                       '{period} · zgodne porównania: {matched:,}/{checks:,} · wiersze bez zapisu: {untracked:,}'),
    'verify_empty': ('비교할 기록이 없습니다.', 'No records to compare.', 'Brak zapisów do porównania.'),
    'match': ('일치', 'Match', 'Zgodne'),
    'different': ('차이', 'Difference', 'Różnica'),
    'row_count': ('행 수', 'Row count', 'Liczba wierszy'),
}


class _GridModel(QAbstractTableModel):
    def __init__(self, owner, *, grouped=False):
        super().__init__(owner)
        self.headers, self.rows = (), ()
        self.grouped = grouped

    def replace(self, headers=(), rows=()):
        self.beginResetModel()
        self.headers, self.rows = headers, rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        value = self.rows[index.row()][index.column()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            if self.grouped and isinstance(value, (int, Decimal)):
                return f'{value:,d}' if isinstance(value, int) else f'{value:,f}'
            return '' if value is None else str(value)
        if role == Qt.ItemDataRole.TextAlignmentRole and isinstance(value, (int, Decimal)):
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if (orientation == Qt.Orientation.Horizontal and 0 <= section < len(self.headers)
                and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole)):
            return self.headers[section]
        return super().headerData(section, orientation, role)


class DatabaseViewPage(QWidget):
    mapping_requested = Signal(object, str)

    def __init__(self, language, runner, registry):
        super().__init__()
        self.language, self.runner, self.registry = language, runner, registry
        self.overview = self.result = self.report = None
        self.filters = {}
        self.offset = 0
        self.busy = False
        self._status = 'choose'
        self._details = ''
        self._first_page_pending = False
        self._resume_request = None
        self._retry_target = None
        self._build()
        self.apply_language(language)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    @staticmethod
    def _label():
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    @staticmethod
    def _grid():
        view = QTableView()
        view.setModel(_GridModel(view))
        view.setAlternatingRowColors(True)
        view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        view.setWordWrap(False)
        view.horizontalHeader().setDefaultSectionSize(135)
        view.verticalHeader().setDefaultSectionSize(24)
        return view

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        outer.addLayout(top)
        self.db_label, self.summary = self._label(), self._label()
        self.databases, self.refresh_button = QComboBox(), QPushButton()
        self.databases.setMinimumContentsLength(12)
        for widget in (self.db_label, self.databases, self.refresh_button, self.summary):
            top.addWidget(widget)
        top.addStretch(1)

        split = QSplitter()
        outer.addWidget(split, 1)
        self.tables = QListWidget()
        self.tables.setMinimumWidth(160)
        self.tables.setTextElideMode(Qt.TextElideMode.ElideNone)
        split.addWidget(self.tables)
        self.tabs = QTabWidget()
        split.addWidget(self.tabs)
        split.setSizes([245, 850])
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)

        self.data_view, self.columns_view, self.relations_view, self.verify_view, self.history_view = (self._grid() for _ in range(5))
        layouts = []
        for _ in range(5):
            tab = QWidget()
            self.tabs.addTab(tab, '')
            layouts.append(QVBoxLayout(tab))
        data, columns, relations, verify, history = layouts

        filters = QHBoxLayout()
        data.addLayout(filters)
        self.periods, self.row_search, self.search_button = QComboBox(), QLineEdit(), QPushButton()
        self.field_search, self.all_measures = QLineEdit(), QCheckBox()
        for widget in (self.periods, self.row_search, self.field_search, self.search_button, self.all_measures):
            filters.addWidget(widget)
        for edit in (self.row_search, self.field_search):
            edit.setClearButtonEnabled(True)
            edit.returnPressed.connect(self._search)
        mapping_actions = QHBoxLayout()
        self.mapping_hint, self.mapping_button = self._label(), QPushButton()
        self.mapping_hint.setWordWrap(True)
        self.mapping_hint.setStyleSheet('background: #FFF2DB; color: #713C0D; border-radius: 4px; padding: 5px 8px;')
        mapping_actions.addWidget(self.mapping_hint, 1)
        mapping_actions.addWidget(self.mapping_button)
        data.addLayout(mapping_actions)
        data.addWidget(self.data_view, 1)
        pager = QHBoxLayout()
        data.addLayout(pager)
        self.page_label, self.previous, self.next = self._label(), QPushButton(), QPushButton()
        pager.addWidget(self.page_label, 1)
        pager.addWidget(self.previous)
        pager.addWidget(self.next)

        self.key_help, self.relation_help, self.verify_help = self._label(), self._label(), self._label()
        self.key_help.setWordWrap(True)
        columns.addWidget(self.key_help)
        columns.addWidget(self.columns_view)
        self.relation_help.setWordWrap(True)
        relations.addWidget(self.relation_help)
        relations.addWidget(self.relations_view)
        verify_actions = QHBoxLayout()
        self.verify_period, self.verify_button = QComboBox(), QPushButton()
        verify_actions.addWidget(self.verify_period)
        verify_actions.addWidget(self.verify_button)
        verify_actions.addStretch(1)
        verify.addLayout(verify_actions)
        self.verify_help.setWordWrap(True)
        verify.addWidget(self.verify_help)
        verify.addWidget(self.verify_view, 1)
        self.history_help = self._label()
        history.addWidget(self.history_help)
        history.addWidget(self.history_view, 1)
        self.status = self._label()
        outer.addWidget(self.status)

        self.databases.currentIndexChanged.connect(self._select_database)
        self.refresh_button.clicked.connect(lambda: self.open_existing(refresh=True))
        self.tables.currentRowChanged.connect(self._select_table)
        self.periods.currentIndexChanged.connect(self._search)
        self.search_button.clicked.connect(self._search)
        self.all_measures.toggled.connect(self._search)
        self.previous.clicked.connect(lambda: self._turn_page(-1))
        self.next.clicked.connect(lambda: self._turn_page(1))
        self.relations_view.doubleClicked.connect(self._open_relation)
        self.verify_period.currentIndexChanged.connect(self._clear_report)
        self.verify_button.clicked.connect(self._verify)
        self.mapping_button.clicked.connect(self._open_mapping)

    def apply_language(self, language):
        self.language = language
        self.db_label.setText(self.t('db'))
        self.databases.setPlaceholderText(self.t('choose'))
        self.refresh_button.setText(self.t('refresh'))
        for index, key in enumerate(('data', 'columns', 'relationships', 'verify', 'history')):
            self.tabs.setTabText(index, self.t(key))
        self.row_search.setPlaceholderText(self.t('find_row'))
        self.field_search.setPlaceholderText(self.t('find_measure'))
        self.search_button.setText(self.t('search'))
        self.all_measures.setText(self.t('all_measures'))
        self.previous.setText(self.t('previous'))
        self.next.setText(self.t('next'))
        self.verify_button.setText(self.t('run_verify'))
        self.relation_help.setText(self.t('relation_help'))
        self.history_help.setText(self.t('history_help'))
        self.mapping_button.setText(self.t('map_missing'))
        for combo in (self.periods, self.verify_period):
            if combo.count():
                combo.setItemText(0, self.t('all_periods'))
        self._render_metadata()
        self._render_report()
        self._render_status()

    def open_existing(self, *, refresh=False, preferred=None, table=None):
        if self.busy:
            self._resume_request = (refresh, preferred, table)
            return
        if refresh and preferred is None and table is None and self._retry_target is not None:
            preferred, table = self._retry_target
        current = self.databases.currentData()
        selected = preferred or current
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            self._retry_target = (preferred, table) if preferred is not None else None
            self._job_error(error)
            return
        self.databases.blockSignals(True)
        self.databases.clear()
        for path in workspaces:
            self.databases.addItem(path.name, path)
        self.databases.setCurrentIndex(workspaces.index(selected) if selected in workspaces else (0 if workspaces and preferred is None else -1))
        self.databases.blockSignals(False)
        if (table is None and (not refresh or self._status == 'locked') and selected == current
                and selected in workspaces and self.overview is not None):
            self._run(lambda view: view.stamp(), self._resume_view)
            return
        self._select_database(table=table, preferred=preferred)

    def _clear_data(self):
        self.overview = self.result = self.report = None
        self.filters = {}
        self.tables.blockSignals(True)
        self.tables.clear()
        self.tables.blockSignals(False)
        self._render_metadata()
        self._render_report()
        self.data_view.model().replace()
        self._reset_search()
        for combo in (self.periods, self.verify_period):
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        self.offset = 0

    def _select_database(self, *, table=None, preferred=None):
        self._retry_target = (preferred, table) if preferred is not None else None
        self._clear_data()
        self.tabs.setCurrentIndex(0)
        if self.databases.currentData() is None:
            self._set_status('missing_database' if preferred is not None else 'empty')
        else:
            self._run(lambda view: view.overview(), lambda overview: self._set_overview(overview, table))

    def _set_overview(self, overview, table):
        self._retry_target = None
        self.overview = overview
        self.tables.blockSignals(True)
        tables = overview['tables']
        for name in tables:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.tables.addItem(item)
        row = 0 if table is None else tables.index(table) if table in tables else -1
        self.tables.setCurrentRow(row)
        self.tables.blockSignals(False)
        period_col = overview['model'].period_column
        periods = sorted({item['scope'][period_col] for item in overview['scopes']}, reverse=True)
        for combo in (self.periods, self.verify_period):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(self.t('all_periods'), None)
            for value in periods:
                combo.addItem(value, value)
            combo.blockSignals(False)
        if periods:
            self.verify_period.blockSignals(True)
            self.verify_period.setCurrentIndex(1)
            self.verify_period.blockSignals(False)
        self._render_metadata()
        self._first_page_pending = row >= 0
        if row < 0:
            self._set_status('missing_table')

    def _table(self):
        item = self.tables.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _open_mapping(self):
        table = self._table()
        if table and table.startswith('dim_') and self.mapping_button.isEnabled():
            self.mapping_requested.emit(self.databases.currentData(), table[4:])

    def _table_label(self, table):
        fact = table.startswith('fact_')
        return self.t('fact' if fact else 'dimension') + ' · ' + table.split('_', 1)[1]

    def _render_metadata(self):
        if self.overview is None:
            self.summary.clear()
            self.key_help.clear()
            self.columns_view.model().replace()
            self.relations_view.model().replace()
            self.history_view.model().replace()
            return
        data = self.overview
        model = data['model']
        self.summary.setText(self.t('summary').format(actual=data['fact_count'],
            recorded=sum(item['rows'] for item in data['scopes']), measures=len(model.measures)))
        for index, name in enumerate(data['tables']):
            self.tables.item(index).setText(self._table_label(name))
            self.tables.item(index).setToolTip(name)
        table = self._table()
        dimension = next((d for d in model.dimensions if 'dim_' + d.name == table), None)
        role = {column: kind for name, kind, cols, _, _ in data['keys'] if name == table for column in cols}
        details = {}
        if dimension is not None:
            self.key_help.setText(self.t('natural_key') + ' · ' + ' × '.join(dimension.key_columns))
            role.update((column, self.t('natural_key')) for column in dimension.key_columns)
            role.update((column, self.t('source_attr')) for column in dimension.attributes)
        else:
            keys = dict.fromkeys((model.period_column, *model.partition_columns, *model.row_key_columns))
            self.key_help.setText(self.t('grain').format(keys=' × '.join(keys)))
            role.update((m.name, self.t('measure')) for m in model.measures)
            details = {m.name: ' · '.join(v for v in (m.column, m.unit) if v) for m in model.measures}
        columns = [(column, dtype, role.get(column, ''), details.get(column, ''))
                   for name, column, dtype in data['columns'] if name == table]
        if dimension is not None:
            columns.extend((managed_label(dimension, name), 'VARCHAR', self.t('managed_attr'), '')
                           for name in data['user_fields'][dimension.name])
        self.columns_view.model().replace(self.t('column_head').split('|'), columns)
        links = [(table, cols, target, refs) for table, kind, cols, target, refs in data['keys'] if kind == 'FOREIGN KEY']
        self.relation_targets = [target for _, _, target, _ in links]
        self.relations_view.model().replace(self.t('relation_head').split('|'), [
            (self._table_label(source), ', '.join(cols), '→',
             self._table_label(target) if target in data['tables'] else target, ', '.join(refs))
            for source, cols, target, refs in links
        ])
        self.relations_view.setColumnWidth(2, 35)
        self.history_view.model().replace(self.t('history_head').split('|'), [
            (revision, self._scope_label(scope), count) for revision, scope, count in data['history']
        ])

    @staticmethod
    def _scope_label(scope):
        return ' / '.join(f'{name} = {value}' for name, value in scope.items())

    def _reset_search(self):
        self.row_search.clear()
        self.field_search.clear()
        self.all_measures.blockSignals(True)
        self.all_measures.setChecked(False)
        self.all_measures.blockSignals(False)

    def _select_table(self):
        if not self.overview:
            return
        self._reset_search()
        self._render_metadata()
        self._search()

    def _open_relation(self, index):
        if self.overview is None or self.busy or self._status in ('changed', 'locked') or not index.isValid():
            return
        target = self.relation_targets[index.row()]
        if target in self.overview['tables']:
            self.tables.setCurrentRow(self.overview['tables'].index(target))
            self.tabs.setCurrentIndex(0)

    def _search(self):
        if self.busy or self._status in ('changed', 'locked'):
            return
        self.offset = 0
        fact = (self._table() or '').startswith('fact_')
        self.filters = dict(period=self.periods.currentData() if fact else None, search=self.row_search.text().strip(),
                            field_search=self.field_search.text().strip(), show_all=self.all_measures.isChecked())
        self._load_page()

    def _turn_page(self, direction):
        if self.result:
            self.offset = self.result['offset'] + direction * PAGE_SIZE
            self._load_page()

    def _load_page(self):
        table = self._table()
        if not table or self.busy:
            return
        options = dict(self.filters, offset=self.offset)
        self.result = None
        self.data_view.model().replace()
        self._run(lambda view: view.page(table, **options), self._show_page)

    def _check_stamp(self, stamp):
        if stamp != self.overview['stamp']:
            self._clear_data()
            self._set_status('changed')
            return False
        self._set_status('')
        return True

    def _resume_view(self, stamp):
        if self._check_stamp(stamp) and self.result is None:
            self._first_page_pending = True

    def _show_page(self, result):
        if not self._check_stamp(result['stamp']):
            return
        self.result = result
        self.data_view.model().replace(result['columns'], result['rows'])
        self._set_status('')

    def _clear_report(self):
        self.report = None
        self._render_report()

    def _verify(self):
        period = self.verify_period.currentData()
        self._run(lambda view: view.verify(period), self._show_report)

    def _show_report(self, report):
        if not self._check_stamp(report['stamp']):
            return
        self.report = report
        self._render_report()
        self._set_status('')

    def _render_report(self):
        rows = []
        help_text = self.t('verify_help')
        if self.report is not None:
            matched = 0
            for scope, names in self.report['files']:
                before, after = scope['expected'], scope['actual']
                scope_label = self._scope_label(scope['scope'])
                values = [(self.t('row_count'), before['rows'], after['rows'])]
                values.extend((name, total, after['sums'].get(name)) for name, total in before['sums'].items())
                for name, old, new in values:
                    equal = old == new
                    matched += equal
                    rows.append((scope_label, ', '.join(names), name, old, new, self.t('match' if equal else 'different')))
            if rows or self.report['untracked_rows']:
                help_text = self.t('verify_summary').format(period=self.report['period'] or self.t('all_periods'),
                    matched=matched, checks=len(rows), untracked=self.report['untracked_rows'])
            else:
                help_text = self.t('verify_empty')
        self.verify_help.setText(help_text)
        self.verify_view.model().replace(self.t('verify_head').split('|'), rows)

    def _run(self, task, success):
        path = self.databases.currentData()
        if path is None or self.busy:
            return
        self.busy = True
        self._set_status('reading')
        started = self.runner.start('mart-database-view', lambda _report: task(DatabaseView(path)), JobCallbacks(
            on_progress=lambda _pct, _detail: None, on_success=success,
            on_error=self._job_error, on_finished=self._finished,
        ))
        if not started:
            self._finished()

    def _finished(self):
        self.busy = False
        self._render_status()
        if self._resume_request is not None:
            refresh, preferred, table = self._resume_request
            self._resume_request = None
            self._first_page_pending = False
            self.open_existing(refresh=refresh, preferred=preferred, table=table)
        elif self._first_page_pending:
            self._first_page_pending = False
            self._load_page()

    def _job_error(self, error):
        if isinstance(error, WorkspaceBusyError):
            self._set_status('locked', str(error))
            return
        self._clear_data()
        self._set_status('error', str(error))

    def _set_status(self, key, details=''):
        self._status, self._details = key, details
        self._render_status()

    def _render_status(self):
        self.status.setText(self.t(self._status) if self._status else '')
        self.status.setToolTip(self._details)
        self.status.setVisible(bool(self._status))
        self.refresh_button.setEnabled(not self.busy)
        self.databases.setEnabled(not self.busy)
        ready = bool(self.overview) and not self.busy and self._status not in ('changed', 'locked')
        fact = (self._table() or '').startswith('fact_')
        for widget in (self.tables, self.row_search, self.search_button, self.verify_period, self.verify_button):
            widget.setEnabled(ready)
        for widget in (self.periods, self.field_search, self.all_measures):
            widget.setEnabled(ready and fact)
            widget.setVisible(fact)
        self.previous.setEnabled(ready and bool(self.result and self.result['offset']))
        self.next.setEnabled(ready and bool(self.result and self.result['offset'] + PAGE_SIZE < self.result['total']))
        unmapped = self.result.get('unmapped', 0) if self.result else 0
        self.mapping_hint.setText(self.t('unmapped_hint').format(count=unmapped) if unmapped else '')
        self.mapping_hint.setVisible(bool(unmapped))
        self.mapping_button.setVisible(bool(unmapped))
        self.mapping_button.setEnabled(ready and bool(unmapped))
        if self.result and self.result['total']:
            start = self.result['offset']
            text = self.t('page').format(start=start + 1, end=start + len(self.result['rows']), total=self.result['total'])
            if self.result['no_measures']:
                text += ' · ' + self.t('no_measures')
            self.page_label.setText(text)
        else:
            self.page_label.setText(self.t('no_rows') if self.result is not None else '')
