"""Unit tests for PySide6 MainWindow."""

import os
import unittest

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from src.qt.app import create_or_get_app
from src.qt.main_window import MainWindow, __version__


class TestQtMainWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_or_get_app()

    def test_main_window_navigation(self):
        window = MainWindow()
        self.addCleanup(window.close)
        self.assertEqual(window.pages.count(), 9)
        self.assertIn(__version__, window.windowTitle())
        self.assertIs(window.pages.currentWidget(), window.start_page)
        window.work_actions[0].trigger()
        self.assertIs(window.pages.currentWidget(), window.new_database)
        self.assertEqual(window.work_button.text(), "1. 새 DB 만들기")
        self.assertEqual(len(window.work_actions), 6)
        self.assertTrue(all(action.text().startswith(f'{i}. ') for i, action in enumerate(window.work_actions[:5], 1)))
        self.assertNotIn("기존 DWH 작업공간", [action.text() for action in window.work_menu.actions()])
        self.assertTrue(window.work_actions[3].isEnabled())
        self.assertTrue(window.work_actions[4].isEnabled())
        window.work_actions[1].trigger()
        self.assertIs(window.pages.currentWidget(), window.monthly_load)
        self.assertEqual(window.work_button.text(), "2. 월 자료 추가")
        window.work_actions[2].trigger()
        self.assertIs(window.pages.currentWidget(), window.dimension_mapping)
        self.assertEqual(window.work_button.text(), "3. 대상별 분류 관리")
        window.work_actions[3].trigger()
        self.assertIs(window.pages.currentWidget(), window.customer_report)
        self.assertEqual(window.work_button.text(), "4. 보고서 뽑기")

        self.assertIs(window.tab_tools.tab_csv, window.tab_csv)
        self.assertIs(window.tab_tools.tab_promotion, window.tab_promotion)
        self.assertIs(window.tab_tools.tab_csv.job_runner, window.job_runner)
        self.assertIs(window.tab_tools.tab_promotion.job_runner, window.job_runner)

        window.new_database.name.setText("pilot")
        window.tools_actions[1].trigger()
        self.assertIs(window.pages.currentWidget(), window.tab_aggregator)
        window.tab_aggregator.edit_output_name.setText("tv_summary.csv")

        window.work_actions[5].trigger()
        window.apply_language("en")
        self.assertIs(window.pages.currentWidget(), window.tab_dataset)
        self.assertEqual(window.work_button.text(), "Existing dataset publisher")
        self.assertEqual(window.tools_actions[0].text(), "Repair CSV")
        window.tools_actions[0].trigger()
        self.assertIs(window.pages.currentWidget(), window.tab_tools)
        self.assertIs(window.tab_tools.sub_tab_widget.currentWidget(), window.tab_csv)
        window.tools_actions[2].trigger()
        self.assertIs(window.tab_tools.sub_tab_widget.currentWidget(), window.tab_promotion)
        window.apply_language("pl")
        self.assertEqual(window.tools_button.text(), "Narzędzia")
        self.assertEqual(window.work_actions[0].text(), "1. Utwórz bazę")
        window.tools_actions[1].trigger()
        self.assertEqual(window.tab_aggregator.edit_output_name.text(), "tv_summary.csv")
        window.work_actions[0].trigger()
        self.assertIs(window.pages.currentWidget(), window.new_database)
        self.assertEqual(window.new_database.name.text(), "pilot")

    def test_cli_version_flag(self):
        import io
        import sys
        from unittest.mock import patch
        from src.data_refinery import main

        stdout_buf = io.StringIO()
        with patch.object(sys, "argv", ["data_refinery", "--version"]):
            with patch("sys.stdout", stdout_buf):
                with self.assertRaises(SystemExit) as cm:
                    main()
                self.assertEqual(cm.exception.code, 0)
                self.assertIn(__version__, stdout_buf.getvalue())

    def test_full_localization_and_progressive_step_gating(self):
        import re
        from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QPushButton
        from src.qt.widgets.card import CardWidget

        hangul_re = re.compile(r"[가-힣]")
        window = MainWindow()

        # 1. Verify initial progressive step-gating (before selecting files)
        self.assertFalse(window.tab_csv.card_import.isEnabled())
        self.assertFalse(window.tab_csv.card_output.isEnabled())
        self.assertFalse(window.tab_csv.btn_process.isEnabled())

        self.assertFalse(window.tab_promotion.card_output.isEnabled())
        self.assertFalse(window.tab_promotion.btn_process.isEnabled())

        self.assertFalse(window.tab_aggregator.card_sources.isEnabled())
        self.assertFalse(window.tab_aggregator.card_rules.isEnabled())
        self.assertFalse(window.tab_aggregator.btn_preview.isEnabled())
        self.assertFalse(window.tab_aggregator.btn_run.isEnabled())

        # 2. Verify zero Hangul characters remain in English and Polish UI labels/buttons/placeholders
        for lang in ("en", "pl"):
            window.apply_language(lang)
            for action in window.menu_settings.actions():
                if action.text():
                    self.assertIsNone(hangul_re.search(action.text()), f"Menu action has Hangul in {lang}: {action.text()}")
            for action in window.tab_aggregator.menu_preset.actions():
                if action.text():
                    self.assertIsNone(hangul_re.search(action.text()), f"Preset action has Hangul in {lang}: {action.text()}")

            for tab_name, tab in (
                ("start", window.start_page),
                ("new", window.new_database),
                ("report", window.customer_report),
                ("share", window.team_share),
                ("csv", window.tab_csv),
                ("promo", window.tab_promotion),
                ("mapping", window.dimension_mapping),
                ("monthly", window.monthly_load),
                ("agg", window.tab_aggregator),
                ("ds", window.tab_dataset),
            ):
                widgets = []
                for cls in (QLabel, QPushButton, QCheckBox, QLineEdit, CardWidget):
                    widgets.extend(tab.findChildren(cls))
                for w in widgets:
                    if isinstance(w, CardWidget):
                        txt = w._title_label.text() if hasattr(w, "_title_label") and w._title_label else ""
                    elif isinstance(w, QLineEdit):
                        txt = w.placeholderText()
                    else:
                        txt = w.text()
                    self.assertIsNone(
                        hangul_re.search(txt),
                        f"[{lang}/{tab_name}] Widget {type(w).__name__} still contains Korean: {txt!r}",
                    )
                    if hasattr(w, "toolTip") and w.toolTip():
                        self.assertIsNone(
                            hangul_re.search(w.toolTip()),
                            f"[{lang}/{tab_name}] Widget {type(w).__name__} tooltip still contains Korean: {w.toolTip()!r}",
                        )

        window.close()

    def test_background_update_check_shows_one_click_banner_and_localizes(self):
        import re
        import tempfile
        import time
        from unittest.mock import patch

        from src.update_checker import ReleaseInfo

        hangul_re = re.compile(r"[가-힣]")
        newer = ReleaseInfo(
            version="99.0.0",
            url="https://github.com/KwangBeomPark/04_DataRefinery/releases/tag/v99.0.0",
            notes="- Auto update verification",
            asset_name="App04_DataRefinery_Setup_v99.0.0.exe",
            download_url="https://github.com/KwangBeomPark/04_DataRefinery/releases/download/v99.0.0/App04_DataRefinery_Setup_v99.0.0.exe",
            size=1024,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict("os.environ", {"LOCALAPPDATA": tmpdir}):
                window = MainWindow()
                self.assertTrue(window.btn_update_now.isHidden())

                started = window.start_background_update_check(force=True, fetcher=lambda: newer)
                self.assertTrue(started)

                deadline = time.monotonic() + 3.0
                while window.job_runner.is_running("startup-update-check") and time.monotonic() < deadline:
                    time.sleep(0.02)
                    self.app.processEvents()
                window.job_runner.poll()
                self.app.processEvents()

                self.assertEqual(window._available_release, newer)
                self.assertFalse(window.btn_update_now.isHidden())
                self.assertIn("v99.0.0", window.btn_update_now.text())
                self.assertIn("•", window.btn_settings.text())

                for lang in ("en", "pl"):
                    window.apply_language(lang)
                    for txt in (
                        window.btn_update_now.text(),
                        window.btn_settings.text(),
                        window.lbl_status_msg.text(),
                        window.act_auto_update.text(),
                    ):
                        self.assertIsNone(
                            hangul_re.search(txt),
                            f"Found Korean text in {lang}: {txt!r}",
                        )

                window.apply_language("ko")
                self.assertIn("v99.0.0", window.btn_update_now.text())
                window.close()


if __name__ == "__main__":
    unittest.main()

