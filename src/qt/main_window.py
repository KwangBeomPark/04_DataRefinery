"""PySide6 MainWindow for Data Refinery."""

from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from src.background_jobs import BackgroundJobRunner, JobCallbacks
from src.app_paths import dataset_storage_directory
from src.diagnostics import record_error
from src.duckdb_runtime import duckdb_import_error, duckdb_unavailable_message
from src.i18n import _LANGUAGE_CODES, _UI_TEXT
from src.qt.dialogs import confirm_dialog, info_dialog
from src.qt.jobs import create_qt_job_runner
from src.qt.tabs.aggregator.tab import AggregatorTab
from src.qt.tabs.data_tools_tab import DataToolsTab
from src.qt.theme import PALETTE
from src.update_checker import (
    ReleaseInfo,
    check_for_update,
    fetch_latest_release,
    load_settings,
    save_settings,
    version_key,
)
from src.version import __version__

_WORK_MENU = {
    "ko": ("새 DB 만들기", "월 자료 추가", "차원 매핑 관리", "보고서 뽑기", "팀에 공유",
           "기존 DWH 작업공간", "기존 데이터셋 배포", "보조 도구", "CSV 구조 복구",
           "일회성 피벗 집계", "프로모션 변환"),
    "en": ("Create database", "Add a month", "Manage dimension mappings", "Create reports", "Share with team",
           "Existing DWH workspace", "Existing dataset publisher", "Tools", "Repair CSV", "One-off pivot", "Convert promotions"),
    "pl": ("Utwórz bazę", "Dodaj miesiąc", "Zarządzaj mapowaniem wymiarów", "Twórz raporty", "Udostępnij zespołowi",
           "Dotychczasowa hurtownia", "Dotychczasowa publikacja danych", "Narzędzia", "Napraw CSV",
           "Jednorazowa tabela przestawna", "Konwertuj promocje"),
}
_VISIBLE_WORK = (0, 1, 2, 3, 4, 6)
_HOME = -1
_HOME_LABEL = {"ko": "시작 화면", "en": "Start screen", "pl": "Ekran startowy"}
_BUSY_NOTICE = {
    "ko": "이 화면에서 진행 중인 작업이 끝난 뒤 다시 눌러 주세요.",
    "en": "Try again when the running operation on this screen finishes.",
    "pl": "Spróbuj ponownie po zakończeniu trwającego zadania na tym ekranie.",
}
_CLOSE_BUSY = {
    "ko": ("작업 진행 중", "진행 중인 작업이 끝난 뒤 다시 시도해 주세요."),
    "en": ("Operation running", "Try again when the running operation finishes."),
    "pl": ("Trwa zadanie", "Spróbuj ponownie po zakończeniu trwającego zadania."),
}
_CLOSE_UNSAVED = {
    "ko": ("저장하지 않은 설계", "새 DB 설계를 아직 저장하지 않았습니다. 지금 닫으면 사라집니다.\n\n저장하지 않고 닫을까요?"),
    "en": ("Unsaved design", "The new database design is not saved. It will be lost if you close now.\n\nClose without saving?"),
    "pl": ("Niezapisany projekt", "Projekt nowej bazy nie został zapisany i zniknie po zamknięciu.\n\nZamknąć bez zapisywania?"),
}
_STRUCTURE_TITLE = {"ko": "DB 구조 보기", "en": "View database structure", "pl": "Struktura bazy"}


class _DatabaseUnavailableTab(QWidget):
    def __init__(self, error: Exception):
        super().__init__()
        self._error = error
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        layout.addStretch()

    def apply_language(self, language: str) -> None:
        self.notice.setText(duckdb_unavailable_message(self._error, language))


