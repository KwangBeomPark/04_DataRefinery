"""Deploy prepared report CSVs and open a user-reviewed mail draft."""

from urllib.parse import quote

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from src.background_jobs import JobCallbacks
from src.mart.database_view import saved_workspaces
from src.mart.storage import WorkspaceStore
from src.mart.team_share import publish_shared, share_batches, share_destination
from src.qt.dialogs import confirm_dialog, info_dialog


_TEXT = {
    'db': ('DB 선택', 'Database', 'Baza'),
    'batch': ('준비된 CSV', 'Prepared CSVs', 'Przygotowane pliki CSV'),
    'folder': ('공유 폴더', 'Shared folder', 'Folder współdzielony'),
    'browse': ('폴더 선택', 'Choose folder', 'Wybierz folder'),
    'refresh': ('새로고침', 'Refresh', 'Odśwież'),
    'publish': ('선택 파일 배포', 'Publish selected files', 'Opublikuj zaznaczone pliki'),
    'mail': ('메일 초안 열기', 'Open email draft', 'Otwórz szkic e-maila'),
    'empty': ('4번에서 배포용 CSV를 준비하면 여기에 표시됩니다.', 'Prepare CSVs in screen 4 to list them here.', 'Przygotuj pliki CSV na ekranie 4.'),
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


class TeamSharePage(QWidget):
    def __init__(self, language, runner, registry):
        super().__init__()
        self.runner, self.registry = runner, registry
        self.busy = False
        self.result = None
        layout = QVBoxLayout(self)
        top, destination, footer = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        self.db_label, self.batch_label, self.folder_label, self.help, self.status = [QLabel() for _ in range(5)]
        self.databases, self.batches = QComboBox(), QComboBox()
        self.folder = QLineEdit()
        self.refresh, self.browse, self.publish, self.mail = [QPushButton() for _ in range(4)]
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
        footer.addWidget(self.mail)
        footer.addWidget(self.publish)
        layout.addLayout(footer)
        self.refresh.clicked.connect(self.open_existing)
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
        self._update()

    def open_existing(self, preferred=None):
        if self.busy:
            return
        selected = preferred or self.databases.currentData()
        try:
            workspaces = saved_workspaces(self.registry)
        except OSError as error:
            self.status.setText(str(error))
            return
        self.databases.blockSignals(True)
        self.databases.clear()
        for path in workspaces:
            self.databases.addItem(path.name, path)
        if selected in workspaces:
            self.databases.setCurrentIndex(workspaces.index(selected))
        self.databases.blockSignals(False)
        self._load_batches()

    def _load_batches(self):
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
                for token, batch in share_batches(store):
                    self.batches.addItem(f'{batch["start"]} ~ {batch["end"]} · {token[:15]}', (token, batch))
        except (OSError, ValueError, KeyError) as error:
            self._load_files()
            self.status.setText(str(error))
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
                item.setText(f'{entry["file"]} · {self.t("bad")}')
                item.setToolTip(entry.get('error', ''))
        self.status.setText('' if batch else self.t('empty'))
        self._update()

    def _selected(self):
        return [self.items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.items.count())
                if self.items.item(i).checkState() == Qt.CheckState.Checked]

    def _update(self):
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
        self.status.setText(self.t('working'))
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
                    item.setText(f'{filename} · {self.t("ok" if ok else "bad")}')
                    item.setToolTip(detail)
                    if ok:
                        item.setCheckState(Qt.CheckState.Unchecked)
            count = sum(ok for _, ok, _ in rows)
            self.status.setText(self.t('done').format(ok=count, bad=len(rows) - count))
            if warning:
                self.status.setText(self.status.text() + '\n' + self.t('log'))
                self.status.setToolTip(warning)

        def finished():
            self.busy = False
            self._update()

        if not self.runner.start('mart-share', lambda _: publish_shared(store, token, files, folder), JobCallbacks(
            on_progress=lambda *_: None, on_success=done, on_error=lambda error: self.status.setText(str(error)), on_finished=finished,
        )):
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
