"""Focused workflow for editing the selected dimension in Excel."""

import re
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton, QStackedLayout, QTableView, QVBoxLayout, QWidget,
)

from src.background_jobs import JobCallbacks
from src.mart import MartEngine, WorkspaceStore
from src.mart.capacity import ResourcePreflight
from src.mart.database_view import saved_workspaces
from src.mart.dimension_excel import (
    apply_dimensions, describe_dimensions, export_dimensions, mapping_sql, preview_dimensions, retry_import_log,
)
from ..dialogs import confirm_dialog, info_dialog
from .database_view_page import _GridModel
from .empty_state import EmptyState, next_step_text
from .page_helpers import BusyBar, fit_contents
from .sql_view import SqlView


_TEXT = {
    'db': ('DB 선택', 'Database', 'Baza'),
    'dimension': ('묶음 선택', 'Group', 'Grupa'),
    'structure': ('묶음 전체 자료 보기', 'View all rows in the group', 'Pokaż wszystkie wiersze grupy'),
    'export': ('Excel로 편집', 'Edit in Excel', 'Edytuj w Excelu'),
    'import': ('수정본 가져오기', 'Import edited workbook', 'Wczytaj poprawiony arkusz'),
    'unmapped': ('분류가 빈 항목만 내보내기', 'Export only items without a classification', 'Eksportuj tylko elementy bez klasyfikacji'),
    'apply': ('백업 후 적용', 'Back up and apply', 'Utwórz kopię i zastosuj'),
    'retry_log': ('로그 다시 저장', 'Retry saving log', 'Ponów zapis dziennika'),
    'cancel': ('미리보기 닫기', 'Close preview', 'Zamknij podgląd'),
    'initial': ('새 DB를 만든 뒤 여기서 대상별 분류를 관리할 수 있습니다.', 'Create a database to manage its classifications here.', 'Utwórz bazę, aby zarządzać klasyfikacją.'),
    'missing_database': ('이 DB를 저장 목록에서 찾을 수 없습니다. 위에서 다른 DB를 고르세요.',
                         'This database is no longer in the saved list. Choose another one above.',
                         'Tej bazy nie ma już na liście. Wybierz inną powyżej.'),
    'help': ('Excel 오른쪽에 제품 그룹이나 거래선 분류 같은 분류 열을 추가하세요. 원래 있던 열은 그대로 두고, 수정본을 저장해 불러오세요.',
             'Add classification columns such as Product group on the right in Excel. Keep the original columns, then save and import the workbook.',
             'Dodaj po prawej kolumny klasyfikacji, np. grupę produktów. Zachowaj kolumny źródłowe, zapisz i wczytaj arkusz.'),
    'summary': ('항목 {count:,}개 · 분류가 빈 항목 {unmapped:,}개 · 대상을 구분하는 열 {keys}',
                '{count:,} items · {unmapped:,} without a classification · Identified by {keys}',
                'Elementy: {count:,} · bez klasyfikacji: {unmapped:,} · identyfikacja: {keys}'),
    'field': ('분류 열', 'Classification column', 'Kolumna klasyfikacji'),
    'fields_empty': ('Excel에서 첫 분류 열을 추가할 수 있습니다.', 'Add the first classification column in Excel.', 'Dodaj pierwszą kolumnę klasyfikacji w Excelu.'),
    'headers': ('대상|분류 열|기존 값|새 값', 'Item|Classification column|Previous value|New value', 'Element|Kolumna klasyfikacji|Poprzednia wartość|Nowa wartość'),
    'preview': ('변경 값 {changed:,}개 · 새 분류 열 {added}개 · 영향 기간 {periods}개 · 자료 {rows:,}행',
                '{changed:,} value changes · {added} new classification columns · {periods} affected periods · {rows:,} rows',
                'Zmiany wartości: {changed:,} · nowe kolumny klasyfikacji: {added} · okresy: {periods} · wiersze: {rows:,}'),
    'limit': ('앞 500개 변경만 표시합니다.', 'Showing the first 500 value changes.', 'Pokazano pierwsze 500 zmian.'),
    'no_changes': ('적용할 변경이 없습니다. 빈칸은 기존 값을 유지합니다.',
                   'No changes to apply. Blank cells keep existing values.', 'Brak zmian do zastosowania. Puste komórki zachowują wartości.'),
    'working': ('처리 중…', 'Working…', 'Przetwarzanie…'),
    'wait': ('작업이 끝나면 창을 닫을 수 있습니다.', 'You can close the window when the operation finishes.', 'Okno można zamknąć po zakończeniu zadania.'),
    'backup_running': ('검증된 백업을 만들고 변경을 반영하는 중…', 'Creating a verified backup and applying changes…', 'Tworzenie sprawdzonej kopii i stosowanie zmian…'),
    'file_name': ('{db}_{dimension}_분류.xlsx', '{db}_{dimension}_classification.xlsx', '{db}_{dimension}_klasyfikacja.xlsx'),
    'exported': ('Excel 파일을 저장했습니다. {path}', 'Workbook saved. {path}', 'Zapisano arkusz. {path}'),
    'applied': ('분류를 반영했습니다. 백업 {path}', 'Classifications applied. Backup {path}', 'Zastosowano klasyfikację. Kopia {path}'),
    'already_applied': ('이 수정본은 이미 반영됐습니다. {path}', 'This workbook was already applied. {path}', 'Ten arkusz został już zastosowany. {path}'),
    'close_warning': ('분류는 반영됐습니다. 연결 종료 메시지 · {detail} 백업 {path}',
                      'Classifications applied. Connection close message · {detail} Backup {path}',
                      'Zastosowano klasyfikację. Komunikat zamknięcia · {detail} Kopia {path}'),
    'log_pending': ('변경은 반영됐습니다. 최종 로그 저장 실패 · {path}',
                    'Changes were applied. Final log could not be saved · {path}', 'Zastosowano zmiany. Nie zapisano końcowego dziennika · {path}'),
    'finish_preview': ('현재 수정본을 적용하거나 미리보기를 닫은 뒤 다른 항목을 여세요.',
                       'Apply the current workbook or close its preview before opening another item.',
                       'Zastosuj bieżący arkusz lub zamknij podgląd przed otwarciem innego elementu.'),
    'finish_log': ('현재 분류의 로그를 먼저 다시 저장하세요.', 'Retry saving the current classification log first.',
                   'Najpierw ponów zapis dziennika bieżącej klasyfikacji.'),
    'log_retry_failed': ('분류는 반영됐습니다. 로그 저장 실패 · {path}\n{detail}',
                         'Classifications were applied. Log save failed · {path}\n{detail}',
                         'Zastosowano klasyfikację. Błąd zapisu dziennika · {path}\n{detail}'),
    'close_pending': ('로그 미저장 상태 닫기', 'Close unsaved log notice', 'Zamknij komunikat o niezapisanym dzienniku'),
    'confirm_close_pending': ('분류는 반영됐습니다. 로그 미저장 상태를 닫을까요?\n백업 {path}',
                              'Classifications were applied. Close this unsaved log notice?\nBackup {path}',
                              'Zastosowano klasyfikację. Zamknąć komunikat o niezapisanym dzienniku?\nKopia: {path}'),
    'error': ('오류 · {detail}', 'Error · {detail}', 'Błąd · {detail}'),
    'reload_error': ('{outcome}\n목록을 다시 불러올 수 없습니다. {detail}',
                     '{outcome}\nCould not reload the list. {detail}',
                     '{outcome}\nNie można odświeżyć listy. {detail}'),
}


