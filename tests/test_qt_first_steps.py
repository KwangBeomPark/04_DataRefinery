"""First-use path: start screen, example, and the buttons that lead to the next screen."""

import csv
import os
import re
import shutil
import tempfile
import time
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPushButton

from src.app_paths import dataset_storage_directory
from src.mart import MartEngine, WorkspaceStore
from src.mart.customer_report import ReportPreview, preview_report, report_options, save_dataset
from src.mart.practice import COLUMNS, create_practice, example_rows, first_total
from src.mart.recipes import MartRecipe
from src.mart.team_share import prepare_share_batch
from src.qt.app import create_or_get_app
from src.qt.main_window import MainWindow
from src.qt.widgets.new_database_page import GRAIN, REVIEW, SOURCE
from src.qt.widgets.practice_dialog import PracticeDialog
from src.qt.widgets.update_dialog import UpdateDialog
from src.update_checker import ReleaseInfo

HANGUL = re.compile('[가-힣]')


class FirstStepsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_or_get_app()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        # Built separately: copies of one database would share its ID and its prepared files.
        cls.built = []
        for name in ('one', 'two'):
            (Path(folder.name) / name).mkdir()
            cls.built.append(create_practice(Path(folder.name) / name, 'Sales', preflight=lambda *_: {'allowed': True}))

    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        environment = patch.dict(os.environ, {'LOCALAPPDATA': str(self.root), 'APPDATA': str(self.root / 'Roaming')})
        environment.start()
        self.addCleanup(environment.stop)
        self.registry = dataset_storage_directory() / 'mart_workspaces'

    def add_databases(self, *names):
        self.registry.mkdir(parents=True, exist_ok=True)
        paths = []
        for name in names:
            shutil.copytree(self.built[len(paths)].workspace, self.registry / name)
            paths.append((self.registry / name).resolve())
        return paths

    def wait(self, busy, seconds=30):
        deadline = time.monotonic() + seconds
        while busy() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(busy())

    def open_window(self):
        window = MainWindow()

        def dispose():
            self.wait(lambda: any(page.busy for page in (
                window.monthly_load, window.dimension_mapping, window.customer_report, window.team_share)))
            window.close()

        self.addCleanup(dispose)
        return window

    def primary(self, widget):
        return [button for button in widget.findChildren(QPushButton)
                if not button.isHidden() and button.property('primary') == 'true']

    def test_newcomer_sees_the_example_first(self):
        window = self.open_window()
        start = window.start_page
        self.assertIs(window.pages.currentWidget(), start)
        self.assertEqual(window.work_button.text(), '시작 화면')
        self.assertEqual(self.primary(start), [start.example])
        self.assertTrue(start.month.isHidden())
        self.assertTrue(start.draft.isHidden())
        for language in ('en', 'pl'):
            window.apply_language(language)
            for widget in (*start.findChildren(QLabel), *start.findChildren(QPushButton)):
                self.assertIsNone(HANGUL.search(widget.text()), widget.text())

    def test_saved_databases_are_offered_from_the_start_screen(self):
        older, newer = self.add_databases('B-older', 'A-newer')
        os.utime(older / 'mart.duckdb', (1_000_000_000, 1_000_000_000))
        window = self.open_window()
        start = window.start_page
        self.assertEqual(self.primary(start), [start.month])
        self.assertEqual(start.databases.currentData(), newer)
        start.databases.setCurrentIndex(start.databases.findText('B-older'))
        start.month.click()
        self.assertIs(window.pages.currentWidget(), window.monthly_load)
        self.assertEqual(window.monthly_load.databases.currentData(), older)
        window.home_action.trigger()
        self.assertEqual(start.databases.currentData(), older)
        start.report.click()
        report = window.customer_report
        self.assertIs(window.pages.currentWidget(), report)
        self.wait(lambda: report.busy)
        self.assertEqual(report.databases.currentData(), older)
        self.assertEqual(report.result.workspace, older)
        self.assertGreater(report.table.model().rowCount(), 0)

    def test_every_screen_without_a_database_leads_to_the_first_csv(self):
        window = self.open_window()
        for index, page in ((1, window.monthly_load), (2, window.dimension_mapping),
                            (3, window.customer_report), (4, window.team_share)):
            with self.subTest(page=type(page).__name__):
                window.work_actions[index].trigger()
                self.assertIs(page.stack.currentWidget(), page.empty_state)
                self.assertTrue(page.empty_state.message.text())
                with patch('src.qt.widgets.new_database_page.choose_file_dialog', return_value='') as choose:
                    page.empty_state.button.click()
                choose.assert_called_once()
                self.assertIs(window.pages.currentWidget(), window.new_database)

    def test_folder_read_failure_is_not_shown_as_an_empty_list(self):
        window = self.open_window()
        for index, page in ((1, window.monthly_load), (2, window.dimension_mapping),
                            (3, window.customer_report), (4, window.team_share)):
            with self.subTest(page=type(page).__name__):
                with patch(f'{type(page).__module__}.saved_workspaces', side_effect=OSError('synthetic')):
                    window.work_actions[index].trigger()
                self.assertIsNot(page.stack.currentWidget(), page.empty_state)
                self.assertTrue(page.status.text())
        with patch('src.qt.widgets.start_page.saved_workspaces', side_effect=OSError('synthetic')):
            window.home_action.trigger()
        self.assertIn('synthetic', window.start_page.status.text())

    def test_busy_page_refuses_another_database_without_moving(self):
        first, second = self.add_databases('First', 'Second')
        window = self.open_window()
        for show, page in ((window._show_report, window.customer_report), (window._show_monthly_load, window.monthly_load),
                           (window._show_team_share, window.team_share)):
            with self.subTest(page=type(page).__name__):
                window.home_action.trigger()
                page.busy = True
                with patch('src.qt.main_window.info_dialog') as notice:
                    show(second)
                page.busy = False
                notice.assert_called_once()
                self.assertIs(window.pages.currentWidget(), window.start_page)

    def test_failed_list_read_does_not_leave_the_previous_database_open(self):
        first, second = self.add_databases('First', 'Second')
        window = self.open_window()
        for show, page in ((window._show_report, window.customer_report), (window._show_monthly_load, window.monthly_load),
                           (window._show_team_share, window.team_share)):
            with self.subTest(page=type(page).__name__):
                show(first)
                self.wait(lambda: page.busy)
                with patch(f'{type(page).__module__}.saved_workspaces', side_effect=OSError('synthetic')):
                    show(second)
                self.assertIsNone(page.databases.currentData())
                self.assertIn(page.t('error') if page is window.customer_report else 'synthetic', page.status.text())
        mapping = window.dimension_mapping
        window._show_dimension_mapping(first, 'Customer')
        self.wait(lambda: mapping.busy)
        with patch('src.qt.widgets.dimension_mapping_page.saved_workspaces', side_effect=OSError('synthetic')):
            window._show_dimension_mapping(second, 'Customer')
        self.assertIsNone(mapping.databases.currentData())
        self.assertIn('synthetic', mapping.status.text())
        self.assertFalse(window.customer_report.save_button.isEnabled())

    def test_report_result_survives_a_visit_elsewhere_until_the_database_changes(self):
        path, = self.add_databases('Only')
        window = self.open_window()
        report = window.customer_report
        window._show_report(path)
        self.wait(lambda: report.busy)
        report.start.setCurrentIndex(1)
        report._preview()
        self.wait(lambda: report.busy)
        shown = report.result
        window.home_action.trigger()
        window.work_actions[3].trigger()
        self.assertFalse(report.busy)
        self.assertIs(report.result, shown)
        self.assertEqual(report.start.currentIndex(), 1)
        self.assertEqual(report._status[0], 'verified')
        save_dataset(MartEngine(WorkspaceStore(path)), MartRecipe('Added elsewhere', group_by=('Month',), columns=('Month', 'Net Sales')))
        window.work_actions[3].trigger()
        self.wait(lambda: report.busy)
        self.assertIsNone(report.result)
        self.assertGreaterEqual(report.datasets.findText('Added elsewhere'), 0)
        report._preview()
        self.wait(lambda: report.busy)
        self.assertIsNotNone(report.result)
        report.refresh.click()
        self.wait(lambda: report.busy)
        self.assertIsNone(report.result)

    def test_publication_result_survives_a_visit_and_follows_the_language(self):
        path, = self.add_databases('Only')
        engine = MartEngine(WorkspaceStore(path), preflight=lambda *_: {'allowed': True})
        options = report_options(engine)
        prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[-1])
        shared = self.root / 'shared'
        shared.mkdir()
        window = self.open_window()
        share = window.team_share
        window.work_actions[4].trigger()
        self.assertEqual(self.primary(share.stack.widget(0)), [share.publish])
        self.assertIn('공유 폴더를 선택', share.hint.text())
        share.folder.setText(str(shared))
        self.assertTrue(share.hint.isHidden())
        for index in range(share.items.count()):
            share.items.item(index).setCheckState(Qt.CheckState.Unchecked)
        self.assertIn('파일을 체크', share.hint.text())
        for index in range(share.items.count()):
            share.items.item(index).setCheckState(Qt.CheckState.Checked)
        self.assertRegex(share.batches.currentText(), r'2026-01 ~ 2026-02 · \d{4}-\d\d-\d\d \d\d:\d\d 준비 · 파일 \d개$')
        window.home_action.trigger()
        window.work_actions[4].trigger()
        self.assertEqual(share.folder.text(), str(shared))
        with patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=True) as confirm:
            share.publish.click()
            self.wait(lambda: share.busy)
        question = confirm.call_args.args[2]
        for text in ('2026-01 ~ 2026-02', str(shared), options.datasets[0].filename, '백업한 뒤 갱신'):
            self.assertIn(text, question)
        self.assertTrue(share.hint.isHidden())
        self.assertTrue(share.mail.isEnabled(), share.status.text())
        share.folder.clear()
        self.assertTrue(share.hint.isHidden())
        share.items.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertIn('공유 폴더를 선택', share.hint.text())
        share.items.item(0).setCheckState(Qt.CheckState.Unchecked)
        share.folder.setText(str(shared))
        self.assertEqual(share.result[0], str(shared))
        window.home_action.trigger()
        window.work_actions[4].trigger()
        self.assertTrue(share.mail.isEnabled())
        self.assertEqual(share._selected(), [])
        for language in ('en', 'pl'):
            window.apply_language(language)
            self.assertTrue(share.status.text())
            for text in (share.status.text(), share.items.item(0).text()):
                self.assertIsNone(HANGUL.search(text), text)
        prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[0])
        window.work_actions[4].trigger()
        self.assertEqual(share.batches.count(), 2)
        self.assertFalse(share.mail.isEnabled())

    def test_publication_error_stays_after_a_visit(self):
        path, = self.add_databases('Only')
        engine = MartEngine(WorkspaceStore(path), preflight=lambda *_: {'allowed': True})
        options = report_options(engine)
        prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[-1])
        window = self.open_window()
        share = window.team_share
        window.work_actions[4].trigger()
        share.folder.setText(str(self.root))
        with (patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=True),
              patch('src.qt.widgets.team_share_page.publish_shared', side_effect=OSError('synthetic locked'))):
            share.publish.click()
            self.wait(lambda: share.busy)
        self.assertIn('synthetic locked', share.status.text())
        window.home_action.trigger()
        window.work_actions[4].trigger()
        self.assertIn('synthetic locked', share.status.text())

    def test_monthly_error_clears_when_the_list_can_be_read_again(self):
        self.add_databases('Only')
        window = self.open_window()
        page = window.monthly_load
        window.work_actions[1].trigger()
        with patch('src.qt.widgets.monthly_load_page.saved_workspaces', side_effect=OSError('synthetic')):
            window.work_actions[1].trigger()
        self.assertIn('synthetic', page.status.text())
        window.work_actions[1].trigger()
        self.assertEqual(page.status.text(), '')

    def test_closing_asks_only_when_a_design_would_be_lost(self):
        source = self.root / 'source.csv'
        shutil.copyfile(self.built[0].registry.parent / 'example.csv', source)
        window = self.open_window()
        page = window.new_database
        page.open_source(source)
        self.wait(lambda: page.busy)
        self.assertFalse(page.has_unsaved_design())
        name = page.name.text()
        page.name.setText('Renamed')
        self.assertTrue(page.has_unsaved_design())
        page.name.setText(name)
        self.assertFalse(page.has_unsaved_design())
        page.next.click()
        page.suggest_purposes.click()
        self.assertTrue(page.has_unsaved_design())
        window.home_action.trigger()
        window.show()
        with patch('src.qt.main_window.confirm_dialog', return_value=False) as ask:
            self.assertFalse(window.close())
        ask.assert_called_once()
        self.assertIs(window.pages.currentWidget(), page)
        page.save.click()
        self.assertFalse(page.has_unsaved_design())
        page.clear_checks.click()
        with patch('src.qt.main_window.confirm_dialog') as ask:
            self.assertTrue(window.close())
        ask.assert_not_called()

    def test_ticked_but_unconfirmed_columns_count_as_unsaved(self):
        source = self.root / 'source.csv'
        shutil.copyfile(self.built[0].registry.parent / 'example.csv', source)
        window = self.open_window()
        page = window.new_database
        page.open_source(source)
        self.wait(lambda: page.busy)
        self.assertFalse(page.has_unsaved_design())
        page.step = GRAIN
        page._checked_grain = set(page.columns[:1])
        self.assertTrue(page.has_unsaved_design())
        page.step, page._checked_grain = SOURCE, set()
        self.assertFalse(page.has_unsaved_design())

    def test_update_is_not_blocked_when_database_screens_are_unavailable(self):
        window = self.open_window()
        with patch.object(window, 'new_database', None), patch.object(window, 'database_view', None):
            self.assertTrue(window.confirm_close())

    def test_window_closes_when_duckdb_cannot_be_loaded(self):
        with patch('src.qt.main_window.duckdb_import_error', return_value=ImportError('synthetic')), patch('src.qt.main_window.record_error'):
            window = MainWindow()
        self.assertIsNone(window.new_database)
        window.show()
        self.assertTrue(window.close())

    def test_report_result_survives_after_saving_a_dataset_here(self):
        path, = self.add_databases('Only')
        window = self.open_window()
        report = window.customer_report
        window._show_report(path)
        self.wait(lambda: report.busy)

        def accept(dialog):
            dialog.findChild(QDialogButtonBox).accepted.emit()
            return dialog.result()

        with patch('src.qt.widgets.customer_report_page.QDialog.exec', accept):
            report._edit_dataset(duplicate=True)
            self.wait(lambda: report.busy)
        self.assertEqual(report._status[0], 'dataset_saved', report.status.toolTip())
        report._preview()
        self.wait(lambda: report.busy)
        shown = report.result
        self.assertIsNotNone(shown)
        window.home_action.trigger()
        window.work_actions[3].trigger()
        self.assertFalse(report.busy)
        self.assertIs(report.result, shown)
        # Settings added elsewhere must not be hidden by a later save here.
        save_dataset(MartEngine(WorkspaceStore(path)), MartRecipe('Added elsewhere', group_by=('Month',), columns=('Month', 'Net Sales')))
        with patch('src.qt.widgets.customer_report_page.QDialog.exec', accept):
            report._edit_dataset(duplicate=True)
            self.wait(lambda: report.busy)
        window.work_actions[3].trigger()
        self.wait(lambda: report.busy)
        self.assertGreaterEqual(report.datasets.findText('Added elsewhere'), 0)

    def test_monthly_message_after_a_recovered_list_is_kept(self):
        self.add_databases('Only')
        window = self.open_window()
        page = window.monthly_load
        window.work_actions[1].trigger()
        with patch('src.qt.widgets.monthly_load_page.saved_workspaces', side_effect=OSError('synthetic')):
            window.work_actions[1].trigger()
        page._set_status('pending', detail='synthetic', month='2026-01', rows=1)
        kept = page.status.text()
        window.work_actions[1].trigger()
        self.assertEqual(page.status.text(), kept)

    def test_unreadable_draft_after_a_finished_load_is_not_a_failed_load(self):
        source = self.root / 'source.csv'
        shutil.copyfile(self.built[0].registry.parent / 'example.csv', source)
        window = self.open_window()
        page = window.new_database
        page.open_source(source)
        self.wait(lambda: page.busy)
        page.save.click()
        source.unlink()
        page.step, page.result = REVIEW, object()
        with patch('src.qt.widgets.new_database_page.confirm_dialog', return_value=True):
            page.restore_draft()
            self.wait(lambda: page.busy)
        self.assertIsNone(page._review_issue)
        self.assertEqual(page.step, SOURCE)

    def test_updater_asks_before_starting_the_installer(self):
        window = self.open_window()
        dialog = UpdateDialog(release_info=ReleaseInfo(version='99.0.0', url='https://example.invalid', notes=''), current_version='1.0.0', parent=window)
        self.addCleanup(dialog.close)
        with (patch.object(window.new_database, 'has_unsaved_design', return_value=True),
              patch('src.qt.widgets.update_dialog.verify_installer_signature'),
              patch('src.qt.widgets.update_dialog.confirm_dialog', return_value=True),
              patch('src.qt.widgets.update_dialog.QApplication.quit'),
              patch('src.qt.widgets.update_dialog.subprocess.Popen') as launch):
            with patch('src.qt.main_window.confirm_dialog', return_value=False):
                dialog._execute_installer(self.root / 'setup.exe')
            launch.assert_not_called()
            dialog.chk_auto_install.setChecked(False)
            dialog.show()
            window.monthly_load.busy = True
            with (patch('src.qt.main_window.info_dialog') as notice,
                  patch('src.qt.widgets.update_dialog.confirm_dialog') as install):
                dialog._execute_installer(self.root / 'setup.exe')
            install.assert_not_called()
            self.assertFalse(dialog.isVisible())
            window.monthly_load.busy = False
            notice.assert_called_once()
            launch.assert_not_called()
            with patch('src.qt.main_window.confirm_dialog', return_value=True) as ask:
                dialog._execute_installer(self.root / 'setup.exe')
                launch.assert_called_once()
                window.show()
                self.assertTrue(window.close())
            ask.assert_called_once()

    def test_missing_database_is_never_replaced_by_another(self):
        self.add_databases('Other')
        gone = self.registry.resolve() / 'Gone'
        window = self.open_window()
        for show, page in ((window._show_report, window.customer_report), (window._show_monthly_load, window.monthly_load),
                           (window._show_team_share, window.team_share)):
            with self.subTest(page=type(page).__name__):
                show(gone)
                self.assertFalse(page.busy)
                self.assertIsNone(page.databases.currentData())
                self.assertEqual(page.status.text(), page.t('missing_database'))
        window._show_dimension_mapping(gone, 'Customer')
        self.assertEqual(window.dimension_mapping.status.text(), window.dimension_mapping.t('missing_database'))
        window.apply_language('en')
        self.assertEqual(window.team_share.status.text(), window.team_share.t('missing_database'))

    def test_menu_visit_does_not_run_a_preview(self):
        self.add_databases('Only')
        window = self.open_window()
        window.work_actions[3].trigger()
        report = window.customer_report
        self.wait(lambda: report.busy)
        self.assertIsNone(report.result)
        self.assertEqual(report._status[0], 'ready')

    def test_prepared_report_leads_to_sharing_and_back(self):
        other, target = self.add_databases('A-other', 'B-target')
        window = self.open_window()
        report, share = window.customer_report, window.team_share
        window._show_report(target)
        self.wait(lambda: report.busy)
        self.assertTrue(report.share_button.isHidden())
        with patch('src.qt.widgets.customer_report_page.QDialog.exec', return_value=QDialog.DialogCode.Accepted):
            report.prepare_button.click()
            self.wait(lambda: report.busy)
        self.assertEqual(report._status[0], 'prepared', report.status.toolTip())
        self.assertFalse(report.share_button.isHidden())
        report.share_button.click()
        self.assertIs(window.pages.currentWidget(), share)
        self.assertEqual(share.databases.currentData(), target)
        self.assertEqual(share.batches.count(), 1)
        prepared = share.batches.currentData()[0]
        engine = MartEngine(WorkspaceStore(target), preflight=lambda *_: {'allowed': True})
        options = report_options(engine)
        later = '99991231_235959_00000000'
        with patch('src.mart.team_share.uuid4') as token, patch('src.mart.team_share.datetime') as clock:
            token.return_value.hex, clock.now.return_value.strftime.return_value = '00000000', '99991231_235959'
            prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[0])
        report.share_button.click()
        self.assertEqual(share.batches.count(), 2)
        self.assertEqual(share.batches.itemData(0)[0], later)
        self.assertEqual(share.batches.currentData()[0], prepared)
        share.open_existing(preferred=target, batch='20200101_000000_ffffffff')
        self.assertIsNone(share.batches.currentData())
        self.assertFalse(share.publish.isEnabled())
        self.assertTrue(share.hint.isHidden())
        with patch('src.qt.widgets.team_share_page.share_batches', side_effect=OSError('synthetic staging error')):
            share.open_existing(preferred=target)
        window.apply_language('en')
        self.assertEqual(share.status.text(), 'synthetic staging error')
        share.open_existing(preferred=target)
        self.assertTrue(share.report.isHidden())
        share.databases.setCurrentIndex(share.databases.findText('A-other'))
        self.assertFalse(share.report.isHidden())
        share.report.click()
        self.wait(lambda: report.busy)
        self.assertEqual(report.result.workspace, other)

    def test_failed_preparation_does_not_offer_sharing(self):
        path, = self.add_databases('Only')
        window = self.open_window()
        report = window.customer_report
        window._show_report(path)
        self.wait(lambda: report.busy)
        with (patch('src.qt.widgets.customer_report_page.QDialog.exec', return_value=QDialog.DialogCode.Accepted),
              patch('src.mart.customer_report._save_csv', side_effect=ValueError(
                  'The report has no rows or its totals or keys failed validation.')),
              patch.object(report, '_show_table') as shown):
            report.prepare_button.click()
            self.wait(lambda: report.busy)
        self.assertIn('준비된 파일이 없습니다', report.status.text())
        self.assertNotIn('팀에 공유', report.status.text())
        self.assertTrue(report.share_button.isHidden())
        self.assertIn('자료가 없거나', shown.call_args.args[2][0][2])
        window.work_actions[4].trigger()
        share = window.team_share
        self.assertIn('파일 0개 · 준비 실패 1개', share.batches.currentText())
        self.assertIn('자료가 없거나', share.items.item(0).text())
        self.assertTrue(share.hint.isHidden())

    def test_example_uses_its_own_folder_and_deletes_it(self):
        window = self.open_window()
        before = sorted(path.relative_to(self.root) for path in self.root.rglob('*'))
        for language in ('ko', 'en', 'pl'):
            with self.subTest(language=language):
                dialog = PracticeDialog(language, window)
                self.wait(lambda: dialog.practice is None or dialog.busy)
                folder = Path(dialog._folder.name)
                report = dialog.report
                self.assertTrue(report.databases.currentData().is_relative_to(folder.resolve()))
                self.assertIsNotNone(report.result, report.status.toolTip())
                self.assertEqual(report.result.dataset.id, dialog.practice.dataset.id)
                self.assertTrue(report.result.matches)
                self.assertTrue(report.prepare_button.isHidden())
                self.assertTrue(report.share_button.isHidden())
                if language != 'ko':
                    for widget in (*dialog.findChildren(QLabel), *dialog.findChildren(QPushButton)):
                        if not widget.isHidden():
                            self.assertIsNone(HANGUL.search(widget.text()), widget.text())
                dialog.end.click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
                self.assertFalse(folder.exists())
        self.assertEqual(sorted(path.relative_to(self.root) for path in self.root.rglob('*')), before)

    def test_example_closed_while_building_still_cleans_up(self):
        dialog = PracticeDialog('ko')
        folder = Path(dialog._folder.name)
        finished = []
        dialog.finished.connect(finished.append)
        dialog.show()
        self.assertTrue(dialog.busy)
        dialog.close()
        dialog.close()
        self.assertTrue(folder.exists())
        self.wait(lambda: not finished)
        self.assertFalse(folder.exists())
        self.assertEqual(len(finished), 1)
        self.assertIsNone(dialog.report)

    def test_example_failure_is_reported_and_closable(self):
        with patch('src.qt.widgets.practice_dialog.create_practice', side_effect=OSError('synthetic disk error')):
            dialog = PracticeDialog('ko')
            self.wait(lambda: dialog.busy)
        self.assertIn('synthetic disk error', dialog.status.text())
        dialog.end.click()
        self.assertFalse(Path(dialog._folder.name).exists())

    def test_example_continues_with_the_users_own_csv(self):
        window = self.open_window()
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                window.home_action.trigger()
                with (patch('src.qt.widgets.practice_dialog.PracticeDialog') as dialog,
                      patch('src.qt.widgets.new_database_page.choose_file_dialog', return_value='') as choose):
                    dialog.return_value.exec.return_value = (
                        QDialog.DialogCode.Accepted if accepted else QDialog.DialogCode.Rejected)
                    window.start_page.example.click()
                self.assertEqual(choose.called, accepted)
                self.assertIs(window.pages.currentWidget(), window.new_database if accepted else window.start_page)

    def test_example_sentence_matches_the_first_report_row(self):
        rows = example_rows()
        month, customer, matching, values, total = first_total(rows)
        engine = MartEngine(WorkspaceStore(self.built[0].workspace), preflight=lambda *_: {'allowed': True})
        options = report_options(engine)
        report = preview_report(engine, options.periods[0], options.periods[-1], self.built[0].dataset)
        self.assertEqual(report.rows[0][:3], (month, customer, total))
        self.assertEqual(sum(values), total)
        self.assertEqual(len(matching), len(values))
        net = sum(Decimal(row[COLUMNS.index('Net Sales')]) for row in rows)
        self.assertEqual(sum(row[2] for row in report.rows), net)
        with (self.built[0].registry.parent / 'example.csv').open(encoding='utf-8-sig', newline='') as source:
            self.assertEqual(tuple(map(tuple, csv.reader(source))), (COLUMNS, *rows))

    def test_long_file_lists_are_shortened_in_the_publish_question(self):
        path, = self.add_databases('Only')
        engine = MartEngine(WorkspaceStore(path), preflight=lambda *_: {'allowed': True})
        for index in range(10):
            save_dataset(engine, MartRecipe(f'Report {index}', group_by=('Month',), columns=('Month', 'Net Sales')))
        options = report_options(engine)
        prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[-1])
        window = self.open_window()
        share = window.team_share
        window.work_actions[4].trigger()
        share.folder.setText(str(self.root))
        with patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=False) as confirm:
            share.publish.click()
            self.wait(lambda: share.busy)
        question = confirm.call_args.args[2]
        self.assertEqual(question.count('.csv'), 8)
        self.assertNotIn('열 구성', question)
        self.assertIn(f'외 {len(options.datasets) - 8}개', question)
        self.assertIn(f'파일 {len(options.datasets)}개를 배포할까요', question)

    def test_publishing_warns_when_the_shared_columns_would_change(self):
        path, = self.add_databases('Only')
        engine = MartEngine(WorkspaceStore(path), preflight=lambda *_: {'allowed': True})
        options = report_options(engine)
        prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[-1])
        name = options.datasets[0].filename
        shared = self.root / 'shared'
        shared.mkdir()
        window = self.open_window()
        share = window.team_share
        window.work_actions[4].trigger()
        share.folder.setText(str(shared))
        columns = options.datasets[0].recipe.columns
        for header, warned in ((columns, False), (columns[:-1], True)):
            with self.subTest(header=header):
                (shared / name).write_text(','.join(header) + '\nold\n', encoding='utf-8-sig')
                with patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=False) as confirm:
                    share.publish.click()
                    self.wait(lambda: share.busy)
                self.assertEqual('열 구성이 다릅니다' in confirm.call_args.args[2], warned)
                self.assertIn('old', (shared / name).read_text(encoding='utf-8-sig'))
                self.assertTrue(share.publish.isEnabled())
        (shared / name).write_bytes(','.join(columns).encode('utf-16'))
        with patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=False) as confirm:
            share.publish.click()
            self.wait(lambda: share.busy)
        self.assertIn('열 구성이 다릅니다', confirm.call_args.args[2])

    def test_a_report_names_the_columns_that_block_saving(self):
        path, = self.add_databases('Only')
        window = self.open_window()
        report = window.customer_report
        window.work_actions[3].trigger()
        self.wait(lambda: report.busy)
        dataset = report.datasets.currentData()
        for blanks, output, expected in (((0, 2), 1, '빈칸이 있는 열 · Material Cost.'),
                                         ((2, 2), 1, 'Net Sales, Material Cost. 빈칸이 없는 기간'),
                                         ((0, 2), 5, '합계가 다르거나 숫자 열에 빈칸')):
            checks = tuple((name, 1, output, blank) for name, blank in zip(('Net Sales', 'Material Cost'), blanks))
            result = ReportPreview(path, ('x', 1), dataset, '2026-01', '2026-01', 1, 0, (('2026-01', 1),), checks)
            with patch('src.qt.widgets.customer_report_page.preview_report', return_value=result):
                report._preview()
                self.wait(lambda: report.busy)
            self.assertIn(expected, report.status.text())
            self.assertFalse(report.save_button.isEnabled())

    def test_missing_shared_folder_is_explained_in_the_screen_language(self):
        path, = self.add_databases('Only')
        engine = MartEngine(WorkspaceStore(path), preflight=lambda *_: {'allowed': True})
        options = report_options(engine)
        prepare_share_batch(engine, options.datasets, options.periods[0], options.periods[-1])
        window = self.open_window()
        share = window.team_share
        window.work_actions[4].trigger()
        for folder, expected in ((self.root / 'gone', '찾지 못했습니다'), ('relative', '올바르지 않습니다'),
                                 (self.registry, '앱이 DB를 보관하는 곳')):
            with self.subTest(folder=folder):
                share.folder.setText(str(folder))
                with patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=True):
                    share.publish.click()
                    self.wait(lambda: share.busy)
                self.assertIn(expected, share.status.text())
        window.apply_language('en')
        self.assertIsNone(HANGUL.search(share.status.text()), share.status.text())

    def test_report_highlights_one_next_step_and_stops_before_an_existing_file(self):
        path, = self.add_databases('Only')
        window = self.open_window()
        report = window.customer_report
        window.work_actions[3].trigger()
        self.wait(lambda: report.busy)
        self.assertEqual(self.primary(report.stack.widget(0)), [report.preview_button])
        report._preview()
        self.wait(lambda: report.busy)
        self.assertEqual(self.primary(report.stack.widget(0)), [])
        existing = self.root / 'kept.csv'
        existing.write_text('keep', encoding='utf-8')
        with (patch('src.qt.widgets.customer_report_page.QFileDialog.getSaveFileName', return_value=(str(existing), '')),
              patch('src.qt.widgets.customer_report_page.save_report_csv') as save):
            report.save_button.click()
        self.assertFalse(report.busy)
        save.assert_not_called()
        self.assertEqual(report._status[0], 'exists')
        self.assertEqual(existing.read_text(encoding='utf-8'), 'keep')
        # Result and error windows open before the job is closed; the bar must not keep moving behind them.
        def fail(_engine):
            raise ValueError('synthetic')

        for task, handlers in ((lambda _engine: 1, {}), (fail, {'failure': report._excel_error})):
            seen = []

            def window(*_):
                report._set_status('error')
                seen.append(report.busy_bar.isHidden())

            with patch('src.qt.widgets.customer_report_page.info_dialog', side_effect=window):
                report._run(task, window, **handlers)
                self.assertFalse(report.busy_bar.isHidden())
                self.wait(lambda: report.busy)
            self.assertEqual(seen, [True])
        report._set_status('prepared', saved=1, failed=0)
        self.assertEqual(self.primary(report.stack.widget(0)), [report.share_button])

    def test_months_and_names_stay_readable_in_selection_boxes(self):
        path, = self.add_databases('Only')
        window = self.open_window()
        window.show()
        report = window.customer_report
        window.work_actions[3].trigger()
        self.wait(lambda: report.busy)
        self.app.processEvents()
        for combo in (report.start, report.end, report.databases):
            needed = combo.fontMetrics().horizontalAdvance(combo.currentText())
            # Text margins and the arrow take 44 px of the box.
            self.assertGreaterEqual(combo.width(), needed + 40, combo.currentText())

    def test_shaded_example_rows_are_also_marked_in_words(self):
        dialog = PracticeDialog('ko')
        self.wait(lambda: dialog.practice is None or dialog.busy)
        matching = first_total(example_rows())[2]
        labels = [dialog.source.verticalHeaderItem(row).text() for row in range(dialog.source.rowCount())]
        self.assertEqual([index for index, text in enumerate(labels) if '첫 합계에 포함' in text], list(matching))
        dialog.end.click()

    def test_export_name_is_suggested_without_forbidden_characters(self):
        self.add_databases('Only')
        window = self.open_window()
        page = window.dimension_mapping
        window.work_actions[2].trigger()
        self.wait(lambda: page.busy)
        with (patch('src.qt.widgets.dimension_mapping_page.QFileDialog.getSaveFileName', return_value=('', '')) as ask,
              patch.object(page.dimension, 'currentData', return_value='Ship/To: A')):
            page._export()
        self.assertEqual(ask.call_args.args[2], 'Only_Ship_To_ A_분류.xlsx')

    def test_every_translated_error_still_exists_in_the_code(self):
        from src.qt.error_text import _MESSAGES

        code = ''.join(path.read_text(encoding='utf-8') for path in (Path(__file__).parents[1] / 'src' / 'mart').glob('*.py'))
        for message, translations in _MESSAGES.items():
            self.assertIn(message, code)
            self.assertEqual(len(translations), 3)
            self.assertIsNone(HANGUL.search(translations[1] + translations[2]))

    def test_small_text_and_disabled_buttons_meet_the_contrast_guideline(self):
        from src.qt.theme import PALETTE, get_application_stylesheet

        def luminance(color):
            values = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
            red, green, blue = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
            return 0.2126 * red + 0.7152 * green + 0.0722 * blue

        def contrast(first, second):
            light, dark = sorted((luminance(first), luminance(second)), reverse=True)
            return (light + 0.05) / (dark + 0.05)

        for background in ('surface', 'surface_alt', 'page_bg'):
            self.assertGreaterEqual(contrast(PALETTE['muted'], PALETTE[background]), 4.5, background)
        disabled = re.search(r'primary="true"\]:disabled \{\s*background-color: (#\w{6});.*?\n\s*color: (#\w{6});',
                             get_application_stylesheet(), re.S)
        self.assertGreaterEqual(contrast(*disabled.groups()), 4.5)


if __name__ == '__main__':
    unittest.main()
