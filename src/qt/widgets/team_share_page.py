"""Deploy prepared report CSVs and open a user-reviewed mail draft."""

from urllib.parse import quote

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
    QStackedLayout, QVBoxLayout, QWidget,
)

from src.background_jobs import JobCallbacks
from src.mart.database_view import saved_workspaces
from src.mart.storage import WorkspaceStore
from src.mart.team_share import publish_shared, share_batches, share_destination
from src.qt.dialogs import confirm_dialog, info_dialog

from .empty_state import EmptyState, next_step_text


_TEXT = {
    'db': ('DB 선택', 'Database', 'Baza'),
    'batch': ('준비된 CSV', 'Prepared CSVs', 'Przygotowane pliki CSV'),
    'folder': ('공유 폴더', 'Shared folder', 'Folder współdzielony'),
    'browse': ('폴더 선택', 'Choose folder', 'Wybierz folder'),
    'refresh': ('새로고침', 'Refresh', 'Odśwież'),
    'publish': ('선택 파일 배포', 'Publish selected files', 'Opublikuj zaznaczone pliki'),
    'mail': ('메일 초안 열기', 'Open email draft', 'Otwórz szkic e-maila'),
    'no_database': ('저장된 DB가 없습니다. CSV로 첫 DB를 만들고 보고서를 준비하면 여기서 공유할 수 있습니다.',
                    'There is no saved database yet. Create one from a CSV and prepare a report to share it here.',
                    'Nie ma jeszcze zapisanej bazy. Utwórz ją z pliku CSV i przygotuj raport, aby go tu udostępnić.'),
    'empty': ('보고서 화면에서 ‘배포용 CSV 준비’를 누르면 여기에 표시됩니다.',
              'Select “Prepare CSVs for sharing” on the report screen to list them here.',
              'Wybierz „Przygotuj CSV do udostępnienia” na ekranie raportu, aby zobaczyć tu pliki.'),
    'missing_database': ('이 DB를 저장 목록에서 찾을 수 없습니다. 위에서 다른 DB를 고르세요.',
                         'This database is no longer in the saved list. Choose another one above.',
                         'Tej bazy nie ma już na liście. Wybierz inną powyżej.'),
    'help': ('팀원이 Excel에서 읽는 공유 폴더를 고르세요. 기존 파일은 백업한 뒤 같은 이름으로 갱신합니다.',
             'Choose the team’s Excel source folder. The previous file is backed up before updating it under the same name.',
             'Wybierz folder źródłowy dla Excela. Poprzedni plik zostanie zarchiwizowany przed aktualizacją.'),
    'confirm': ('아래 공유 폴더에 {count}개 파일을 배포할까요?\n{path}',
                'Publish {count} files to this shared folder?\n{path}', 'Opublikować {count} plików w tym folderze?\n{path}'),
    'working': ('파일을 복사하고 확인하는 중입니다.', 'Copying and verifying files.', 'Kopiowanie i weryfikacja plików.'),
    'done': ('배포 확인 {ok}개 · 실패 {bad}개', 'Verified {ok} · Failed {bad}', 'Zweryfikowane: {ok} · Błędy: {bad}'),
    'ok': ('배포 확인', 'Verified', 'Zweryfikowano'),
    'bad': ('실패 또는 확인 필요', 'Failed or needs verification', 'Błąd lub wymagana weryfikacja'),
    'log': ('배포 결과 기록을 저장하지 못했습니다.', 'The publication log could not be saved.', 'Nie udało się zapisać dziennika publikacji.'),
    'subject': ('보고서 공유본 갱신 {start} ~ {end}', 'Reports updated {start} to {end}', 'Zaktualizowano raporty {start}–{end}'),
    'body': ('확인된 공유 보고서입니다.\n\n{files}\n\n공유 폴더: {path}\nExcel에서 ‘모두 새로 고침’을 누르세요.',
             'The following shared reports were verified.\n\n{files}\n\nShared folder: {path}\nSelect Refresh All in Excel.',
             'Zweryfikowane raporty:\n\n{files}\n\nFolder współdzielony: {path}\nWybierz Odśwież wszystko w Excelu.'),
}

_OUTCOME = Qt.ItemDataRole.UserRole + 1


