"""Small parts shared by the main work screens."""

import re
from pathlib import Path

from PySide6.QtWidgets import QComboBox, QProgressBar

_CSV_TYPES = {'.csv', '.tsv'}


class BusyBar(QProgressBar):
    """Thin bar for work whose end cannot be predicted. It keeps its space, so tables do not jump."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(0, 0)
        self.setTextVisible(False)
        self.setFixedHeight(4)
        policy = self.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)
        self.hide()


def set_primary(button, primary):
    """Fill or clear a button. Qt restyles it only after a repolish."""
    value = 'true' if primary else 'false'
    if button.property('primary') == value:
        return
    button.setProperty('primary', value)
    button.style().unpolish(button)
    button.style().polish(button)


def fit_contents(combo, maximum=None):
    """Follow the items added after the first show, so months and names are not cut off."""
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    if maximum is not None:
        combo.setMaximumWidth(maximum)


def breakable(text):
    """Let a long column name without spaces wrap after its separators."""
    return re.sub(r'([_/.\-])', '\\1\u200b', text)


def dropped_files(event):
    """Return the local files of a drag event."""
    data = event.mimeData()
    return [Path(url.toLocalFile()) for url in data.urls() if url.isLocalFile()] if data.hasUrls() else []


def dropped_csv_problem(paths):
    """Name what is wrong with dropped files, or return an empty string for one CSV."""
    if len(paths) != 1:
        return 'drop_one'
    return '' if paths[0].suffix.casefold() in _CSV_TYPES and paths[0].is_file() else 'drop_csv'
