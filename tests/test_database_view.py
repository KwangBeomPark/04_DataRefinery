"""Read and inspect a saved database through the actual browser and Qt entry point."""

import csv
import json
import os
import tempfile
import time
import unittest
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from src.mart.database_view import DatabaseView, PAGE_SIZE, saved_workspaces
from src.mart.engine import MartEngine
from src.mart.model import Dimension, MartModel, Measure
from src.mart.storage import WorkspaceStore
from src.qt.app import create_or_get_app


class DatabaseViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_or_get_app()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registry = self.root / 'Programs' / 'Data Refinery' / 'UserSetting' / 'datasets' / 'mart_workspaces'
        path = self.registry / 'Pilot'
        self.store = WorkspaceStore(path)
        self.store.create()
        source = self.root / 'sales.csv'
        measures = (Measure('invoice', 'amount', unit='USD'), *(Measure(f'm{i}', f'm{i}') for i in range(7)))
        model = MartModel('Pilot', 'sales', (Dimension('customer', ('customer',), ('name',)),),
                          measures, 'period', row_key_columns=('invoice',))
        with source.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            writer.writerow(['period', 'invoice', 'customer', 'name', *(m.column for m in measures)])
            for index in range(PAGE_SIZE + 1):
                writer.writerow(['2026-01', f'INV{index:03}', '001', 'Pilot Customer', '12.30', *(['0'] * 7)])
            writer.writerow(['2026-02', 'FEB001', '002', 'Other Customer', '25.00', *(['0'] * 7)])
        MartEngine(self.store, preflight=lambda *_: {'allowed': True}).load_all_scopes(
            model, [source], [source.name], complete=True,
        )
        self.browser = DatabaseView(path)

    def test_scoped_paging_search_and_actual_amounts_do_not_change_files(self):
        before = sha256(self.store.database.read_bytes()).digest()
        self.assertEqual(saved_workspaces(self.registry), [self.store.root])
        info = self.browser.overview()
        self.assertEqual(info['tables'], ['fact_sales', 'dim_customer'])
        self.assertTrue(any(kind == 'FOREIGN KEY' and target == 'dim_customer' for _, kind, _, target, _ in info['keys']))
        first = self.browser.page('fact_sales', period='2026-01')
        self.assertEqual((len(first['rows']), first['total']), (PAGE_SIZE, PAGE_SIZE + 1))
        self.assertEqual(first['columns'][:3], ('period', 'invoice', 'invoice (amount)'))
        self.assertEqual(first['rows'][0][:3], ('2026-01', 'INV000', Decimal('12.30')))
        last = self.browser.page('fact_sales', period='2026-01', offset=PAGE_SIZE)
        self.assertEqual((len(last['rows']), last['offset']), (1, PAGE_SIZE))
        filtered = self.browser.page('fact_sales', search='feb', field_search='m6')
        self.assertEqual(filtered['columns'], ('period', 'invoice', 'm6'))
        self.assertEqual(filtered['rows'][0][:2], ('2026-02', 'FEB001'))
        self.assertEqual(self.browser.page('dim_customer', search='pilot')['rows'], [(1, '001', 'Pilot Customer')])
        report = self.browser.verify('2026-01')
        self.assertTrue(report['matches'])
        self.assertEqual(report['files'][0][1], ['sales.csv'])
        self.assertEqual(report['scopes'][0]['actual']['rows'], PAGE_SIZE + 1)
        self.assertEqual(self.browser.verify(None)['scopes'], MartEngine(self.store).reconcile()['scopes'])
        self.assertFalse(self.browser.verify('2026-03')['matches'])
        self.assertEqual(sha256(self.store.database.read_bytes()).digest(), before)
        with self.assertRaises(ValueError):
            self.browser.page('mart_meta')
        with self.store.lock():
            with self.assertRaises(OSError):
                self.browser.overview()

        # A browser must also reopen a copied DB without creating a lock file.
        lock = self.store.root / '.writer.lock'
        lock.unlink()
        self.assertEqual(self.browser.page('dim_customer')['total'], 2)
        self.assertFalse(lock.exists())
        lock.touch()
        self.assertEqual(self.browser.page('dim_customer')['total'], 2)
        self.assertEqual(lock.stat().st_size, 0)

    def test_reports_untallied_scope_instead_of_showing_clean_totals(self):
        import duckdb
        with duckdb.connect(str(self.store.database)) as con:
            con.execute('DELETE FROM mart_scopes WHERE scope=?', ['{"period":"2026-02"}'])
        report = self.browser.verify(None)
        self.assertFalse(report['matches'])
        self.assertEqual(report['untracked_rows'], 1)

    def add_customer_mapping(self, field):
        from openpyxl import load_workbook
        from src.mart.dimension_excel import apply_dimensions, export_dimensions, preview_dimensions

        engine = MartEngine(self.store)
        path = self.root / 'mapping.xlsx'
        export_dimensions(engine, 'customer', path)
        book = load_workbook(path)
        try:
            sheet = book['Members']
            sheet['D1'] = field
            sheet['D2'] = 'Online'
            book.save(path)
        finally:
            book.close()
        apply_dimensions(engine, path, preview_dimensions(engine, path))

    def test_existing_excel_fields_keep_the_database_key_visible(self):
        self.add_customer_mapping('sk')
        rows = self.browser.page('dim_customer', search='online')
        self.assertEqual(rows['columns'], ('sk', 'customer', 'name', 'sk (Excel)'))
        self.assertEqual(rows['rows'], [(1, '001', 'Pilot Customer', 'Online')])
        self.assertEqual(rows['unmapped'], 0)
        self.assertEqual(self.browser.page('dim_customer')['unmapped'], 1)

    def test_open_via_main_menu_and_browse_links_and_totals(self):
        from src.qt.main_window import MainWindow
        self.add_customer_mapping('Others')
        (self.registry.parent.parent / '.storage-v1.json').write_text('{"storage_version":1}', encoding='utf-8')
        with patch.dict(os.environ, {'LOCALAPPDATA': str(self.root), 'APPDATA': str(self.root / 'Roaming')}):
            window = MainWindow()
            self.addCleanup(window.close)
            window.work_actions[2].trigger()
            mapping = window.dimension_mapping
            deadline = time.monotonic() + 8
            while mapping.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(mapping.busy)
            self.assertTrue(mapping.structure.isEnabled())
            mapping.only_unmapped.setChecked(True)
            mapping.structure.click()
            page = window.database_view
            self.assertIs(window.pages.currentWidget(), mapping)
            self.assertTrue(window.structure_dialog.isVisible())

            def wait_for_query(status=''):
                deadline = time.monotonic() + 8
                while page.busy and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertFalse(page.busy)
                self.assertEqual(page.status.text(), status, page.status.toolTip())

            wait_for_query()
            self.assertEqual(page._table(), 'dim_customer')
            self.assertEqual([row[-1] for row in page.result['rows']], ['Online', None])
            self.assertTrue(mapping.only_unmapped.isChecked())
            page.row_search.setText('Online')
            page.search_button.click()
            self.assertTrue(page.busy)
            window._show_db_structure(self.store.root, 'customer')
            wait_for_query()
            self.assertEqual(page._table(), 'dim_customer')
            self.assertEqual(page.row_search.text(), '')
            self.assertEqual(page.result['total'], 2)

            with patch('src.qt.widgets.database_view_page.saved_workspaces', side_effect=OSError('synthetic list error')):
                window._show_db_structure(self.store.root, 'customer')
            wait_for_query(page.t('error'))
            page.refresh_button.click()
            wait_for_query()
            self.assertEqual(page._table(), 'dim_customer')

            window._show_db_structure(self.registry / 'Removed', 'customer')
            wait_for_query(page.t('missing_database'))
            self.assertIsNone(page.databases.currentData())
            page.refresh_button.click()
            wait_for_query(page.t('missing_database'))
            self.assertIsNone(page.result)
            with self.store.lock():
                window._show_db_structure(self.store.root, 'customer')
                wait_for_query(page.t('locked'))
            page.refresh_button.click()
            wait_for_query()
            self.assertEqual(page._table(), 'dim_customer')
            self.assertEqual(page.result['total'], 2)

            page.tables.setCurrentRow(0)
            wait_for_query()
            self.assertEqual(page.data_view.model().rowCount(), PAGE_SIZE)
            self.assertEqual(page.history_view.model().rowCount(), 2)
            self.assertTrue(page.next.isEnabled())
            page.next.click()
            wait_for_query()
            self.assertEqual(page.data_view.model().rowCount(), 2)
            page.tabs.setCurrentIndex(2)
            page.relations_view.doubleClicked.emit(page.relations_view.model().index(0, 0))
            wait_for_query()
            self.assertEqual(page.tabs.currentIndex(), 0)
            self.assertEqual(page.data_view.model().rowCount(), 2)
            page.tabs.setCurrentIndex(3)
            page.verify_button.click()
            wait_for_query()
            self.assertEqual(page.verify_view.model().rowCount(), 9)
            self.assertIn('9/9', page.verify_help.text())
            window.apply_language('en')
            self.assertIn('checks match', page.verify_help.text())
            self.assertIn('2026-02', page.verify_help.text())
            with self.store.lock():
                page.open_existing()
                wait_for_query(page.t('locked'))
                self.assertEqual(page.tabs.currentIndex(), 3)
                self.assertEqual(page.verify_period.currentData(), '2026-02')
                self.assertIn('checks match', page.verify_help.text())
            page.refresh_button.click()
            wait_for_query()
            self.assertEqual(page.tabs.currentIndex(), 3)
            self.assertEqual(page.verify_period.currentData(), '2026-02')
            page.open_existing()
            wait_for_query()
            self.assertEqual(page.tabs.currentIndex(), 3)
            self.assertIn('checks match', page.verify_help.text())

            import duckdb
            with duckdb.connect(str(self.store.database)) as con:
                con.execute("UPDATE mart_meta SET value='100' WHERE key='revision'")
            page.open_existing()
            wait_for_query(page.t('changed'))
            self.assertEqual(page.verify_view.model().rowCount(), 0)
            self.assertEqual(page.tables.count(), 0)
            self.assertEqual(page.summary.text(), '')
            page.refresh_button.click()
            wait_for_query()
            self.assertEqual(page.data_view.model().rowCount(), PAGE_SIZE)
            page.tables.setCurrentRow(1)
            wait_for_query()
            self.assertEqual(page.mapping_hint.text(), page.t('unmapped_hint').format(count=1))
            self.assertTrue(page.mapping_button.isEnabled())
            page.mapping_button.click()
            deadline = time.monotonic() + 8
            while mapping.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(window.structure_dialog.isVisible())
            self.assertEqual(mapping.databases.currentData(), self.store.root)
            self.assertEqual(mapping.dimension.currentData(), 'customer')
            self.assertTrue(mapping.only_unmapped.isChecked())

    def test_mapping_screen_exports_previews_and_applies_with_verified_backup(self):
        import duckdb
        from openpyxl import load_workbook
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.dimension_mapping_page import DimensionMappingPage

        page = DimensionMappingPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)

        def wait_for_query(expected_error=False):
            deadline = time.monotonic() + 15
            while page.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(page.busy)
            self.assertEqual(page._status[0] == 'error', expected_error, page.status.text())

        page.open_existing()
        wait_for_query()
        self.assertIn('분류가 빈 항목 2개', page.summary.text())
        path = self.root / 'customer.xlsx'
        module = 'src.qt.widgets.dimension_mapping_page'
        with patch(f'{module}.QFileDialog.getSaveFileName', return_value=(str(path), 'Excel')):
            with patch(f'{module}.QDesktopServices.openUrl') as opened:
                page.export.click()
                wait_for_query()
                opened.assert_called_once()
        with patch(f'{module}.QFileDialog.getOpenFileName', return_value=(str(path), 'Excel')):
            page.load.click()
            wait_for_query()
        self.assertEqual(page._status[0], 'no_changes')
        self.assertFalse(page.apply.isEnabled())
        self.assertFalse((self.store.root / 'backups').exists())
        book = load_workbook(path)
        try:
            self.assertEqual(book['_meta'].sheet_state, 'hidden')
            sheet = book['Members']
            sheet['D1'] = 'Channel'
            sheet['D2'] = 'Retail'
            book.save(path)
        finally:
            book.close()
        with patch(f'{module}.QFileDialog.getOpenFileName', return_value=(str(path), 'Excel')):
            page.load.click()
            wait_for_query()
        self.assertIn(f'자료 {PAGE_SIZE + 1}행', page.impact.text())
        planned = tuple(page.sql_view.planned())
        self.assertEqual({item.purpose for item in planned}, {'mapping_field', 'mapping_remove', 'mapping_save'})
        self.assertEqual({item.purpose for item in page.sql_view.statements}, {'mapping_read'})
        approval = page.approval
        with patch(f'{module}.info_dialog') as notice:
            page.open_existing(self.store.root, dimension='customer')
        self.assertIn('미리보기를 닫은 뒤', notice.call_args.args[2])
        self.assertIs(page.approval, approval)
        self.assertEqual(self.browser.page('dim_customer')['columns'], ('sk', 'customer', 'name'))
        with patch.object(MartEngine, '_backup_locked', side_effect=OSError('synthetic backup error')):
            page.apply.click()
            wait_for_query(expected_error=True)
        self.assertEqual(self.browser.page('dim_customer')['columns'], ('sk', 'customer', 'name'))
        failed_log, = (self.store.root / 'backups').glob('*/update-log.json')
        self.assertEqual(json.loads(failed_log.read_text(encoding='utf-8'))['status'], 'backup_failed')

        backup_fn = MartEngine._backup_locked

        def change_during_backup(engine, destination):
            manifest = backup_fn(engine, destination)
            changed = load_workbook(path)
            try:
                changed['Members']['D2'] = 'Retail updated'
                changed.save(path)
            finally:
                changed.close()
            return manifest

        class CloseAfterRollback:
            rolled_back = False

            def __init__(self, connection):
                self.connection = connection

            def execute(self, sql, *args):
                result = self.connection.execute(sql, *args)
                self.rolled_back |= sql == 'ROLLBACK'
                return result

            def close(self):
                self.connection.close()
                if self.rolled_back:
                    raise OSError('synthetic close after rollback')

        connect = MartEngine._connect

        def guarded_connect(engine, create=False):
            connection = connect(engine, create=create)
            return CloseAfterRollback(connection) if create else connection

        with (patch.object(MartEngine, '_backup_locked', change_during_backup),
              patch.object(MartEngine, '_connect', guarded_connect)):
            page.apply.click()
            wait_for_query(expected_error=True)
        self.assertIn('백업 중 파일이나 작업공간이 바뀌었습니다', page.status.text())
        self.assertEqual(self.browser.page('dim_customer')['columns'], ('sk', 'customer', 'name'))
        interrupted = [json.loads(p.read_text(encoding='utf-8')) for p in (self.store.root / 'backups').glob('*/update-log.json')]
        interrupted_log, = (log for log in interrupted if log['status'] == 'apply_failed')
        self.assertIn('백업 중 파일이나 작업공간이 바뀌었습니다', interrupted_log['error'])
        self.assertEqual(interrupted_log['close_warning'], 'synthetic close after rollback')
        with patch(f'{module}.QFileDialog.getOpenFileName', return_value=(str(path), 'Excel')):
            page.load.click()
            wait_for_query()
        from src.mart.dimension_excel import atomic_write_json

        def fail_final_log(file, entry):
            if entry.get('status') == 'applied':
                raise OSError('synthetic log error after commit')
            atomic_write_json(file, entry)

        with patch('src.mart.dimension_excel.atomic_write_json', side_effect=fail_final_log):
            page.apply.click()
            wait_for_query()
        self.assertEqual(page._status[0], 'log_pending', page.status.text())
        self.assertTrue(set(planned) <= page.sql_view.statements.keys())
        self.assertFalse(any('Retail' in item.sql for item in page.sql_view.statements))
        self.assertEqual(page.sql_view.stage, 'application')
        self.assertFalse(page.load.isEnabled())
        self.assertFalse(page.dimension.isEnabled())
        with patch(f'{module}.QFileDialog.getOpenFileName') as choose:
            page._import()
        choose.assert_not_called()
        self.assertEqual(page.apply.text(), '로그 다시 저장')
        approval = page.approval
        page.open_existing()
        with patch(f'{module}.info_dialog') as notice:
            page.open_existing(self.store.root, dimension='customer')
        self.assertIn('로그를 먼저', notice.call_args.args[2])
        self.assertIs(page.approval, approval)
        self.assertFalse(page.databases.isEnabled())
        self.assertTrue(page.cancel.isEnabled())
        self.assertIn('분류가 빈 항목 1개', page.summary.text())
        self.assertEqual(self.browser.page('dim_customer', search='retail')['rows'][0][-1], 'Retail updated')
        count = len(list((self.store.root / 'backups').iterdir()))
        backup = Path(page._pending_log['backup'])
        with duckdb.connect(str(self.store.database)) as db:
            receipt = db.execute('SELECT * FROM mart_user_imports').fetchone()
            db.execute('DELETE FROM mart_user_imports')
        before_retry = sha256(self.store.database.read_bytes()).digest()
        page.apply.click()
        wait_for_query()
        self.assertEqual(page._status[0], 'log_retry_failed', page.status.text())
        self.assertIn(str(backup), page.status.text())
        self.assertEqual(sha256(self.store.database.read_bytes()).digest(), before_retry)
        self.assertEqual(len(list((self.store.root / 'backups').iterdir())), count)
        with patch(f'{module}.confirm_dialog', return_value=False) as confirm:
            page.cancel.click()
        self.assertIn(str(backup), confirm.call_args.args[2])
        self.assertIs(page.approval, approval)
        path.rename(path.with_name('customer-moved.xlsx'))
        with duckdb.connect(str(self.store.database)) as db:
            db.execute('INSERT INTO mart_user_imports VALUES (?,?,?,?)', receipt)
            db.execute("UPDATE mart_meta SET value='4' WHERE key='revision'")
        page.apply.click()
        wait_for_query()
        self.assertEqual(page._status[0], 'already_applied', page.status.text())
        self.assertEqual(len(list((self.store.root / 'backups').iterdir())), count)
        backup = Path(page._status[1]['path'])
        self.assertRegex(backup.name, r'^Pilot_\d{8}_\d{6}_r2_')
        info = json.loads((backup / 'manifest.json').read_text(encoding='utf-8'))
        log = json.loads((backup / 'update-log.json').read_text(encoding='utf-8'))
        self.assertEqual((log['status'], log['before_revision'], log['after_revision']), ('applied', 2, 3))
        with duckdb.connect(str(self.store.database), read_only=True) as db:
            self.assertEqual(db.execute("SELECT value FROM mart_meta WHERE key='revision'").fetchone()[0], '4')
            self.assertEqual(db.execute('SELECT count(*) FROM mart_user_imports').fetchone()[0], 1)
        self.assertEqual(info['sha256'], sha256((backup / 'mart.duckdb').read_bytes()).hexdigest())
        with duckdb.connect(str(backup / 'mart.duckdb'), read_only=True) as db:
            self.assertEqual(db.execute("SELECT value FROM mart_meta WHERE key='revision'").fetchone()[0], '2')
            self.assertEqual(db.execute('SELECT count(*) FROM fact_sales').fetchone()[0], PAGE_SIZE + 2)
        self.assertIn('분류가 빈 항목 1개', page.summary.text())
        self.assertEqual(self.browser.page('dim_customer', search='retail')['rows'][0][-1], 'Retail updated')

    def test_backup_import_keeps_commit_result_on_close_error_and_replays_receipt(self):
        from shutil import copy2
        from openpyxl import load_workbook
        from src.mart.dimension_excel import apply_dimensions, export_dimensions, preview_dimensions

        engine = MartEngine(self.store, preflight=lambda *_: {'allowed': True})
        path = self.root / 'close-error.xlsx'
        export_dimensions(engine, 'customer', path)
        book = load_workbook(path)
        try:
            sheet = book['Members']
            sheet['D1'] = 'Channel'
            sheet['D2'] = 'Retail'
            book.save(path)
        finally:
            book.close()
        approval = preview_dimensions(engine, path, dimension='customer')

        copied = WorkspaceStore(self.registry / 'Copy')
        copied.root.mkdir()
        copy2(self.store.marker, copied.marker)
        copy2(self.store.database, copied.database)
        with self.assertRaisesRegex(ValueError, '선택한 DB'):
            apply_dimensions(MartEngine(copied, preflight=engine.preflight), path, approval, backup=True)
        self.assertFalse((copied.root / 'backups').exists())

        class CloseAfterCommit:
            committed = False

            def __init__(self, connection):
                self.connection = connection

            def execute(self, sql, *args):
                result = self.connection.execute(sql, *args)
                self.committed |= sql == 'COMMIT'
                return result

            def close(self):
                self.connection.close()
                if self.committed:
                    raise OSError('synthetic close error')

        connect = engine._connect

        def guarded_connect(create=False):
            connection = connect(create=create)
            return CloseAfterCommit(connection) if create else connection

        with patch.object(engine, '_connect', side_effect=guarded_connect):
            result = apply_dimensions(engine, path, approval, backup=True)
        self.assertEqual(result['close_warning'], 'synthetic close error')
        backup = Path(result['backup'])
        log = json.loads((backup / 'update-log.json').read_text(encoding='utf-8'))
        self.assertEqual((log['status'], log['after_revision'], log['close_warning']), ('applied', 3, 'synthetic close error'))
        def guarded_replay(create=False):
            result = CloseAfterCommit(connect(create=create))
            result.committed = not create
            return result

        with patch.object(engine, '_connect', side_effect=guarded_replay):
            replay = apply_dimensions(engine, path, approval, backup=True)
        self.assertTrue(replay['retried'])
        self.assertEqual(replay['close_warning'], 'synthetic close error')
        self.assertEqual((replay['revision'], replay['backup']), (3, str(backup)))
        self.assertEqual(list((self.store.root / 'backups').iterdir()), [backup])