class DimensionMappingPage(QWidget):
    structure_requested = Signal(object, str)
    mappings_changed = Signal(object)
    start_requested = Signal()

    def __init__(self, language, runner, registry):
        super().__init__()
        self.language, self.runner, self.registry = language, runner, registry
        self.busy = False
        self.dimensions = []
        self.approval = self.import_path = None
        self._status = ('', {})
        self._reload = False
        self._pending_log = None

        content = QWidget()
        self.empty_state = EmptyState()
        self.empty_state.action.connect(self.start_requested)
        self.stack = QStackedLayout(self)
        self.stack.addWidget(content)
        self.stack.addWidget(self.empty_state)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(0, 0, 0, 0)
        selection = QHBoxLayout()
        outer.addLayout(selection)
        self.db_label, self.dim_label, self.summary, self.help, self.impact, self.status = [QLabel() for _ in range(6)]
        for label in (self.summary, self.help, self.impact, self.status):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        self.databases, self.dimension = QComboBox(), QComboBox()
        fit_contents(self.databases, 300)
        self.dimension.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.dimension.setMinimumContentsLength(20)
        self.structure = QPushButton()
        for widget in (self.db_label, self.databases, self.dim_label):
            selection.addWidget(widget)
        selection.addWidget(self.dimension, 1)
        selection.addWidget(self.structure)
        self.sql_view = SqlView(self, lambda: mapping_sql(None if self._pending_log else self.approval))
        selection.addWidget(self.sql_view)
        outer.addWidget(self.summary)
        outer.addWidget(self.help)

        actions = QHBoxLayout()
        outer.addLayout(actions)
        self.export, self.load, self.only_unmapped = QPushButton(), QPushButton(), QCheckBox()
        for widget in (self.export, self.only_unmapped, self.load):
            actions.addWidget(widget)
        actions.addStretch(1)
        outer.addWidget(self.impact)
        self.table = QTableView()
        self.table.setModel(_GridModel(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setDefaultSectionSize(180)
        outer.addWidget(self.table, 1)
        self.busy_bar = BusyBar()
        outer.addWidget(self.busy_bar)
        footer = QHBoxLayout()
        outer.addLayout(footer)
        self.cancel, self.apply = QPushButton(), QPushButton()
        footer.addWidget(self.status, 1)
        footer.addWidget(self.cancel)
        footer.addWidget(self.apply)

        self.databases.currentIndexChanged.connect(self._select_database)
        self.dimension.currentIndexChanged.connect(self._select_dimension)
        self.structure.clicked.connect(lambda: self.structure_requested.emit(self.databases.currentData(), self.dimension.currentData()))
        self.export.clicked.connect(self._export)
        self.load.clicked.connect(self._import)
        self.cancel.clicked.connect(self._close_preview)
        self.apply.clicked.connect(self._apply)
        self.apply_language(language)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def apply_language(self, language):
        self.language = language
        self.sql_view.apply_language(language)
        for widget, key in ((self.db_label, 'db'), (self.dim_label, 'dimension'), (self.structure, 'structure'),
                            (self.export, 'export'), (self.load, 'import'), (self.only_unmapped, 'unmapped'),
                            (self.apply, 'apply'), (self.cancel, 'cancel'), (self.help, 'help')):
            widget.setText(self.t(key))
        self.empty_state.set_content(self.t('initial'), next_step_text(language, 'start'))
        self._render()

    def open_existing(self, preferred=None, *, dimension=None):
        if self.busy:
            return
        if self._has_changes:
            if dimension is not None:
                info_dialog(self, self.t('dimension'), self.t('finish_log' if self._pending_log else 'finish_preview'))
            return
        selected = preferred or self.databases.currentData()
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            if preferred is not None:
                self.databases.blockSignals(True)
                self.databases.setCurrentIndex(-1)
                self.databases.blockSignals(False)
                self._select_database()
            self._set_status('error', detail=str(error))
            return
        self.databases.blockSignals(True)
        self.databases.clear()
        for path in workspaces:
            self.databases.addItem(path.name, path)
        self.databases.setCurrentIndex(workspaces.index(selected) if selected in workspaces else (0 if workspaces and preferred is None else -1))
        self.databases.blockSignals(False)
        self._select_database(dimension=dimension)

    def _select_database(self, *, dimension=None):
        self.sql_view.clear()
        self.approval = self.import_path = None
        self._load_dimensions(dimension=dimension)

    def _load_dimensions(self, *, preserve_status=False, dimension=None):
        selected = dimension or self.dimension.currentData()
        self.dimensions = []
        self.dimension.blockSignals(True)
        self.dimension.clear()
        self.dimension.blockSignals(False)
        if self.databases.currentData() is None:
            self._set_status('missing_database' if self.databases.count() else 'initial')
            return

        def loaded(items):
            self.dimensions = items
            names = [item['name'] for item in items]
            self.dimension.blockSignals(True)
            for index, name in enumerate(names):
                self.dimension.addItem(name, name)
                self.dimension.setItemData(index, name, Qt.ItemDataRole.ToolTipRole)
            if selected in names:
                self.dimension.setCurrentIndex(names.index(selected))
            elif dimension is not None:
                self.dimension.setCurrentIndex(-1)
            self.dimension.blockSignals(False)
            if dimension is not None:
                self.only_unmapped.setChecked(selected in names)
            self._set_status(*result_status)

        result_status = self._status if preserve_status else ('', {})

        def load_failed(error):
            key, values = result_status
            if key:
                self._set_status('reload_error', outcome=self.t(key).format(**values), detail=str(error))
            else:
                self._set_status('error', detail=str(error))

        self._run(describe_dimensions, loaded, failure=load_failed)

    def _select_dimension(self):
        self.only_unmapped.setChecked(False)
        self._close_preview()

    def _close_preview(self):
        if self._pending_log and not confirm_dialog(
            self, self.t('close_pending'), self.t('confirm_close_pending').format(path=self._pending_log['backup']),
        ):
            return
        self._pending_log = None
        self.approval = self.import_path = None
        self.sql_view.clear()
        self._set_status('')

    def _export(self):
        name = self.dimension.currentData()
        # Dimension names may hold characters that Windows does not allow in file names.
        suggested = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', self.t('file_name').format(
            db=self.databases.currentText(), dimension=name or ''))
        path, _ = QFileDialog.getSaveFileName(self, self.t('export'), suggested, 'Excel (*.xlsx)')
        if not path or not name:
            return
        target = Path(path) if Path(path).suffix.casefold() == '.xlsx' else Path(path + '.xlsx')
        only = self.only_unmapped.isChecked()

        def done(result):
            self._set_status('exported', path=result['path'])
            QDesktopServices.openUrl(QUrl.fromLocalFile(result['path']))

        self._run(lambda engine: export_dimensions(engine, name, target, only), done)

    def _import(self):
        if self.busy or self._pending_log:
            return
        path, _ = QFileDialog.getOpenFileName(self, self.t('import'), '', 'Excel (*.xlsx)')
        if not path:
            return
        name = self.dimension.currentData()
        self._close_preview()

        def show(approval):
            self.import_path, self.approval = Path(path), approval
            self._set_status('' if approval['changes'] or approval['added_fields'] else 'no_changes')

        self._run(lambda engine: preview_dimensions(engine, path, dimension=name), show, sql_stage='inspection')

    @property
    def _has_changes(self):
        return bool(self.approval and (self.approval['changes'] or self.approval['added_fields']))

    def _apply(self):
        path, approval = self.import_path, self.approval
        if self.busy or not self._has_changes:
            return

        def done(result):
            if not result.get('retried'):
                self.mappings_changed.emit(self.databases.currentData())
            self._pending_log = result if result.get('log_pending') else None
            self._reload = True
            if self._pending_log:
                self._set_status('log_pending', path=result['backup'])
                return
            self.approval = self.import_path = None
            if result.get('close_warning') and 'backup' in result:
                self._set_status('close_warning', detail=result['close_warning'], path=result['backup'])
            elif result.get('retried'):
                self._set_status('already_applied', path=result.get('backup', ''))
            elif 'backup' in result:
                self._set_status('applied', path=result['backup'])
            else:
                self._set_status('no_changes')

        if pending := self._pending_log:
            def failed(error):
                self._set_status('log_retry_failed', path=pending['backup'], detail=str(error))

            self._run(lambda engine: retry_import_log(engine, approval, pending), done, failure=failed)
        else:
            self._run(lambda engine: apply_dimensions(engine, path, approval, backup=True), done, 'backup_running',
                      preflight=True, sql_stage='application')

    def _run(self, task, success, state='working', *, preflight=False, failure=None, sql_stage='executed'):
        path = self.databases.currentData()
        if path is None or self.busy:
            return
        self.busy = True
        self._set_status(state)

        def work(_):
            return task(MartEngine(WorkspaceStore(path), preflight=ResourcePreflight() if preflight else None))

        if not self.runner.start('mart-dimension-mapping', self.sql_view.job(work, stage=sql_stage), JobCallbacks(
            on_progress=lambda _p, _s: None, on_success=success,
            on_error=failure or (lambda error: self._set_status('error', detail=str(error))), on_finished=self._finished,
        )):
            self._finished()

    def _finished(self):
        self.sql_view.finish()
        self.busy = False
        if self._reload:
            self._reload = False
            self._load_dimensions(preserve_status=True)
        else:
            self._render()

    def _set_status(self, key, values=None, **details):
        self._status = key, values if values is not None else details
        self._render()

    def _render(self):
        name = self.dimension.currentData()
        self.dimension.setToolTip(name or '')
        item = next((d for d in self.dimensions if d['name'] == name), None)
        approval = self.approval
        self.summary.setText(self.t('summary').format(count=item['members'], unmapped=item['unmapped'], keys=' × '.join(item['keys'])) if item else '')
        if approval is not None:
            changes, added, affected = approval['changes'], approval['added_fields'], approval['impact']
            scopes = [' / '.join(str(v) for v in x['scope'].values()) for x in affected]
            periods = {x['period'] for x in affected}
            heading = self.t('preview').format(changed=len(changes), added=len(added), periods=len(periods),
                                              rows=sum(x['rows'] for x in affected))
            details = [heading, ', '.join(added), ', '.join(scopes[:8])]
            if len(changes) > 500:
                details.append(self.t('limit'))
            self.impact.setText('\n'.join(x for x in details if x))
            self.table.model().replace(self.t('headers').split('|'), [
                (' × '.join(change['key']), change['field'], change['before'], change['after']) for change in changes[:500]
            ])
        else:
            self.impact.setText(self.t('fields_empty') if item and not item['fields'] else '')
            self.table.model().replace([self.t('field')], [(field,) for field in item['fields']] if item else [])
        key, values = self._status
        self.status.setText(self.t(key).format(**values) if key else '')
        self.apply.setText(self.t('retry_log' if self._pending_log else 'apply'))
        self.cancel.setText(self.t('close_pending' if self._pending_log else 'cancel'))
        # A failed folder read is not an empty list, so its message stays visible.
        self.stack.setCurrentIndex(1 if self.databases.count() == 0 and key != 'error' else 0)
        can_switch = not self.busy and not self._pending_log
        self.databases.setEnabled(can_switch)
        self.dimension.setEnabled(can_switch and bool(self.dimensions))
        self.structure.setEnabled(not self.busy and item is not None)
        self.sql_view.setEnabled(not self.busy)
        self.export.setEnabled(can_switch and item is not None)
        self.load.setEnabled(can_switch and item is not None)
        self.only_unmapped.setEnabled(can_switch and bool(item and item['fields']))
        self.cancel.setVisible(approval is not None)
        self.apply.setVisible(approval is not None)
        self.cancel.setEnabled(not self.busy)
        self.apply.setEnabled(not self.busy and self._has_changes)
        self.busy_bar.setVisible(self.busy)
