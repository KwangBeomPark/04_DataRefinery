"""Choose, edit, preview and run saved report datasets."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QPushButton, QStackedLayout, QTableView, QVBoxLayout, QWidget,
)

from src.background_jobs import JobCallbacks
from src.mart import MartEngine, WorkspaceStore
from src.mart.capacity import ResourcePreflight
from src.mart.customer_report import (
    ReportChangedError, preview_report, report_options, save_dataset, save_report_batch, save_report_csv,
)
from src.mart.database_view import saved_workspaces
from src.mart.recipes import MartRecipe
from src.mart.report_excel import apply_settings, export_settings, preview_settings
from src.mart.team_share import prepare_share_batch

from ..dialogs import info_dialog
from ..error_text import error_text, known_error
from .database_view_page import _GridModel
from .empty_state import EmptyState, next_step_text
from .page_helpers import BusyBar, fit_contents, set_primary
from .report_excel_dialog import excel_text, review_excel_settings, workbook_error_text
from .sql_view import SqlView


_TEXT = {
    'report': ('거래선 월간 수익성', 'Monthly customer profitability', 'Miesięczna rentowność klientów'),
    'monthly': ('기본 월별 집계', 'Monthly summary', 'Podsumowanie miesięczne'),
    'dataset': ('보고서', 'Report', 'Raport'),
    'edit': ('설정 편집', 'Edit settings', 'Edytuj ustawienia'),
    'copy': ('복제해 편집', 'Duplicate and edit', 'Powiel i edytuj'),
    'copy_preset': ('기본 템플릿은 복제해서 설정을 바꿀 수 있습니다.',
                    'Duplicate a preset to change its settings.', 'Powiel szablon, aby zmienić jego ustawienia.'),
    'copy_name': ('{name} 사본', '{name} copy', '{name} — kopia'),
    'dataset_name': ('이름', 'Name', 'Nazwa'),
    'dataset_saved': ('보고서 설정 저장 완료', 'Report settings saved', 'Zapisano ustawienia raportu'),
    'groups': ('대상별 묶음과 기간 열 · 결과를 나누는 기준', 'Group and period columns · one row per combination', 'Kolumny grup i okresu · podział wierszy'),
    'measures': ('숫자 열 · 합계', 'Number columns · sum', 'Kolumny liczbowe · suma'),
    'search': ('열 이름 검색', 'Find a column', 'Znajdź kolumnę'),
    'editor_help': ('CSV에 넣을 열을 체크하세요. 왼쪽에서 고른 열의 값 조합마다 결과 한 행이 만들어집니다.',
                    'Check the CSV columns. Each combination of values in the columns on the left produces one row.',
                    'Zaznacz kolumny CSV. Każda kombinacja wartości w kolumnach po lewej tworzy jeden wiersz.'),
    'editor_missing': ('이름을 입력하고 결과를 나누는 열 1~16개, 숫자 열 1개 이상과 필터 조건을 확인하세요.',
                       'Enter a name, choose 1–16 group or period columns and at least one number column, and check the filter.',
                       'Wpisz nazwę, wybierz od 1 do 16 kolumn grup lub okresu i co najmniej jedną kolumnę liczbową oraz sprawdź filtr.'),
    'missing_fields': ('현재 DB에 없는 열 · {fields}', 'Columns no longer in this database · {fields}',
                       'Kolumny niedostępne w tej bazie · {fields}'),
    'edit_copy': ('필터나 열이 빠진 채 기존 파일명이 재사용되지 않도록 복제해 새 설정을 저장하세요.',
                  'Duplicate and save a new definition to keep the existing file linked to its original settings.',
                  'Powiel i zapisz nową definicję, aby dotychczasowy plik zachował swoje ustawienia.'),
    'batch': ('여러 개 실행', 'Run multiple', 'Uruchom kilka'),
    'prepare': ('배포용 CSV 준비', 'Prepare CSVs for sharing', 'Przygotuj CSV do udostępnienia'),
    'prepared': ('이 PC에 배포용 CSV {saved}개 준비 · 실패 {failed}개. ‘팀에 공유’에서 이어서 배포하세요.',
                 'Prepared {saved} CSVs locally · Failed {failed}. Continue in Share with team to publish.',
                 'Przygotowano lokalnie: {saved} · Błędy: {failed}. Opublikuj w „Udostępnij zespołowi”.'),
    'prepared_none': ('준비된 파일이 없습니다. 실패 이유를 확인한 뒤 다시 준비하세요.',
                      'No files were prepared. Check why they failed, then prepare them again.',
                      'Nie przygotowano żadnych plików. Sprawdź przyczyny błędów i przygotuj je ponownie.'),
    'batch_help': ('체크한 보고서를 위에서부터 같은 기간으로 하나씩 저장합니다.',
                   'Save checked reports from top to bottom for the same period.',
                   'Zapisz zaznaczone raporty od góry do dołu dla tego samego okresu.'),
    'batch_results': ('순차 실행 결과', 'Batch results', 'Wyniki wykonania'),
    'batch_done': ('CSV 저장 {saved}개 · 실패 {failed}개', 'Saved {saved} CSVs · Failed {failed}',
                   'Zapisano pliki CSV: {saved} · Błędy: {failed}'),
    'batch_headers': ('보고서|상태|파일 또는 상세', 'Report|Status|File or details', 'Raport|Stan|Plik lub szczegóły'),
    'batch_saved': ('저장 완료', 'Saved', 'Zapisano'),
    'batch_failed': ('실패', 'Failed', 'Błąd'),
    'db': ('DB 선택', 'Database', 'Baza danych'),
    'refresh': ('새로고침', 'Refresh', 'Odśwież'),
    'no_database': ('저장된 DB가 없습니다. CSV로 첫 DB를 만들면 여기서 보고서를 볼 수 있습니다.',
                    'There is no saved database yet. Create one from a CSV to view reports here.',
                    'Nie ma jeszcze zapisanej bazy. Utwórz ją z pliku CSV, aby zobaczyć tu raporty.'),
    'missing_database': ('이 DB를 저장 목록에서 찾을 수 없습니다. 위에서 다른 DB를 고르세요.',
                         'This database is no longer in the saved list. Choose another one above.',
                         'Tej bazy nie ma już na liście. Wybierz inną powyżej.'),
    'share': ('팀에 공유', 'Share with team', 'Udostępnij zespołowi'),
    'empty': ('보고서를 만들려면 자료가 든 DB와 합산할 숫자 열이 필요합니다.',
              'Reports need a database with data and a number column that can be summed.',
              'Raporty wymagają bazy z danymi i kolumny liczbowej do sumowania.'),
    'grain': ('한 행 · {group} | 필터 · {filter}', 'One row per {group} | Filter · {filter}',
              'Jeden wiersz na {group} | Filtr · {filter}'),
    'start': ('시작', 'From', 'Od'),
    'end': ('종료', 'To', 'Do'),
    'filter': ('필터 열', 'Filter column', 'Kolumna filtra'),
    'filter_value': ('일치하는 값', 'Matching value', 'Pasująca wartość'),
    'all': ('전체', 'All rows', 'Wszystkie wiersze'),
    'unmapped': ('(빈 값)', '(Blank value)', '(Pusta wartość)'),
    'preview': ('미리보기', 'Preview', 'Podgląd'),
    'checks': ('합계 비교 보기', 'Compare totals', 'Porównaj sumy'),
    'save': ('CSV 저장', 'Save CSV', 'Zapisz CSV'),
    'ready': ('보고서와 기간을 확인하고 미리보기를 누르세요.', 'Check the report and period, then select Preview.',
              'Sprawdź raport i okres, a następnie wybierz Podgląd.'),
    'invalid_period': ('종료 기간은 시작 기간과 같거나 그 뒤로 고르세요.', 'The end period must be the same as or after the start period.',
                       'Okres końcowy nie może być wcześniejszy niż początkowy.'),
    'working': ('보고서를 처리하고 있습니다…', 'Processing the report…', 'Przetwarzanie raportu…'),
    'wait': ('보고서 작업이 끝나면 창을 닫을 수 있습니다.', 'You can close the window when the report finishes.',
             'Okno można zamknąć po zakończeniu raportu.'),
    'error': ('보고서 작업을 완료하지 못했습니다. 다시 시도하거나 상세 내용을 확인하세요.',
              'The report could not be completed. Retry or check the details.',
              'Nie udało się przygotować raportu. Ponów próbę lub sprawdź szczegóły.'),
    'rows': ('결과 {count:,}행 · 처음 {sample:,}행 표시 · {columns}열',
             '{count:,} rows · first {sample:,} shown · {columns} columns',
             'Wiersze: {count:,} · pokazano: {sample:,} · kolumny: {columns}'),
    'verified': ('숫자 열 {count}개 합계 일치', 'Totals match for {count} number columns', 'Zgodne sumy kolumn liczbowych: {count}'),
    'mismatch': ('합계가 다르거나 숫자 열에 빈칸이 있어 저장할 수 없습니다. ‘합계 비교 보기’를 확인하세요.',
                 'The report cannot be saved because totals differ or a number column has blanks. Select Compare totals to see which.',
                 'Nie można zapisać raportu: sumy się różnią lub kolumna liczbowa ma puste wartości. Wybierz Porównaj sumy.'),
    'blank_measures': ('빈칸이 있는 열 · {columns}. 저장하려면 ‘복제해 편집’에서 이 열을 뺀 보고서를 만드세요.',
                       'Columns with blank values · {columns}. To save, use “Duplicate and edit” and leave them out.',
                       'Kolumny z pustymi wartościami · {columns}. Aby zapisać, użyj „Powiel i edytuj” i pomiń te kolumny.'),
    'blank_period': ('빈칸이 있는 열 · {columns}. 빈칸이 없는 기간을 고르면 저장할 수 있습니다.',
                     'Columns with blank values · {columns}. Choose a period without blanks to save.',
                     'Kolumny z pustymi wartościami · {columns}. Aby zapisać, wybierz okres bez pustych wartości.'),
    'blank_key': ('결과 {count:,}행에서 결과를 나누는 열에 빈칸이 있습니다.', '{count:,} result rows have a blank value in a column used to group the report.',
                  'Wiersze z pustą wartością w kolumnie grupującej wyniki: {count:,}.'),
    'changed': ('DB가 바뀌었습니다. 미리보기를 다시 실행한 뒤 저장하세요.',
                'The database changed. Preview the report again before saving.',
                'Baza uległa zmianie. Odśwież podgląd raportu przed zapisaniem.'),
    'no_rows': ('선택한 기간과 분류에 데이터가 없습니다.', 'No data for this period and category.',
                'Brak danych dla tego okresu i kategorii.'),
    'saved': ('CSV 저장 완료 · {path}', 'CSV saved · {path}', 'Zapisano CSV · {path}'),
    'exists': ('같은 이름의 파일이 있습니다. 다른 이름으로 저장하세요.',
               'A file already has that name. Save under a different name.',
               'Plik o tej nazwie już istnieje. Zapisz pod inną nazwą.'),
    'check_headers': ('숫자 열|DB 합계|CSV 합계|빈 값 행', 'Number column|Database total|CSV total|Rows with blank values',
                      'Kolumna liczbowa|Suma w bazie|Suma CSV|Wiersze z brakami'),
}


class CustomerReportPage(QWidget):
    start_requested = Signal()
    share_requested = Signal(object, str)

    def __init__(self, language, runner, registry):
        super().__init__()
        self.language, self.runner, self.registry = language, runner, registry
        self.busy = self._work_running = False
        self.options = None
        self.result = None
        self._excel_review = None
        self._status = 'empty', {}
        self._preview_next = False
        self._prepared_batch = ''
        self._loaded_files = None

        content = QWidget()
        self.empty_state = EmptyState()
        self.empty_state.action.connect(self.start_requested)
        self.stack = QStackedLayout(self)
        self.stack.addWidget(content)
        self.stack.addWidget(self.empty_state)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.db_label, self.dataset_label = QLabel(), QLabel()
        self.databases = QComboBox()
        fit_contents(self.databases, 300)
        self.datasets = QComboBox()
        self.datasets.setMinimumContentsLength(18)
        self.datasets.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.refresh, self.edit, self.copy = QPushButton(), QPushButton(), QPushButton()
        top.addWidget(self.db_label)
        top.addWidget(self.databases)
        top.addWidget(self.refresh)
        top.addWidget(self.dataset_label)
        top.addWidget(self.datasets, 1)
        top.addWidget(self.edit)
        top.addWidget(self.copy)
        self.excel_button = QPushButton()
        excel_menu = QMenu(self.excel_button)
        self.excel_export = excel_menu.addAction('', self._export_settings)
        self.excel_import = excel_menu.addAction('', self._import_settings)
        self.excel_button.setMenu(excel_menu)
        top.addWidget(self.excel_button)
        self.sql_view = SqlView(self)
        top.addWidget(self.sql_view)
        layout.addLayout(top)

        controls = QHBoxLayout()
        self.start_label, self.end_label = QLabel(), QLabel()
        self.start, self.end = QComboBox(), QComboBox()
        fit_contents(self.start)
        fit_contents(self.end)
        for widget in (self.start_label, self.start, self.end_label, self.end):
            controls.addWidget(widget)
        controls.addStretch(1)
        self.preview_button, self.batch_button = QPushButton(), QPushButton()
        self.prepare_button = QPushButton()
        controls.addWidget(self.preview_button)
        controls.addWidget(self.batch_button)
        controls.addWidget(self.prepare_button)
        layout.addLayout(controls)
        self.grain, self.result_label, self.status = QLabel(), QLabel(), QLabel()
        for label in (self.grain, self.result_label, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.grain)
        layout.addWidget(self.result_label)
        self.table = QTableView()
        self.table.setModel(_GridModel(self.table))
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setDefaultSectionSize(145)
        layout.addWidget(self.table, 1)
        self.busy_bar = BusyBar()
        layout.addWidget(self.busy_bar)

        footer = QHBoxLayout()
        self.check_button, self.save_button, self.share_button = QPushButton(), QPushButton(), QPushButton()
        footer.addWidget(self.status, 1)
        footer.addWidget(self.check_button)
        footer.addWidget(self.save_button)
        footer.addWidget(self.share_button)
        layout.addLayout(footer)

        self.databases.currentIndexChanged.connect(self._select_database)
        self.refresh.clicked.connect(lambda: self.open_existing(refresh=True))
        self.edit.clicked.connect(lambda: self._edit_dataset(duplicate=False))
        self.copy.clicked.connect(lambda: self._edit_dataset(duplicate=True))
        self.batch_button.clicked.connect(lambda: self._batch())
        self.prepare_button.clicked.connect(lambda: self._batch(for_share=True))
        for combo in (self.start, self.end, self.datasets):
            combo.currentIndexChanged.connect(self._reset_preview)
        self.preview_button.clicked.connect(self._preview)
        self.check_button.clicked.connect(self._show_checks)
        self.save_button.clicked.connect(self._save)
        self.share_button.clicked.connect(lambda: self.share_requested.emit(self.databases.currentData(), self._prepared_batch))
        self.apply_language(language)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def apply_language(self, language):
        self.language = language
        self.sql_view.apply_language(language)
        self.excel_button.setText(excel_text(language, 'menu'))
        self.excel_export.setText(excel_text(language, 'export'))
        self.excel_import.setText(excel_text(language, 'import'))
        for widget, key in ((self.dataset_label, 'dataset'), (self.db_label, 'db'), (self.refresh, 'refresh'),
                            (self.start_label, 'start'), (self.end_label, 'end'), (self.edit, 'edit'), (self.copy, 'copy'),
                            (self.preview_button, 'preview'), (self.batch_button, 'batch'),
                            (self.prepare_button, 'prepare'),
                            (self.check_button, 'checks'), (self.save_button, 'save'),
                            (self.share_button, 'share')):
            widget.setText(self.t(key))
        self.empty_state.set_content(self.t('no_database'), next_step_text(language, 'start'))
        for index in range(self.datasets.count()):
            self.datasets.setItemText(index, self._dataset_name(self.datasets.itemData(index)))
        self._render()

    @staticmethod
    def _file_state(path):
        """Cheap change check: any load, mapping or settings change rewrites one of these files."""
        store = WorkspaceStore(path)
        state = []
        for file in (store.database, store.database.with_name(store.database.name + '.wal'), store.root / store.REPORT_CATALOG):
            try:
                details = file.stat()
                state.append((details.st_mtime_ns, details.st_size))
            except OSError:
                state.append(None)
        return state

    def _own_settings_saved(self, up_to_date):
        """Settings saved on this screen are already shown; any other change still reloads."""
        if up_to_date:
            self._loaded_files = [*self._loaded_files[:2], self._file_state(self.databases.currentData())[2]]

    def open_existing(self, preferred=None, *, dataset=None, preview=False, refresh=False):
        if self.busy:
            return
        self._preview_next = False
        current = self.databases.currentData()
        selected = preferred or current
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            if preferred is not None:
                self.databases.blockSignals(True)
                self.databases.setCurrentIndex(-1)
                self.databases.blockSignals(False)
                self._select_database()
            self._set_status('error')
            self.status.setToolTip(str(error))
            return
        # Coming back from another screen keeps the finished work unless the database changed.
        keep = (preferred is None and not refresh and current in workspaces and self.options is not None
                and self._status[0] not in ('error', 'known_error', 'changed') and self._loaded_files == self._file_state(current))
        self.databases.blockSignals(True)
        self.databases.clear()
        for path in workspaces:
            self.databases.addItem(path.name, path)
        if selected in workspaces:
            self.databases.setCurrentIndex(workspaces.index(selected))
        elif preferred is not None:
            self.databases.setCurrentIndex(-1)
        self.databases.blockSignals(False)
        if keep:
            self._render()
            return
        self._select_database(dataset=dataset, preview=preview)

    def _select_database(self, *, dataset=None, preview=False):
        self.sql_view.clear()
        previous = self.datasets.currentData()
        self.options = None
        self.result = None
        for combo in (self.start, self.end, self.datasets):
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        if self.databases.currentData() is None:
            self._set_status('missing_database' if self.databases.count() else 'empty')
            return
        # Taken before reading, so a change during the read causes a reload next time.
        self._loaded_files = self._file_state(self.databases.currentData())

        def loaded(options):
            self.options = options
            self._preview_next = preview
            for combo in (self.start, self.end):
                combo.blockSignals(True)
            for month in options.periods:
                self.start.addItem(month, month)
                self.end.addItem(month, month)
            self.end.setCurrentIndex(len(options.periods) - 1)
            for combo in (self.start, self.end):
                combo.blockSignals(False)
            self._populate_datasets(dataset or (previous.id if previous else None))
            self._reset_preview()

        self._run(report_options, loaded, preflight=False)

    def _reset_preview(self):
        self.sql_view.clear()
        self.result = None
        first, last = self.start.currentData(), self.end.currentData()
        if first is None or last is None or self.datasets.currentData() is None:
            self._set_status('empty')
        else:
            self._set_status('invalid_period' if first > last else 'ready')

    def _dataset_name(self, dataset):
        if dataset.id == 'profit':
            return self.t('report')
        if dataset.id == 'monthly':
            return self.t('monthly')
        return dataset.recipe.name

    def _populate_datasets(self, preferred):
        self.datasets.blockSignals(True)
        self.datasets.clear()
        for index, dataset in enumerate(self.options.datasets):
            self.datasets.addItem(self._dataset_name(dataset), dataset)
            if dataset.id == preferred:
                self.datasets.setCurrentIndex(index)
        self.datasets.blockSignals(False)

    @staticmethod
    def _checked(items):
        return tuple(items.item(index).data(Qt.ItemDataRole.UserRole) for index in range(items.count())
                     if items.item(index).checkState() == Qt.CheckState.Checked)

    @staticmethod
    def _check_item(items, label, value, selected):
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, value)
        item.setToolTip(label)
        item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)
        items.addItem(item)

    def _column_picker(self, layout, title, source, selected):
        side = QVBoxLayout()
        layout.addLayout(side, 1)
        side.addWidget(QLabel(self.t(title)))
        search, items = QLineEdit(), QListWidget()
        search.setPlaceholderText(self.t('search'))
        search.setClearButtonEnabled(True)
        side.addWidget(search)
        side.addWidget(items, 1)
        for field in source:
            self._check_item(items, field, field, field in selected)

        def find(text):
            for index in range(items.count()):
                item = items.item(index)
                item.setHidden(text.casefold() not in item.text().casefold())

        search.textChanged.connect(find)
        return items

    def _edit_dataset(self, *, duplicate):
        selected = self.datasets.currentData()
        if self.busy or selected is None or self.options is None:
            return
        recipe = selected.recipe
        group_fields = set(recipe.group_by)
        missing_dimensions = (group_fields | {field for field, _ in recipe.filters}) - set(self.options.dimensions)
        missing_measures = set(recipe.columns) - group_fields - set(self.options.measures)
        missing = sorted(missing_dimensions | missing_measures)
        if missing and not duplicate:
            info_dialog(self, self.t('edit'), self.t('missing_fields').format(fields=', '.join(missing)) + '\n' + self.t('edit_copy'))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t('copy' if duplicate else 'edit'))
        dialog.resize(780, 600)
        layout = QVBoxLayout(dialog)
        if missing:
            warning = QLabel(self.t('missing_fields').format(fields=', '.join(missing)))
            warning.setTextFormat(Qt.TextFormat.PlainText)
            warning.setWordWrap(True)
            layout.addWidget(warning)
        form = QFormLayout()
        layout.addLayout(form)
        title = self._dataset_name(selected)
        name = QLineEdit(self.t('copy_name').format(name=title) if duplicate else title)
        name.setMaxLength(100)
        form.addRow(self.t('dataset_name'), name)
        filter_column, filter_value = QComboBox(), QLineEdit()
        filter_value.setPlaceholderText(self.t('unmapped'))
        filter_column.addItem(self.t('all'), None)
        for field in self.options.dimensions:
            filter_column.addItem(field, field)
        if recipe.filters:
            field, value = recipe.filters[0]
            index = filter_column.findData(field)
            filter_column.setCurrentIndex(index)
            if index >= 0:
                filter_value.setText(value)
        filter_value.setEnabled(filter_column.currentData() is not None)
        filter_column.currentIndexChanged.connect(lambda: filter_value.setEnabled(filter_column.currentData() is not None))
        form.addRow(self.t('filter'), filter_column)
        form.addRow(self.t('filter_value'), filter_value)
        help_text = QLabel(self.t('editor_help'))
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        columns = QHBoxLayout()
        layout.addLayout(columns, 1)
        groups = self._column_picker(columns, 'groups', self.options.dimensions, recipe.group_by)
        measures = self._column_picker(columns, 'measures', self.options.measures, recipe.columns)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        def accept():
            if (name.text().strip() and 1 <= len(self._checked(groups)) <= 16 and self._checked(measures)
                    and filter_column.currentIndex() >= 0):
                dialog.accept()
            else:
                info_dialog(dialog, dialog.windowTitle(), self.t('editor_missing'))

        buttons.accepted.connect(accept)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        group_by, metric_fields = self._checked(groups), self._checked(measures)
        field = filter_column.currentData()
        draft = MartRecipe(name.text().strip(), group_by=group_by, columns=group_by + metric_fields,
                           filters=((field, filter_value.text()),) if field is not None else ())
        previous = None if duplicate else selected
        up_to_date = self._loaded_files == self._file_state(self.databases.currentData())

        def saved(dataset):
            items = self.options.datasets
            items = (*items, dataset) if previous is None else tuple(dataset if item == previous else item for item in items)
            self.options = replace(self.options, datasets=items)
            self._populate_datasets(dataset.id)
            self.result = None
            self._own_settings_saved(up_to_date)
            self._set_status('dataset_saved')

        self._run(lambda engine: save_dataset(engine, draft, previous), saved, preflight=False)

    def _batch(self, *, for_share=False):
        first, last = self.start.currentData(), self.end.currentData()
        if self.busy or self.options is None or first is None or last is None or first > last:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t('prepare' if for_share else 'batch'))
        dialog.resize(610, 375)
        layout = QVBoxLayout(dialog)
        help_text = QLabel(self.t('batch_help'))
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        items = QListWidget()
        selected = self.datasets.currentData()
        for dataset in self.options.datasets:
            self._check_item(items, self._dataset_name(dataset) + ' · ' + dataset.filename, dataset, dataset == selected)
        layout.addWidget(items, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        items.itemChanged.connect(lambda: buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(self._checked(items))))
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        datasets = self._checked(items)
        if not datasets:
            return
        if for_share:
            self.sql_view.clear()

            def prepared(result):
                self._prepared_batch, entries = result
                count = sum(bool(item['sha256']) for item in entries)
                self._set_status('prepared' if count else 'prepared_none', saved=count, failed=len(entries) - count)
                if count != len(entries):
                    self._show_table('batch_results', 'batch_headers', [
                        (item['file'], self.t('batch_saved' if item['sha256'] else 'batch_failed'),
                         error_text(self.language, item['error']) if item['error'] else '') for item in entries
                    ])

            self._run(lambda engine: prepare_share_batch(engine, datasets, first, last), prepared)
            return
        folder = QFileDialog.getExistingDirectory(self, self.t('save'))
        if not folder:
            return
        self.sql_view.clear()

        def done(outcomes):
            names = {dataset.id: self._dataset_name(dataset) for dataset in datasets}
            rows = [(names[token], self.t('batch_saved' if path else 'batch_failed'), str(path) if path else error_text(self.language, detail))
                    for token, path, detail in outcomes]
            saved_count = sum(path is not None for _, path, _ in outcomes)
            self._set_status('batch_done', saved=saved_count, failed=len(rows) - saved_count)
            self._show_table('batch_results', 'batch_headers', rows)

        self._run(lambda engine: save_report_batch(engine, datasets, first, last, folder), done)

    def _excel_error(self, error):
        self._set_status('exists' if isinstance(error, FileExistsError) else 'error')
        detail = workbook_error_text(self.language, error)
        self.status.setToolTip(detail)
        info_dialog(self, excel_text(self.language, 'menu'), detail)

    def _export_settings(self):
        if self.busy or not self.options or not self.options.datasets:
            return
        language = self.language
        path, _ = QFileDialog.getSaveFileName(self, excel_text(language, 'export'), excel_text(language, 'file'), 'Excel (*.xlsx)')
        if not path:
            return
        target = Path(path) if Path(path).suffix else Path(path).with_suffix('.xlsx')

        def exported(saved):
            self._set_status('excel_exported')
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(saved))):
                info_dialog(self, excel_text(language, 'export'), str(saved))

        self._run(lambda engine: export_settings(engine, target, language), exported, preflight=False, failure=self._excel_error)

    def _import_settings(self):
        if self.busy or not self.options or not self.options.datasets:
            return
        path, _ = QFileDialog.getOpenFileName(self, excel_text(self.language, 'import'), '', 'Excel (*.xlsx)')
        if not path:
            return

        def inspected(review):
            self._excel_review = Path(path), review

        self._run(lambda engine: preview_settings(engine, path), inspected, preflight=False, failure=self._excel_error)

    def _review_settings(self, path, review):
        self._set_status('ready' if self.preview_button.isEnabled() else 'empty')
        if not review_excel_settings(self, self.language, review, self._dataset_name):
            return
        selected = self.datasets.currentData()
        up_to_date = self._loaded_files == self._file_state(self.databases.currentData())

        def applied(options):
            self.options = options
            self._populate_datasets(selected.id if selected else None)
            self._reset_preview()
            self._own_settings_saved(up_to_date)
            self._set_status('excel_applied')

        self._run(lambda engine: apply_settings(engine, path, review), applied, preflight=False, failure=self._excel_error)

    def _preview(self):
        first, last, dataset = self.start.currentData(), self.end.currentData(), self.datasets.currentData()
        if self.busy or first is None or last is None or first > last or dataset is None:
            return
        self.sql_view.clear()
        self.result = None

        def done(result):
            self.result = result
            if not result.total_rows:
                self._set_status('no_rows')
            elif result.blank_key_rows:
                self._set_status('blank_key', count=result.blank_key_rows)
            elif result.matches:
                self._set_status('verified', count=len(result.checks))
            else:
                blank = [name for name, *_, missing in result.checks if missing]
                # A real difference in another column must not be hidden behind the blanks.
                if blank and all(source == output for _, source, output, missing in result.checks if not missing):
                    more = ' …' if len(blank) > 5 else ''
                    self._set_status('blank_measures' if len(blank) < len(result.checks) else 'blank_period',
                                     columns=', '.join(blank[:5]) + more)
                else:
                    self._set_status('mismatch')

        self._run(lambda engine: preview_report(engine, first, last, dataset), done)

    def _show_checks(self):
        if self.result is None:
            return
        self._show_table('checks', 'check_headers', self.result.checks)

    def _show_table(self, title, headers, rows):
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t(title))
        dialog.resize(780, 530)
        layout = QVBoxLayout(dialog)
        table = QTableView()
        model = _GridModel(table)
        model.replace(self.t(headers).split('|'), rows)
        table.setModel(model)
        table.horizontalHeader().setDefaultSectionSize(180)
        table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def _save(self):
        result = self.result
        if self.busy or result is None or not result.total_rows or not result.matches:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, self.t('save'), result.dataset.filename, 'CSV (*.csv)', options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not filename:
            return
        target = Path(filename)
        if not target.suffix:
            target = target.with_suffix('.csv')
        if target.exists():
            self._set_status('exists')
            return
        self._run(lambda engine: save_report_csv(engine, result, target),
                  lambda saved: self._set_status('saved', path=str(saved)))

    def _run(self, task, success, *, preflight=True, failure=None):
        path = self.databases.currentData()
        if path is None or self.busy:
            return
        self.busy = self._work_running = True
        self._set_status('working')

        def ended(show):
            # Some results open a window before the job is closed; the bar must not keep moving behind it.
            def shown(outcome):
                self._work_running = False
                self.busy_bar.hide()
                show(outcome)
            return shown

        def failed(error):
            if isinstance(error, ReportChangedError):
                self.result = None
                self._set_status('changed')
            elif known_error(self.language, error):
                self._set_status('known_error', error=error)
            else:
                self._set_status('exists' if isinstance(error, FileExistsError) else 'error')
            self.status.setToolTip(str(error))

        work = self.sql_view.job(lambda _: task(
            MartEngine(WorkspaceStore(path), preflight=ResourcePreflight() if preflight else None),
        ))
        if not self.runner.start('mart-customer-report', work, JobCallbacks(
            on_progress=lambda *_: None, on_success=ended(success), on_error=ended(failure or failed), on_finished=self._finished,
        )):
            self._set_status('error')
            self._finished()

    def _finished(self):
        self.sql_view.finish()
        self.busy = self._work_running = False
        self._render()
        if self._excel_review is not None:
            pending, self._excel_review = self._excel_review, None
            self._review_settings(*pending)
        preview, self._preview_next = self._preview_next, False
        if preview:
            self._preview()

    def _set_status(self, key, **values):
        self._status = key, values
        self.status.setToolTip('')
        self._render()

    def _render(self):
        key, values = self._status
        if key in ('excel_exported', 'excel_applied'):
            self.status.setText(excel_text(self.language, 'exported' if key == 'excel_exported' else 'saved'))
        elif key == 'known_error':
            self.status.setText(error_text(self.language, values['error']))
        else:
            self.status.setText(self.t(key).format(**values))
        # A failed folder read is not an empty list, so its message stays visible.
        self.stack.setCurrentIndex(1 if self.databases.count() == 0 and key != 'error' else 0)
        self.share_button.setVisible(key == 'prepared' and values['saved'] > 0)
        self.share_button.setEnabled(not self.busy)
        self.busy_bar.setVisible(self._work_running)
        # With a result on screen, saving and sharing are equal choices, so neither is filled.
        shared = key == 'prepared' and values['saved'] > 0
        set_primary(self.share_button, shared)
        set_primary(self.preview_button, self.result is None and not shared)
        first, last = self.start.currentData(), self.end.currentData()
        ready = not self.busy and first is not None and last is not None
        self.databases.setEnabled(not self.busy)
        self.refresh.setEnabled(not self.busy)
        self.excel_button.setEnabled(not self.busy and bool(self.options and self.options.datasets))
        self.sql_view.setEnabled(not self.busy)
        for combo in (self.start, self.end, self.datasets):
            combo.setEnabled(ready)
        dataset = self.datasets.currentData()
        self.datasets.setToolTip(self.datasets.currentText())
        self.copy.setEnabled(ready and dataset is not None)
        self.edit.setEnabled(ready and dataset is not None and dataset.id not in ('profit', 'monthly'))
        self.edit.setToolTip(self.t('copy_preset') if dataset is not None and dataset.id in ('profit', 'monthly') else '')
        self.batch_button.setEnabled(ready and first <= last and self.datasets.count() > 0)
        self.prepare_button.setEnabled(self.batch_button.isEnabled())
        self.preview_button.setEnabled(ready and first <= last and dataset is not None)
        grain = ''
        if dataset:
            filters = ', '.join(f'{key} = {value or self.t("unmapped")}' for key, value in dataset.recipe.filters)
            grain = self.t('grain').format(group=' × '.join(dataset.recipe.group_by), filter=filters or self.t('all'))
        self.grain.setText(grain)
        result = self.result
        self.check_button.setEnabled(not self.busy and bool(result and result.total_rows))
        self.save_button.setEnabled(not self.busy and bool(result and result.total_rows and result.matches))
        columns = result.dataset.recipe.columns if result else ()
        self.table.model().replace(columns, result.rows if result else ())
        self.result_label.setText(self.t('rows').format(count=result.total_rows, sample=len(result.rows),
                                                        columns=len(columns)) if result else '')