class TeamSharePage(QWidget):
    start_requested = Signal()
    report_requested = Signal(object)

    def __init__(self, language, runner, registry):
        super().__init__()
        self.runner, self.registry = runner, registry
        self.busy = False
        self.result = None
        self._list_failed = False
        self._status = '', {}
        content = QWidget()
        self.empty_state = EmptyState()
        self.empty_state.action.connect(self.start_requested)
        self.stack = QStackedLayout(self)
        self.stack.addWidget(content)
        self.stack.addWidget(self.empty_state)
        layout = QVBoxLayout(content)
        top, destination, footer = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        self.db_label, self.batch_label, self.folder_label, self.help, self.status = [QLabel() for _ in range(5)]
        self.databases, self.batches = QComboBox(), QComboBox()
        self.folder = QLineEdit()
        self.refresh, self.browse, self.publish, self.mail, self.report = [QPushButton() for _ in range(5)]
        self.report.setProperty('primary', 'true')
        self.items = QListWidget()
        for label in (self.help, self.status):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
        for widget in (self.db_label, self.databases, self.batch_label, self.batches, self.refresh):
            top.addWidget(widget, 1 if widget is self.batches else 0)
        for widget in (self.folder_label, self.folder, self.browse):
            destination.addWidget(widget, 1 if widget is self.folder else 0)
        layout.addLayout(top)
        layout.addLayout(destination)
        layout.addWidget(self.help)
        layout.addWidget(self.items, 1)
        footer.addWidget(self.status, 1)
        footer.addWidget(self.report)
        footer.addWidget(self.mail)
        footer.addWidget(self.publish)
        layout.addLayout(footer)
        self.refresh.clicked.connect(lambda: self.open_existing(refresh=True))
        self.report.clicked.connect(lambda: self.report_requested.emit(self.databases.currentData()))
        self.browse.clicked.connect(self._browse)
        self.publish.clicked.connect(self._publish)
        self.mail.clicked.connect(self._mail)
        self.databases.currentIndexChanged.connect(self._load_batches)
        self.batches.currentIndexChanged.connect(self._load_files)
        self.folder.textChanged.connect(self._update)
        self.items.itemChanged.connect(self._update)
        self.apply_language(language)

    def t(self, key):
        return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(self.language, 1)]

    def apply_language(self, language):
        self.language = language
        for widget, key in ((self.db_label, 'db'), (self.batch_label, 'batch'), (self.folder_label, 'folder'),
                            (self.refresh, 'refresh'), (self.browse, 'browse'), (self.publish, 'publish'),
                            (self.mail, 'mail'), (self.help, 'help')):
            widget.setText(self.t(key))
        self.report.setText(next_step_text(language, 'report'))
        self.empty_state.set_content(self.t('no_database'), next_step_text(language, 'start'))
        if self._status[0]:
            self._render_status()
        self._label_items()
        self._update()

    def _set_status(self, key='', **values):
        self._status = key, values
        self.status.setToolTip('')
        self._render_status()

    def _render_status(self):
        key, values = self._status
        text = self.t(key).format(**values) if key else ''
        if key == 'done' and values['unlogged']:
            text += '\n' + self.t('log')
        self.status.setText(text)

    def _show_error(self, error):
        self._set_status()
        self.status.setText(str(error))

    def _label_items(self):
        for index in range(self.items.count()):
            item = self.items.item(index)
            outcome = item.data(_OUTCOME)
            name = item.data(Qt.ItemDataRole.UserRole)
            item.setText(name if outcome is None else f'{name} · {self.t("ok" if outcome else "bad")}')

    def _keeps_work(self, path, batch):
        """Coming back to the same prepared files keeps the publication result and the typed folder."""
        shown = [self.batches.itemData(index)[0] for index in range(self.batches.count())]
        current = self.batches.currentData()
        if self._list_failed or not shown or current is None or batch not in ('', current[0]):
            return False
        try:
            return shown == [token for token, _ in share_batches(WorkspaceStore(path))]
        except (OSError, ValueError, KeyError):
            return False

    def open_existing(self, preferred=None, *, batch='', refresh=False):
        if self.busy:
            return
        current = self.databases.currentData()
        selected = preferred or current
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            self._list_failed = True
            if preferred is not None:
                self.databases.blockSignals(True)
                self.databases.setCurrentIndex(-1)
                self.databases.blockSignals(False)
                self._load_batches()
            self._show_error(error)
            self._update()
            return
        keep = not refresh and current in workspaces and selected == current and self._keeps_work(current, batch)
        self._list_failed = False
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
            self._update()
            return
        self._load_batches(batch=batch)

    def _load_batches(self, *, batch=''):
        if self.busy:
            return
        path = self.databases.currentData()
        self.batches.blockSignals(True)
        self.batches.clear()
        self.folder.clear()
        try:
            if path is not None:
                store = WorkspaceStore(path)
                self.folder.setText(share_destination(store))
                for token, record in share_batches(store):
                    self.batches.addItem(f'{record["start"]} ~ {record["end"]} · {token[:15]}', (token, record))
                if batch:
                    # Select nothing rather than an older set of files.
                    tokens = [self.batches.itemData(index)[0] for index in range(self.batches.count())]
                    self.batches.setCurrentIndex(tokens.index(batch) if batch in tokens else -1)
        except (OSError, ValueError, KeyError) as error:
            self._load_files()
            self._show_error(error)
        else:
            self._load_files()
        finally:
            self.batches.blockSignals(False)

    def _load_files(self):
        self.result = None
        self.items.clear()
        batch = self.batches.currentData()
        for entry in batch[1]['files'] if batch else ():
            item = QListWidgetItem(entry['file'], self.items)
            item.setData(Qt.ItemDataRole.UserRole, entry['file'])
            if entry.get('sha256'):
                item.setCheckState(Qt.CheckState.Checked)
            else:
                item.setData(_OUTCOME, False)
                item.setToolTip(entry.get('error', ''))
        self._label_items()
        missing = self.databases.currentData() is None
        self._set_status('' if batch else 'missing_database' if missing else 'empty')
        self._update()

    def _selected(self):
        return [self.items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.items.count())
                if self.items.item(i).checkState() == Qt.CheckState.Checked]

    def _update(self):
        # A failed folder read is not an empty list, so its message stays visible.
        self.stack.setCurrentIndex(1 if self.databases.count() == 0 and not self._list_failed else 0)
        self.report.setVisible(self.databases.currentData() is not None and self.batches.count() == 0)
        self.report.setEnabled(not self.busy)
        for widget in (self.databases, self.batches, self.folder, self.refresh, self.browse, self.items):
            widget.setEnabled(not self.busy)
        self.publish.setEnabled(not self.busy and bool(self._selected() and self.folder.text().strip()))
        self.mail.setEnabled(not self.busy and bool(self.result and any(row[1] for row in self.result[3])))

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, self.t('folder'), self.folder.text())
        if path:
            self.folder.setText(path)

    def _publish(self):
        files = self._selected()
        folder = self.folder.text().strip()
        if self.busy or not files or not folder:
            return
        if not confirm_dialog(self, self.t('publish'), self.t('confirm').format(count=len(files), path=folder)):
            return
        store = WorkspaceStore(self.databases.currentData())
        token = self.batches.currentData()[0]
        self.busy = True
        self.result = None
        self._set_status('working')
        self._update()

        def done(result):
            self.result = result
            _, _, _, rows, warning = result
            results = {file: (ok, detail) for file, ok, detail in rows}
            for index in range(self.items.count()):
                item = self.items.item(index)
                filename = item.data(Qt.ItemDataRole.UserRole)
                if filename in results:
                    ok, detail = results[filename]
                    item.setData(_OUTCOME, bool(ok))
                    item.setToolTip(detail)
                    if ok:
                        item.setCheckState(Qt.CheckState.Unchecked)
            self._label_items()
            count = sum(ok for _, ok, _ in rows)
            self._set_status('done', ok=count, bad=len(rows) - count, unlogged=bool(warning))
            if warning:
                self.status.setToolTip(warning)

        def finished():
            self.busy = False
            self._update()

        if not self.runner.start('mart-share', lambda _: publish_shared(store, token, files, folder), JobCallbacks(
            on_progress=lambda *_: None, on_success=done, on_error=self._show_error, on_finished=finished,
        )):
            self._set_status()
            finished()

    def _mail(self):
        if self.busy or not self.result:
            return
        folder, start, end, rows, _ = self.result
        verified = [file for file, ok, _ in rows if ok]
        if not verified:
            return
        subject = self.t('subject').format(start=start, end=end)
        body = self.t('body').format(files='\n'.join(verified), path=folder)
        link = QUrl.fromEncoded(f'mailto:?subject={quote(subject, safe="")}&body={quote(body, safe="")}'.encode('ascii'))
        if not QDesktopServices.openUrl(link):
            info_dialog(self, subject, body)
