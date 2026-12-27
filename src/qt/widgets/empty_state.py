"""Centered message with one action for screens that have nothing to show yet."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget


_TEXT = {
    'start': ('첫 CSV로 시작', 'Start with your first CSV', 'Zacznij od pierwszego CSV'),
    'report': ('이 자료로 보고서 보기', 'View a report from this data', 'Pokaż raport z tych danych'),
}


def next_step_text(language, key):
    """Wording shared by every screen that points to the same next step."""
    return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(language, 1)]


class EmptyState(QWidget):
    action = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        layout.addStretch(1)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.button = QPushButton()
        self.button.setProperty('primary', 'true')
        self.button.clicked.connect(lambda: self.action.emit())
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(1)

    def set_content(self, message, button):
        self.message.setText(message)
        self.button.setText(button)
