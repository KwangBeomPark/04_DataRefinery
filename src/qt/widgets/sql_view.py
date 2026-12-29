"""Read and copy the SQL associated with a Data Refinery operation."""

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QLabel, QMenu, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from src.mart.sql_activity import capture_sql


_TEXT = {
    'more': ('더보기', 'More', 'Więcej'),
    'title': ('SQL 보기', 'View SQL', 'Pokaż SQL'),
    'copy': ('SQL 복사', 'Copy SQL', 'Kopiuj SQL'),
    'help': (
        '작업에 쓰이는 주요 SQL입니다. ?는 앱이 전달하는 값의 자리이며 실제 값은 표시하지 않습니다. 완료 여부는 작업 화면에서 확인하세요.',
        'Key SQL for this operation. ? marks a value supplied by the app. Check the operation screen for the outcome.',
        'Główne polecenia SQL operacji. ? oznacza wartość przekazywaną przez aplikację. Wynik sprawdzisz na ekranie operacji.',
    ),
    'empty': (
        '이 화면에서 검토, 미리보기 또는 실행을 하면 관련 SQL이 표시됩니다.',
        'Review, preview or run an operation on this screen to see its SQL.',
        'Sprawdź, wyświetl podgląd lub uruchom operację na tym ekranie, aby zobaczyć SQL.',
    ),
    'executed': ('DuckDB에 보낸 SQL', 'SQL sent to DuckDB', 'SQL wysłany do DuckDB'),
    'first_check': ('임시 DB에 보낸 SQL', 'SQL sent to the staging database', 'SQL wysłany do bazy tymczasowej'),
    'inspection': ('검사에 사용한 SQL', 'SQL sent during inspection', 'SQL wysłany podczas sprawdzania'),
    'application': ('적용 작업에서 보낸 SQL', 'SQL sent during apply', 'SQL wysłany podczas zapisu'),
    'planned': ('예정 SQL', 'Planned SQL', 'Planowany SQL'),
    'dimension': ('차원 테이블과 내부 ID 정의', 'Define a dimension table and its internal ID', 'Zdefiniuj tabelę wymiaru i jej ID'),
    'natural_key': ('Natural Key 조합을 내부 ID와 연결', 'Map natural key combinations to internal IDs', 'Powiąż klucze naturalne z ID'),
    'fact': ('팩트 키·차원 참조·금액 자료형 정의', 'Define the fact key, dimension references and numeric types', 'Zdefiniuj klucz faktu, wymiary i typy liczb'),
    'month_check': ('같은 월이 이미 적재됐는지 확인', 'Check if this month is already loaded', 'Sprawdź, czy miesiąc już wczytano'),
    'month_facts': ('팩트에서 해당 월에 저장된 행이 있는지 확인', 'Look for existing fact rows for this month', 'Sprawdź, czy fakty zawierają ten miesiąc'),
    'fact_load': ('차원 ID를 연결해 팩트 행을 적재', 'Load fact rows using dimension IDs', 'Wczytaj fakty i powiąż ID wymiarów'),
    'mapping_read': ('Natural Key와 차원 속성을 조회', 'Read natural keys and dimension attributes', 'Odczytaj klucze naturalne i atrybuty'),
    'mapping_field': ('관리 분류 열을 등록', 'Register a mapping field', 'Zarejestruj pole mapowania'),
    'mapping_remove': ('선택한 키와 분류의 기존 값을 제거', 'Remove the old value for this key and field', 'Usuń starą wartość klucza i pola'),
    'mapping_save': ('선택한 키와 분류에 새 값을 저장', 'Save the new value for this key and field', 'Zapisz nową wartość klucza i pola'),
    'report': ('JOIN으로 차원을 연결하고 WHERE로 거른 후 GROUP BY와 SUM으로 집계',
               'Use JOIN for dimensions, WHERE for filters, and GROUP BY and SUM for totals',
               'JOIN łączy wymiary, WHERE filtruje, GROUP BY i SUM obliczają sumy'),
}


class SqlView(QPushButton):
    """A More menu, so SQL stays one step away from the everyday buttons."""

    def __init__(self, parent, planned=tuple):
        super().__init__(parent)
        self.planned = planned
        self.statements = {}
        self.stage = 'executed'
        self._recording = None
        self.language = 'en'
        menu = QMenu(self)
        self.view = menu.addAction('', self._show)
        self.setMenu(menu)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def apply_language(self, language):
        self.language = language
        self.setText(self.t('more'))
        self.view.setText(self.t('title'))

    def clear(self):
        self.statements = {}
        self._recording = None

    def job(self, operation, *, stage='executed'):
        statements = {}
        self._recording = stage, statements

        def run(progress):
            return capture_sql(lambda: operation(progress), statements)

        return run

    def finish(self):
        if self._recording is not None:
            stage, statements = self._recording
            self._recording = None
            if statements:
                self.stage, self.statements = stage, statements

    def _show(self):
        statements = tuple(self.statements)
        planned = tuple(self.planned())
        dialog = QDialog(self)
        dialog.setWindowTitle(self.t('title'))
        dialog.resize(780, 480)
        layout = QVBoxLayout(dialog)
        hint = QLabel(self.t('help' if statements or planned else 'empty'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        if statements or planned:
            choices = QComboBox()
            choices.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            choices.setMinimumContentsLength(25)
            layout.addWidget(choices)
            sql = QPlainTextEdit()
            sql.setReadOnly(True)
            sql.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
            layout.addWidget(sql, 1)
            for state, items in ((self.stage, statements), ('planned', planned)):
                for item in items:
                    title = ' · '.join(filter(None, (self.t(state), item.subject, self.t(item.purpose))))
                    choices.addItem(title, item.sql)
            def select_statement():
                choices.setToolTip(choices.currentText())
                sql.setPlainText(choices.currentData() or '')

            choices.currentIndexChanged.connect(select_statement)
            select_statement()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        if statements or planned:
            copy = buttons.addButton(self.t('copy'), QDialogButtonBox.ButtonRole.ActionRole)
            copy.clicked.connect(lambda: QApplication.clipboard().setText(sql.toPlainText()))
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