class MainWindow(QMainWindow):
    """Main desktop application window for Data Refinery."""

    def closeEvent(self, event):
        if self.new_database is not None:
            if self.team_share.busy:
                event.ignore()
                self._open_work(4, query=False)
                return
            if self.new_database.busy:
                event.ignore()
                self._open_work(0)
                return
            if self.database_view.busy:
                event.ignore()
                self.structure_dialog.show()
                self.database_view._set_status('close_wait')
                return
            if self.dimension_mapping.busy:
                event.ignore()
                self._open_work(2, query=False)
                self.dimension_mapping._set_status('wait')
                return
            if self.monthly_load.busy:
                event.ignore()
                self._open_work(1, query=False)
                self.monthly_load._set_status('wait')
                return
            if self.customer_report.busy:
                event.ignore()
                self._open_work(3, query=False)
                self.customer_report._set_status('wait')
                return
            if not self.confirm_close():
                event.ignore()
                return
            self.new_database.discard_check()
        super().closeEvent(event)

    def confirm_close(self):
        """Ask once before an unsaved design is lost. The updater asks before it starts the installer."""
        if self.new_database is None:
            return True
        # closeEvent has already sent the user to a busy screen; this stops an update during a load.
        if any(page.busy for page in (
            self.new_database, self.database_view, self.monthly_load, self.dimension_mapping, self.customer_report, self.team_share,
        )):
            title, message = _CLOSE_BUSY.get(self.language_code, _CLOSE_BUSY["en"])
            info_dialog(self, title, message)
            return False
        if self._close_confirmed or not self.new_database.has_unsaved_design():
            return True
        title, message = _CLOSE_UNSAVED.get(self.language_code, _CLOSE_UNSAVED["en"])
        if confirm_dialog(self, title, message):
            return True
        self._open_work(0)
        return False

    @staticmethod
    def _resource_path(relative_path: str) -> str:
        bundle_root = getattr(sys, "_MEIPASS", None)
        if bundle_root is not None:
            return os.path.join(bundle_root, "assets", relative_path)
        return str(Path(__file__).resolve().parents[2] / "assets" / relative_path)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.language_code = "en"
        self._close_confirmed = False
        self.job_runner: BackgroundJobRunner = create_qt_job_runner()
        self._update_settings = load_settings()
        self._available_release: ReleaseInfo | None = None
        self._startup_update_checked = False

        self._init_window()
        self._init_ui()
        self.apply_language("ko")  # Default to Korean per user rule

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._startup_update_checked:
            self._startup_update_checked = True
            if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                QTimer.singleShot(600, self.start_background_update_check)

    def _init_window(self) -> None:
        self.setWindowTitle(f"Data Refinery v{__version__}")
        self.resize(1280, 720)
        self.setMinimumSize(820, 650)

        icon_path = self._resource_path("icons/icon.ico")
        if os.path.exists(icon_path):
            self.setWindowIcon(QIcon(icon_path))

    def _init_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(16, 12, 16, 12)
        main_layout.setSpacing(10)

        # Main work and tools share one row.
        top_bar = QWidget()
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(12)

        self.lbl_app_title = QLabel("Data Refinery")
        self.lbl_app_title.setStyleSheet(f"font-size: 16px; font-weight: bold; color: {PALETTE['navy']};")
        top_layout.addWidget(self.lbl_app_title)
        self.work_button = QPushButton()
        self.work_menu = QMenu(self.work_button)
        self.work_button.setMenu(self.work_menu)
        top_layout.addWidget(self.work_button)
        top_layout.addStretch(1)
        self.tools_button = QPushButton()
        self.tools_menu = QMenu(self.tools_button)
        self.tools_button.setMenu(self.tools_menu)
        top_layout.addWidget(self.tools_button)

        # Language Selector
        top_layout.addWidget(QLabel("🌐"))
        self.combo_language = QComboBox()
        self._lang_display_to_code = {}
        for display_name, code in _LANGUAGE_CODES.items():
            self._lang_display_to_code[display_name] = code
            self.combo_language.addItem(display_name)
        # Select Korean initially
        ko_idx = self.combo_language.findText("한국어")
        if ko_idx >= 0:
            self.combo_language.setCurrentIndex(ko_idx)
        self.combo_language.currentIndexChanged.connect(self._on_language_changed)
        top_layout.addWidget(self.combo_language)

        # Visible one-click update action when a newer release is discovered
        self.btn_update_now = QPushButton()
        self.btn_update_now.setVisible(False)
        self.btn_update_now.setStyleSheet(
            f"QPushButton {{ background-color: {PALETTE['accent']}; color: white; "
            "font-weight: bold; padding: 5px 12px; border-radius: 6px; border: none; }} "
            "QPushButton:hover { background-color: #1D4ED8; }"
        )
        self.btn_update_now.clicked.connect(self._on_open_available_update)
        top_layout.addWidget(self.btn_update_now)

        # Update and application information menu.
        self.btn_settings = QPushButton("업데이트 / 정보 ▾")
        self.menu_settings = QMenu(self)
        self.act_auto_update = self.menu_settings.addAction("새 버전 자동 확인")
        self.act_auto_update.setCheckable(True)
        self.act_auto_update.setChecked(bool(self._update_settings.get("update_check_enabled", True)))
        self.act_auto_update.toggled.connect(self._on_toggle_auto_update)
        self.menu_settings.addSeparator()
        self.act_check_update = self.menu_settings.addAction("업데이트 확인...", self._on_check_update)
        self.act_visit_repo = self.menu_settings.addAction("GitHub 저장소 방문...", self._on_visit_repo)
        self.menu_settings.addSeparator()
        self.act_about = self.menu_settings.addAction("정보 (About)...", self._on_about)
        self.btn_settings.setMenu(self.menu_settings)
        top_layout.addWidget(self.btn_settings)

        main_layout.addWidget(top_bar)

        self.pages = QStackedWidget()
        duckdb_error = duckdb_import_error()
        self.new_database = self.start_page = None
        if duckdb_error is None:
            from src.qt.tabs.dataset.tab import DatasetPublisherTab
            from src.qt.widgets.customer_report_page import CustomerReportPage
            from src.qt.widgets.database_view_page import DatabaseViewPage
            from src.qt.widgets.dimension_mapping_page import DimensionMappingPage
            from src.qt.widgets.monthly_load_page import MonthlyLoadPage
            from src.qt.widgets.new_database_page import NewDatabasePage
            from src.qt.widgets.start_page import StartPage
            from src.qt.widgets.team_share_page import TeamSharePage

            self.tab_dataset = DatasetPublisherTab(language_code=self.language_code, job_runner=self.job_runner)
            registry = dataset_storage_directory() / "mart_workspaces"
            self.new_database = NewDatabasePage(self.language_code, self.job_runner, registry)
            self.dimension_mapping = DimensionMappingPage(self.language_code, self.job_runner, registry)
            self.monthly_load = MonthlyLoadPage(self.language_code, self.job_runner, registry)
            self.customer_report = CustomerReportPage(self.language_code, self.job_runner, registry)
            self.team_share = TeamSharePage(self.language_code, self.job_runner, registry)
            self.database_view = DatabaseViewPage(self.language_code, self.job_runner, registry)
            self.structure_dialog = QDialog(self)
            self.structure_dialog.resize(1100, 630)
            QVBoxLayout(self.structure_dialog).addWidget(self.database_view)
            self.new_database.structure_requested.connect(self._show_db_structure)
            self.dimension_mapping.structure_requested.connect(self._show_db_structure)
            self.monthly_load.structure_requested.connect(self._show_db_structure)
            self.monthly_load.mapping_requested.connect(self._show_dimension_mapping)
            self.database_view.mapping_requested.connect(self._show_dimension_mapping)
            self.dimension_mapping.mappings_changed.connect(self.monthly_load.invalidate_mapping_preview)
            self.start_page = StartPage(self.language_code, registry, self.new_database.draft_path)
            self.start_page.example_requested.connect(self._show_example)
            self.start_page.own_requested.connect(self._start_new_database)
            self.start_page.draft_requested.connect(self._continue_draft)
            for page in (self.monthly_load, self.dimension_mapping, self.customer_report, self.team_share):
                page.start_requested.connect(self._start_new_database)
            for page in (self.start_page, self.new_database, self.monthly_load, self.team_share):
                page.report_requested.connect(self._show_report)
            for page in (self.start_page, self.new_database):
                page.month_requested.connect(self._show_monthly_load)
            self.customer_report.share_requested.connect(self._show_team_share)
            first_page = self.new_database
        else:
            record_error("duckdb_startup", duckdb_error)
            self.tab_dataset = _DatabaseUnavailableTab(duckdb_error)
            self.dimension_mapping = _DatabaseUnavailableTab(duckdb_error)
            self.monthly_load = _DatabaseUnavailableTab(duckdb_error)
            self.customer_report = _DatabaseUnavailableTab(duckdb_error)
            self.team_share = _DatabaseUnavailableTab(duckdb_error)
            first_page = _DatabaseUnavailableTab(duckdb_error)
        self.first_page = first_page
        self.tab_aggregator = AggregatorTab(language_code=self.language_code, job_runner=self.job_runner)
        self.tab_tools = DataToolsTab(language_code=self.language_code, job_runner=self.job_runner)

        # Backward-compatibility handles
        self.tab_csv = self.tab_tools.tab_csv
        self.tab_promotion = self.tab_tools.tab_promotion

        for page in (first_page, self.monthly_load, self.dimension_mapping, self.customer_report, self.team_share,
                     self.tab_dataset, self.tab_aggregator, self.tab_tools):
            self.pages.addWidget(page)
        self._active_work = 0
        if self.start_page is not None:
            self.pages.addWidget(self.start_page)
            self.home_action = self.work_menu.addAction("", lambda: self._open_work(_HOME))
            self.work_menu.addSeparator()
        self.work_actions = [
            self.work_menu.addAction("", lambda checked=False, index=index: self._open_work(index))
            for index in range(5)
        ]
        self.work_menu.addSeparator()
        for index in _VISIBLE_WORK[5:]:
            self.work_actions.append(self.work_menu.addAction("", lambda checked=False, index=index: self._open_work(index)))
        self.tools_actions = [
            self.tools_menu.addAction("", lambda checked=False, index=index: self._open_work(index))
            for index in (8, 9, 10)
        ]
        main_layout.addWidget(self.pages, stretch=1)

        # 3. Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.lbl_status_msg = QLabel("준비됨")
        self.status_bar.addWidget(self.lbl_status_msg, stretch=1)
        self.lbl_version = QLabel(f"v{__version__}")
        self.status_bar.addPermanentWidget(self.lbl_version)
        self.status_bar.hide()
        if self.start_page is not None:
            self._open_work(_HOME)

    def _work_label(self, index):
        if index == _HOME:
            return _HOME_LABEL.get(self.language_code, _HOME_LABEL["en"])
        label = _WORK_MENU.get(self.language_code, _WORK_MENU["en"])[index]
        return f"{index + 1}. {label}" if index < 5 else label

    def _show_db_structure(self, path, dimension=None):
        self.structure_dialog.open()
        self.database_view.open_existing(preferred=path, table='dim_' + dimension if dimension else None)

    def _show_dimension_mapping(self, path, dimension):
        if self.dimension_mapping.busy:
            info_dialog(self, self._work_label(2), self.dimension_mapping.t('working'))
            return
        self.structure_dialog.close()
        self._open_work(2, query=False)
        self.dimension_mapping.open_existing(preferred=path, dimension=dimension)

    def _start_new_database(self):
        self._open_work(0)
        self.new_database.start_new()

    def _continue_draft(self):
        self._open_work(0)
        self.new_database.restore_draft()

    def _show_example(self):
        from src.qt.widgets.practice_dialog import PracticeDialog

        dialog = PracticeDialog(self.language_code, self)
        wants_own = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if wants_own:
            self._start_new_database()

    def _show_report(self, path):
        self._open_for(3, self.customer_report, path, preview=True)

    def _show_monthly_load(self, path):
        self._open_for(1, self.monthly_load, path)

    def _show_team_share(self, path, batch=""):
        self._open_for(4, self.team_share, path, batch=batch)

    def _open_for(self, index, page, path, **options):
        # Stay here while busy: the page would show another database than the one asked for.
        if page.busy:
            notice = _BUSY_NOTICE.get(self.language_code, _BUSY_NOTICE["en"])
            info_dialog(self, self._work_label(index), f"{notice}\n\n{page.status.text()}")
            return
        self._open_work(index, query=False)
        page.open_existing(preferred=path, **options)

    def _open_work(self, index, *, query=True):
        if index not in (_HOME, 0, 1, 2, 3, 4, 6, 8, 9, 10):
            return
        if index in (8, 10):
            self.tab_tools.sub_tab_widget.setCurrentWidget(self.tab_csv if index == 8 else self.tab_promotion)
        page = {_HOME: self.start_page, 0: self.first_page, 1: self.monthly_load, 2: self.dimension_mapping, 3: self.customer_report, 4: self.team_share, 6: self.tab_dataset,
                8: self.tab_tools, 9: self.tab_aggregator, 10: self.tab_tools}[index]
        self._active_work = index
        self.pages.setCurrentWidget(page)
        self.status_bar.setVisible(index not in (_HOME, 0, 1, 2, 3, 4))
        if index in (_HOME, 1, 2, 3, 4) and query and self.new_database is not None:
            page.open_existing()
        self.work_button.setText(self._work_label(index))

    def _on_language_changed(self, index: int) -> None:
        display_name = self.combo_language.currentText()
        code = self._lang_display_to_code.get(display_name, "ko")
        self.apply_language(code)

    def apply_language(self, lang_code: str) -> None:
        self.language_code = lang_code
        t = _UI_TEXT.get(lang_code, _UI_TEXT["ko"])

        self.setWindowTitle(f"Data Refinery v{__version__}")
        self.act_auto_update.setText(t.get("update_enabled", "새 버전 자동 확인"))
        self.act_check_update.setText(t.get("menu_check_update", "업데이트 확인..."))
        self.act_visit_repo.setText(t.get("menu_visit_repo", "GitHub 저장소 방문..."))
        self.act_about.setText(t.get("menu_about", "정보 (About)..."))
        self.lbl_status_msg.setText(t.get("status_ready", "준비됨"))
        self._refresh_update_controls()

        labels = _WORK_MENU.get(lang_code, _WORK_MENU["en"])
        self.work_button.setText(self._work_label(self._active_work))
        self.tools_button.setText(labels[7])
        for action, index in zip(self.work_actions, _VISIBLE_WORK):
            action.setText(self._work_label(index))
        for action, label in zip(self.tools_actions, labels[8:]):
            action.setText(label)

        if self.start_page is not None:
            self.home_action.setText(self._work_label(_HOME))
            self.start_page.apply_language(lang_code)
        self.first_page.apply_language(lang_code)
        self.monthly_load.apply_language(lang_code)
        self.dimension_mapping.apply_language(lang_code)
        self.customer_report.apply_language(lang_code)
        self.team_share.apply_language(lang_code)
        if self.new_database is not None:
            self.database_view.apply_language(lang_code)
            self.structure_dialog.setWindowTitle(_STRUCTURE_TITLE.get(lang_code, _STRUCTURE_TITLE["en"]))
        self.tab_dataset.apply_language(lang_code)
        self.tab_aggregator.apply_language(lang_code)
        self.tab_tools.apply_language(lang_code)

    def _refresh_update_controls(self) -> None:
        t = _UI_TEXT.get(self.language_code, _UI_TEXT["ko"])
        base_menu_text = t["update_info_menu"]
        if self._available_release is not None:
            version = self._available_release.version
            self.btn_settings.setText(f"{base_menu_text} •")
            badge_text = {
                "ko": f"⚡ v{version} 업데이트 설치",
                "en": f"⚡ Update v{version}",
                "pl": f"⚡ Aktualizacja v{version}",
            }.get(self.language_code, f"⚡ Update v{version}")
            self.btn_update_now.setText(badge_text)
            self.btn_update_now.setVisible(True)
            avail_msg = t.get("update_available", "").format(version=version)
            if avail_msg:
                self.lbl_status_msg.setText(avail_msg)
        else:
            self.btn_settings.setText(base_menu_text)
            self.btn_update_now.setText("")
            self.btn_update_now.setVisible(False)

    def start_background_update_check(self, force: bool = False, fetcher=None) -> bool:
        if not self._update_settings.get("update_check_enabled", True) and not force:
            return False
        if self.job_runner.is_running("startup-update-check"):
            return False

        settings_snapshot = dict(self._update_settings)
        if force:
            settings_snapshot["update_check_enabled"] = True
            settings_snapshot["last_update_check"] = ""
        active_fetcher = fetcher or fetch_latest_release

        def worker(_report):
            release = check_for_update(
                __version__,
                settings_snapshot,
                fetcher=active_fetcher,
            )
            return release, settings_snapshot.get("last_update_check")

        return self.job_runner.start(
            "startup-update-check",
            worker,
            JobCallbacks(
                on_progress=lambda _pct, _detail: None,
                on_success=self._on_startup_update_result,
                on_error=lambda _exc: None,
                on_finished=lambda: None,
            ),
        )

    def _on_startup_update_result(self, outcome) -> None:
        release, last_checked = outcome
        if last_checked:
            self._update_settings["last_update_check"] = last_checked
            try:
                save_settings(self._update_settings)
            except OSError:
                pass
        if release is not None:
            self._available_release = release
            self._refresh_update_controls()

    def _on_toggle_auto_update(self, checked: bool) -> None:
        self._update_settings["update_check_enabled"] = bool(checked)
        try:
            save_settings(self._update_settings)
        except OSError:
            pass
        if checked and self._available_release is None:
            self.start_background_update_check()

    def _open_update_dialog(self, release: ReleaseInfo) -> None:
        from src.qt.widgets.update_dialog import UpdateDialog

        dlg = UpdateDialog(
            release_info=release,
            current_version=__version__,
            parent=self,
            language_code=self.language_code,
        )
        dlg.exec()

    def _on_open_available_update(self) -> None:
        if self._available_release is not None:
            self._open_update_dialog(self._available_release)

    def _on_check_update(self) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        from src.qt.dialogs import error_dialog, info_dialog

        t = _UI_TEXT.get(self.language_code, _UI_TEXT["ko"])
        if self._available_release is not None:
            latest = version_key(self._available_release.version)
            current = version_key(__version__)
            if latest and current and latest > current:
                self._open_update_dialog(self._available_release)
                return

        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            rel = fetch_latest_release(timeout=5)
            QGuiApplication.restoreOverrideCursor()
            if rel:
                latest = version_key(rel.version)
                current = version_key(__version__)
                if latest and current and latest > current:
                    self._available_release = rel
                    self._refresh_update_controls()
                    self._open_update_dialog(rel)
                    return
            info_dialog(
                self,
                t.get("dlg_update_title", "업데이트 확인"),
                t.get("dlg_update_latest", "").format(current=__version__),
            )
        except Exception as e:
            QGuiApplication.restoreOverrideCursor()
            error_dialog(
                self,
                t.get("dlg_update_err_title", "업데이트 확인 실패"),
                t.get("dlg_update_err_body", "").format(error=e),
            )

    def _on_visit_repo(self) -> None:
        webbrowser.open("https://github.com/KwangBeomPark/04_DataRefinery")

    def _on_about(self) -> None:
        t = _UI_TEXT.get(self.language_code, _UI_TEXT["ko"])
        info_dialog(
            self,
            t.get("dlg_about_title", "Data Refinery 정보"),
            t.get("dlg_about_body", "").format(version=__version__),
        )

