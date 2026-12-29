"""Example window: a synthetic CSV beside the report the app makes from it."""

from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QLabel, QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.background_jobs import JobCallbacks
from src.mart.practice import COLUMNS, create_practice, example_rows, first_total
from src.qt.jobs import create_qt_job_runner

from .customer_report_page import CustomerReportPage


_TEXT = {
    'title': ('예제로 보고서 보기', 'Example report', 'Przykładowy raport'),
    'banner': ('연습용 예제입니다. 지어낸 숫자이며, 실제 DB와 섞이지 않고 창을 닫으면 지워집니다.',
               'This is a practice example with invented numbers. It stays separate from your databases and is deleted when you close it.',
               'To przykład do ćwiczeń z wymyślonymi liczbami. Jest oddzielony od Twoich baz i zostanie usunięty po zamknięciu.'),
    'source': ('① 이런 CSV를 넣으면', '1. A CSV like this', '1. Taki plik CSV'),
    'result': ('② 이런 보고서가 됩니다', '2. Becomes a report like this', '2. Zamienia się w taki raport'),
    'explain': ('색칠한 {count}줄은 {month} {customer}의 매출입니다. {values} = {total}. 아래에 처음 나오는 보고서 첫 줄의 Net Sales와 같은 값입니다.',
                'The {count} shaded rows are {month} sales for {customer}. {values} = {total}, the same Net Sales as the first line of the report that opens below.',
                'Zaznaczone wiersze ({count}) to sprzedaż {customer} za {month}. {values} = {total}, tyle samo co Net Sales w pierwszym wierszu raportu otwartego poniżej.'),
    'included': ('{row} · 첫 합계에 포함', '{row} · in the first total', '{row} · w pierwszej sumie'),
    'building': ('예제 보고서를 만들고 있습니다…', 'Building the example report…', 'Tworzenie przykładowego raportu…'),
    'failed': ('예제를 만들지 못했습니다. {detail}', 'Could not build the example. {detail}', 'Nie udało się utworzyć przykładu. {detail}'),
    'report_name': ('거래처별 월 매출', 'Monthly sales by customer', 'Miesięczna sprzedaż według klienta'),
    'own': ('내 CSV로 시작', 'Start with my CSV', 'Zacznij od mojego CSV'),
    'end': ('예제 끝내기', 'Close example', 'Zamknij przykład'),
}


class PracticeDialog(QDialog):
    """Accepted means the user wants to continue with their own CSV."""

    def __init__(self, language, parent=None):
        super().__init__(parent)
        self.language = language
        self.runner = create_qt_job_runner()
        self.practice = None
        self._building = self._closing = False
        self._folder = TemporaryDirectory(prefix='DataRefinery-example-', ignore_cleanup_errors=True)
        self.setWindowTitle(self.t('title'))
        self.resize(1080, 680)

        layout = QVBoxLayout(self)
        banner = QLabel(self.t('banner'))
        banner.setWordWrap(True)
        banner.setStyleSheet('background: #FFF2DB; color: #713C0D; border-radius: 4px; padding: 6px 10px;')
        layout.addWidget(banner)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.setChildrenCollapsible(False)
        layout.addWidget(splitter, 1)

        rows = example_rows()
        month, customer, matching, values, total = first_total(rows)
        source_pane, source_layout = self._pane('source')
        explain = QLabel(self.t('explain').format(
            count=len(matching), month=month, customer=customer, total=f'{total:,}',
            values=' + '.join(f'{value:,}' for value in values),
        ))
        explain.setTextFormat(Qt.TextFormat.PlainText)
        explain.setWordWrap(True)
        source_layout.addWidget(explain)
        self.source = QTableWidget(len(rows), len(COLUMNS))
        self.source.setHorizontalHeaderLabels(COLUMNS)
        self.source.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.source.verticalHeader().setDefaultSectionSize(24)
        for row_index, row in enumerate(rows):
            for column, value in enumerate(row):
                item = QTableWidgetItem(value)
                if row_index in matching:
                    item.setBackground(QColor('#FFEBC2'))
                self.source.setItem(row_index, column, item)
        # Marked in words as well, because shading alone is easy to miss.
        self.source.setVerticalHeaderLabels([
            self.t('included').format(row=index + 1) if index in matching else str(index + 1) for index in range(len(rows))
        ])
        self.source.resizeColumnsToContents()
        source_layout.addWidget(self.source, 1)
        splitter.addWidget(source_pane)

        self.result_pane, self.result_layout = self._pane('result')
        self.status = QLabel(self.t('building'))
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.result_layout.addWidget(self.status, 1)
        splitter.addWidget(self.result_pane)
        splitter.setSizes([260, 340])
        self.report = None

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.end, self.own = QPushButton(self.t('end')), QPushButton(self.t('own'))
        self.own.setProperty('primary', 'true')
        self.end.clicked.connect(self.reject)
        self.own.clicked.connect(self.accept)
        footer.addWidget(self.end)
        footer.addWidget(self.own)
        layout.addLayout(footer)
        self._build()

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def _pane(self, title):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 4, 0, 0)
        heading = QLabel(self.t(title))
        heading.setProperty('heading', 'true')
        layout.addWidget(heading)
        return pane, layout

    @property
    def busy(self):
        return self._building or bool(self.report and self.report.busy)

    def _build(self):
        folder, name = self._folder.name, self.t('report_name')
        self._building = True

        def finished():
            self._building = False

        self.runner.start('mart-example', lambda _report: create_practice(folder, name), JobCallbacks(
            on_progress=lambda *_: None, on_success=self._show_report,
            on_error=lambda error: self.status.setText(self.t('failed').format(detail=error)), on_finished=finished,
        ))

    def _show_report(self, practice):
        self.practice = practice
        if self._closing:
            return
        self.status.hide()
        report = self.report = CustomerReportPage(self.language, self.runner, practice.registry)
        # Only what is needed to read and save this one report; sharing stays out of practice.
        for widget in (report.db_label, report.databases, report.refresh, report.edit, report.copy, report.excel_button,
                       report.sql_view, report.batch_button, report.prepare_button):
            widget.hide()
        self.result_layout.addWidget(report, 1)
        report.open_existing(practice.workspace, dataset=practice.dataset.id, preview=True)

    def done(self, result):
        if not self._closing:
            self._closing = True
            self.setEnabled(False)
            self._finish(result)

    def _finish(self, result):
        # The report reads files in this folder on another thread, so let it end before deleting them.
        if self.busy:
            QTimer.singleShot(60, lambda: self._finish(result))
            return
        self._folder.cleanup()
        super().done(result)
