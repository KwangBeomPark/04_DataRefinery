"""First screen: try the example, start with a CSV, or continue with a saved database."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from src.mart.database_view import saved_workspaces
from src.mart.storage import WorkspaceStore


_TEXT = {
    'first_title': ('월별 CSV를 모아 보고서로 만듭니다', 'Turn monthly CSV files into reports', 'Zamień miesięczne pliki CSV w raporty'),
    'first_help': ('처음이라면 예제로 결과부터 확인해 보세요. 원본 CSV는 읽기만 하고 바꾸지 않습니다.',
                   'New here? Look at an example result first. Your source CSV is only read, never changed.',
                   'Pierwszy raz? Zobacz najpierw przykładowy wynik. Źródłowy plik CSV jest tylko odczytywany.'),
    'title': ('무엇을 할까요?', 'What would you like to do?', 'Co chcesz zrobić?'),
    'help': ('작업할 DB를 고르고 새 월을 추가하거나 보고서를 보세요.',
             'Choose a database, then add a month or view a report.',
             'Wybierz bazę, a potem dodaj miesiąc lub pokaż raport.'),
    'db': ('DB 선택', 'Database', 'Baza'),
    'month': ('새 월 CSV 추가', 'Add a monthly CSV', 'Dodaj miesięczny CSV'),
    'report': ('보고서 보기', 'View a report', 'Pokaż raport'),
    'example': ('예제로 보고서 보기', 'View an example report', 'Zobacz przykładowy raport'),
    'own': ('내 CSV로 시작', 'Start with my CSV', 'Zacznij od mojego CSV'),
    'new': ('새 DB 만들기', 'Create a database', 'Utwórz bazę'),
    'draft': ('저장한 초안 이어서', 'Continue saved draft', 'Kontynuuj zapisany szkic'),
    'error': ('저장된 DB 목록을 읽지 못했습니다. {detail}', 'Could not read the saved databases. {detail}',
              'Nie udało się odczytać zapisanych baz. {detail}'),
}


def _last_changed(path):
    try:
        return WorkspaceStore(path).database.stat().st_mtime
    except OSError:
        return 0


class StartPage(QWidget):
    example_requested = Signal()
    own_requested = Signal()
    draft_requested = Signal()
    month_requested = Signal(object)
    report_requested = Signal(object)

    def __init__(self, language, registry, draft_path):
        super().__init__()
        self.language, self.registry, self.draft_path = language, registry, draft_path
        self._error = ''
        outer = QVBoxLayout(self)
        outer.addStretch(1)
        card = QFrame()
        card.setProperty('card', 'true')
        card.setMinimumWidth(560)
        card.setMaximumWidth(760)
        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        outer.addStretch(2)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(14)
        self.title, self.help, self.status, self.db_label = [QLabel() for _ in range(4)]
        self.title.setStyleSheet('font-size: 20px; font-weight: 700;')
        for label in (self.title, self.help, self.status):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.help)
        self.databases = QComboBox()
        self.databases.setMinimumContentsLength(18)
        database_row = QHBoxLayout()
        database_row.addWidget(self.db_label)
        database_row.addWidget(self.databases, 1)
        layout.addLayout(database_row)
        self.month, self.report, self.example, self.own, self.draft = [QPushButton() for _ in range(5)]
        main_row, other_row = QHBoxLayout(), QHBoxLayout()
        for button in (self.month, self.report):
            main_row.addWidget(button, 1)
        for button in (self.example, self.own, self.draft):
            other_row.addWidget(button, 1)
        layout.addLayout(main_row)
        layout.addLayout(other_row)
        layout.addWidget(self.status)
        self.month.setProperty('primary', 'true')
        self.month.clicked.connect(lambda: self.month_requested.emit(self.databases.currentData()))
        self.report.clicked.connect(lambda: self.report_requested.emit(self.databases.currentData()))
        self.example.clicked.connect(lambda: self.example_requested.emit())
        self.own.clicked.connect(lambda: self.own_requested.emit())
        self.draft.clicked.connect(lambda: self.draft_requested.emit())
        self.apply_language(language)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def apply_language(self, language):
        self.language = language
        for widget, key in ((self.db_label, 'db'), (self.month, 'month'), (self.report, 'report'),
                            (self.example, 'example'), (self.draft, 'draft')):
            widget.setText(self.t(key))
        self._render()

    def open_existing(self):
        selected = self.databases.currentData()
        self._error = ''
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            workspaces = []
            self._error = str(error)
        self.databases.clear()
        for path in workspaces:
            self.databases.addItem(path.name, path)
        if workspaces:
            current = selected if selected in workspaces else max(workspaces, key=_last_changed)
            self.databases.setCurrentIndex(workspaces.index(current))
        self._render()

    def _render(self):
        saved = self.databases.count() > 0
        self.title.setText(self.t('title' if saved else 'first_title'))
        self.help.setText(self.t('help' if saved else 'first_help'))
        self.own.setText(self.t('new' if saved else 'own'))
        for widget in (self.db_label, self.databases, self.month, self.report):
            widget.setVisible(saved)
        self.draft.setVisible(self.draft_path.is_file())
        # Exactly one filled button: the example for newcomers, the next month otherwise.
        self.example.setProperty('primary', 'false' if saved else 'true')
        self.example.style().unpolish(self.example)
        self.example.style().polish(self.example)
        self.status.setText(self.t('error').format(detail=self._error) if self._error else '')
        self.status.setVisible(bool(self._error))
