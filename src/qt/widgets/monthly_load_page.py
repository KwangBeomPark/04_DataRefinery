"""Focused monthly append screen for an existing database."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QPushButton, QStackedLayout, QTableView, QVBoxLayout, QWidget

from src.background_jobs import JobCallbacks
from src.mart import MartEngine, WorkspaceStore
from src.mart.capacity import ResourcePreflight
from src.mart.database_view import saved_workspaces
from src.mart.monthly_load import append_month, preview_month, retry_month_log
from src.qt.dialogs import confirm_dialog
from .database_view_page import _GridModel
from .empty_state import EmptyState, next_step_text
from .sql_view import SqlView


_TEXT = {
    'db': ('DB 선택', 'Database', 'Baza'),
    'structure': ('DB 구조 보기', 'View database structure', 'Pokaż strukturę bazy'),
    'pick': ('월 자료 CSV 선택', 'Select monthly CSV', 'Wybierz miesięczny CSV'),
    'help': ('DB와 한 달치 CSV를 선택하세요. 저장된 열·키 설정으로 검사합니다.',
             'Select a database and a CSV for one month. The saved columns and keys are reused.',
             'Wybierz bazę i CSV za jeden miesiąc. Użyjemy zapisanych kolumn i kluczy.'),
    'empty': ('저장된 DB가 없습니다. CSV로 첫 DB를 만들면 여기서 다음 달 자료를 추가할 수 있습니다.',
              'There is no saved database yet. Create one from a CSV, then add later months here.',
              'Nie ma jeszcze zapisanej bazy. Utwórz ją z pliku CSV, a kolejne miesiące dodasz tutaj.'),
    'missing_database': ('이 DB를 저장 목록에서 찾을 수 없습니다. 위에서 다른 DB를 고르세요.',
                         'This database is no longer in the saved list. Choose another one above.',
                         'Tej bazy nie ma już na liście. Wybierz inną powyżej.'),
    'reading': ('CSV를 검사하고 있습니다…', 'Checking CSV…', 'Sprawdzanie CSV…'),
    'writing': ('기존 DB를 백업하고 새 월을 적재하고 있습니다…', 'Backing up the database and loading the new month…', 'Tworzenie kopii i import nowego miesiąca…'),
    'wait': ('작업이 끝나면 창을 닫을 수 있습니다.', 'You can close the window when the operation finishes.', 'Zamknij okno po zakończeniu zadania.'),
    'new': ('{month} · CSV {rows:,}행 · 신규 적재 가능', '{month} · {rows:,} CSV rows · Ready to append', '{month} · {rows:,} wierszy CSV · Gotowe do importu'),
    'duplicate': ('{month} · 같은 내용이 이미 적재되어 있습니다.', '{month} · The same content is already loaded.', '{month} · Te same dane są już w bazie.'),
    'existing': ('{month} · 이미 다른 자료가 있는 월입니다. 기존 월 정정은 후속 기능입니다.',
                 '{month} · Different data is already loaded. Correction is planned separately.',
                 '{month} · Baza zawiera inne dane. Korekta będzie dostępna osobno.'),
    'columns': ('차원|새 키|관리 분류가 빈 키', 'Dimension|New keys|Keys with missing mappings', 'Wymiar|Nowe klucze|Klucze bez pełnego mapowania'),
    'totals': ('대사 항목|적재 결과', 'Reconciled item|Loaded result', 'Pozycja uzgodnienia|Wynik importu'),
    'rows': ('팩트 행 수', 'Fact rows', 'Wiersze faktów'),
    'unmapped_hint': ('관리 분류가 빈 항목이 있습니다 · {items}',
                      'Some items have missing mappings · {items}', 'Niektóre elementy nie mają pełnego mapowania · {items}'),
    'unmapped_item': ('{name} {count:,}개', '{name} {count:,}', '{name} {count:,}'),
    'unmapped_confirm': ('{notice}\n이 상태로 적재하고 나중에 차원 매핑에서 분류를 정할까요?',
                         '{notice}\nLoad now and fill in the missing mappings later?',
                         '{notice}\nZaładować teraz i uzupełnić mapowania później?'),
    'map_missing': ('미분류 매핑하기', 'Map missing items', 'Uzupełnij mapowanie'),
    'mappings_changed': ('차원 매핑이 바뀌었습니다. CSV를 다시 선택해 확인하세요.',
                         'Mappings changed. Select the CSV again to check it.',
                         'Mapowania się zmieniły. Wybierz CSV ponownie.'),
    'dimension': ('차원 선택', 'Select a dimension', 'Wybierz wymiar'),
    'no_fields': ('관리 열 없음', 'No managed fields', 'Brak pól zarządzanych'),
    'apply': ('백업 후 적재', 'Back up and load', 'Utwórz kopię i załaduj'),
    'done': ('{month} 적재 완료 · 팩트 {rows:,}행 · 원본 행 수·지표 합계 대사 완료',
             '{month} loaded · {rows:,} fact rows · Source counts and totals checked',
             'Zaimportowano {month} · {rows:,} wierszy · Uzgodniono liczby i sumy'),
    'backup': ('백업 폴더 {path}', 'Backup folder {path}', 'Kopia zapasowa {path}'),
    'close_warning': ('적재를 완료했습니다. 연결 종료 메시지 · {detail} 백업 {path}',
                      'Data was loaded. Connection close message · {detail} Backup {path}',
                      'Dane załadowano. Komunikat zamknięcia · {detail} Kopia {path}'),
    'retry': ('로그 다시 저장', 'Retry saving log', 'Ponów zapis dziennika'),
    'pending': ('적재를 완료했습니다. 최종 로그 저장을 다시 시도하세요.', 'Data was loaded. Retry saving the final log.', 'Dane załadowano. Ponów zapis dziennika.'),
    'error': ('오류 · {detail}', 'Error · {detail}', 'Błąd · {detail}'),
}


class MonthlyLoadPage(QWidget):
    structure_requested = Signal(object)
    mapping_requested = Signal(object, str)
    start_requested = Signal()
    report_requested = Signal(object)

    def __init__(self, language, runner, registry):
        super().__init__()
        self.language, self.runner, self.registry = language, runner, registry
        self.busy = False
        self.preview = self.result = None
        self.pending_logs = {}
        self._list_error = None
        self._status = ('', {})
        content = QWidget()
        self.empty_state = EmptyState()
        self.empty_state.action.connect(self.start_requested)
        self.stack = QStackedLayout(self)
        self.stack.addWidget(content)
        self.stack.addWidget(self.empty_state)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.db_label, self.databases = QLabel(), QComboBox()
        self.structure = QPushButton()
        top.addWidget(self.db_label)
        top.addWidget(self.databases)
        top.addStretch(1)
        top.addWidget(self.structure)
        self.sql_view = SqlView(self)
        top.addWidget(self.sql_view)
        layout.addLayout(top)
        self.help = QLabel()
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        row = QHBoxLayout()
        self.file_button, self.file_label = QPushButton(), QLabel()
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.file_button)
        row.addWidget(self.file_label, 1)
        layout.addLayout(row)
        self.summary, self.status = QLabel(), QLabel()
        for label in (self.summary, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.summary)
        mapping_actions = QHBoxLayout()
        self.mapping_hint, self.mapping_button = QLabel(), QPushButton()
        self.mapping_hint.setWordWrap(True)
        self.mapping_hint.setTextFormat(Qt.TextFormat.PlainText)
        self.mapping_hint.setStyleSheet('background: #FFF2DB; color: #713C0D; border-radius: 4px; padding: 5px 8px;')
        mapping_actions.addWidget(self.mapping_hint, 1)
        mapping_actions.addWidget(self.mapping_button)
        layout.addLayout(mapping_actions)
        self.table = QTableView()
        self.table.setModel(_GridModel(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setDefaultSectionSize(180)
        layout.addWidget(self.table, 1)
        footer = QHBoxLayout()
        self.apply, self.retry, self.report = QPushButton(), QPushButton(), QPushButton()
        self.report.setProperty('primary', 'true')
        footer.addWidget(self.status, 1)
        footer.addWidget(self.retry)
        footer.addWidget(self.apply)
        footer.addWidget(self.report)
        layout.addLayout(footer)
        self.databases.currentIndexChanged.connect(self._select_database)
        self.structure.clicked.connect(lambda: self.structure_requested.emit(self.databases.currentData()))
        self.file_button.clicked.connect(self._choose_file)
        self.apply.clicked.connect(self._apply)
        self.retry.clicked.connect(self._retry_log)
        self.mapping_button.clicked.connect(self._open_mapping)
        self.report.clicked.connect(lambda: self.report_requested.emit(self.databases.currentData()))
        self.apply_language(language)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def apply_language(self, language):
        self.language = language
        self.sql_view.apply_language(language)
        for widget, key in ((self.db_label, 'db'), (self.structure, 'structure'), (self.help, 'help'),
                            (self.file_button, 'pick'), (self.apply, 'apply'), (self.retry, 'retry'),
                            (self.mapping_button, 'map_missing')):
            widget.setText(self.t(key))
        self.report.setText(next_step_text(language, 'report'))
        self.empty_state.set_content(self.t('empty'), next_step_text(language, 'start'))
        self._render()

    def open_existing(self, preferred=None):
        if self.busy:
            return
        previous = self.databases.currentData()
        selected = preferred or previous
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            if preferred is not None:
                self.databases.blockSignals(True)
                self.databases.setCurrentIndex(-1)
                self.databases.blockSignals(False)
                self._select_database()
            self._set_status('error', detail=str(error))
            self._list_error = self._status
            return
        self.databases.blockSignals(True)
        self.databases.clear()
        for path in workspaces:
            self.databases.addItem(path.name, path)
        self.databases.setCurrentIndex(workspaces.index(selected) if selected in workspaces else (0 if workspaces and preferred is None else -1))
        self.databases.blockSignals(False)
        # Only the message about the list itself is out of date once the list can be read.
        recovered, self._list_error = self._status is self._list_error, None
        if previous != self.databases.currentData() or previous is None:
            self._select_database()
        elif recovered:
            self._set_status('')

    def _select_database(self):
        self.sql_view.clear()
        self.preview = self.result = None
        self.file_label.clear()
        self.file_label.setToolTip('')
        if self.databases.currentData() is not None:
            self._set_status('')
        else:
            self._set_status('missing_database' if self.databases.count() else 'empty')

    def invalidate_mapping_preview(self, path):
        if self.databases.currentData() != path or self.preview is None:
            return
        self.preview = None
        if self.result is None:
            self._set_status('mappings_changed')
        else:
            self._render()

    def _choose_file(self):
        name, _ = QFileDialog.getOpenFileName(self, self.t('pick'), '', 'CSV (*.csv *.tsv)')
        if not name:
            return
        self.sql_view.clear()
        self.preview = self.result = None
        self.file_label.setText(Path(name).name)
        self.file_label.setToolTip(name)

        def loaded(preview):
            self.preview = preview
            self._set_status('')

        self._run(lambda engine: preview_month(engine, name), loaded, 'reading')

    def _apply(self):
        if self.busy or not self.preview or self.preview['state'] != 'new' or self.result is not None:
            return
        approved = self.preview
        missing = self._unmapped_dimensions()
        if missing and not confirm_dialog(self, self.t('apply'), self.t('unmapped_confirm').format(notice=self._mapping_notice(missing))):
            return

        def complete(result):
            self.result = result
            if result.get('log_pending'):
                self.pending_logs[result['backup']] = result
                self._set_status('pending')
            elif result.get('close_warning'):
                self._set_status('close_warning', path=result['backup'], detail=result['close_warning'])
            else:
                self._set_status('backup', path=result['backup'])

        self._run(lambda engine: append_month(engine, approved), complete, 'writing', preflight=True)

    def _unmapped_dimensions(self):
        return [row for row in self.preview['dimensions'] if row['unmapped']] if self.preview else []

    def _mapping_notice(self, missing):
        items = ', '.join(self.t('unmapped_item').format(name=row['name'], count=row['unmapped']) for row in missing)
        return self.t('unmapped_hint').format(items=items)

    def _open_mapping(self):
        dimensions = [row['name'] for row in self._unmapped_dimensions()]
        if self.busy or not dimensions or not self.mapping_button.isEnabled():
            return
        name = dimensions[0]
        if len(dimensions) > 1:
            name, accepted = QInputDialog.getItem(self, self.t('map_missing'), self.t('dimension'), dimensions, 0, False)
            if not accepted:
                return
        self.mapping_requested.emit(self.databases.currentData(), name)

    def _pending_log(self):
        return next((result for result in self.pending_logs.values()
                     if result['workspace_path'] == str(self.databases.currentData())), None)

    def _retry_log(self):
        pending = self._pending_log()
        if pending is None:
            return

        def complete(result):
            self.pending_logs.pop(result['backup'], None)
            if self.result is pending:
                self.result = result
            self._set_status('backup', path=result['backup'])

        self._run(lambda engine: retry_month_log(engine, pending), complete, 'writing')

    def _run(self, task, success, state, *, preflight=False):
        path = self.databases.currentData()
        if path is None or self.busy:
            return
        self.busy = True
        self._set_status(state)

        def work(_):
            return task(MartEngine(WorkspaceStore(path), preflight=ResourcePreflight() if preflight else None))

        sql_stage = 'inspection' if state == 'reading' else 'application'
        if not self.runner.start('mart-monthly-load', self.sql_view.job(work, stage=sql_stage), JobCallbacks(
            on_progress=lambda _p, _s: None, on_success=success,
            on_error=lambda error: self._set_status('error', detail=str(error)), on_finished=self._finished,
        )):
            self._finished()

    def _finished(self):
        self.sql_view.finish()
        self.busy = False
        self._render()

    def _set_status(self, key, **values):
        self._status = key, values
        self._render()

    def _render(self):
        preview, result = self.preview, self.result
        if result is not None:
            self.summary.setText(self.t('done').format(month=result['period'], rows=result['rows']))
        elif preview is not None:
            self.summary.setText(self.t(preview['state']).format(month=preview['period'], rows=preview['rows']))
        else:
            self.summary.clear()
        if result is not None:
            self.table.model().replace(self.t('totals').split('|'), [(self.t('rows'), result['rows']), *result['controls']['sums'].items()])
        else:
            self.table.model().replace(self.t('columns').split('|'), [
                (row['name'], row['new'], self.t('no_fields') if row['unmapped'] is None else row['unmapped'])
                for row in preview['dimensions']
            ] if preview else [])
        key, values = self._status
        self.status.setText(self.t(key).format(**values) if key else '')
        # A failed folder read is not an empty list, so its message stays visible.
        self.stack.setCurrentIndex(1 if self.databases.count() == 0 and key != 'error' else 0)
        self.report.setVisible(result is not None)
        self.report.setEnabled(not self.busy)
        ready = not self.busy and self.databases.currentData() is not None
        missing = self._unmapped_dimensions()
        show_hint = bool(missing and (result is not None or preview['state'] in ('new', 'duplicate')))
        self.mapping_hint.setText(self._mapping_notice(missing) if show_hint else '')
        self.mapping_hint.setVisible(show_hint)
        show_mapping = bool(show_hint and (result is not None or preview['state'] == 'duplicate'))
        self.mapping_button.setVisible(show_mapping)
        self.mapping_button.setEnabled(ready and show_mapping)
        self.databases.setEnabled(not self.busy)
        self.file_button.setEnabled(ready)
        self.structure.setEnabled(ready)
        self.sql_view.setEnabled(not self.busy)
        retry = self._pending_log() is not None
        apply = bool(preview and preview['state'] == 'new' and result is None)
        self.apply.setVisible(apply)
        self.apply.setEnabled(ready and apply)
        self.retry.setVisible(retry)
        self.retry.setEnabled(ready and retry)
