"""Exercise monthly append, reconciliation and duplicate prevention on disposable data."""

import csv
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from src.mart import Dimension, MartEngine, MartModel, Measure, WorkspaceStore
from src.mart.database_view import DatabaseView
from src.mart.monthly_load import append_month, preview_month
from src.qt.app import create_or_get_app


class MonthlyLoadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_or_get_app()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registry = self.root / 'registry'
        self.store = WorkspaceStore(self.registry / 'Pilot')
        self.store.create()
        self.engine = MartEngine(self.store, preflight=lambda *_: {'allowed': True})
        self.model = MartModel('Pilot', 'sales', (Dimension('Model', ('model',), ('name',)),),
                               (Measure('amount', 'amount'),), 'month', row_key_columns=('order',), source_delimiter='\t')
        january = self.root / 'jan.csv'
        self.february = self.root / 'feb.csv'
        self.write(january, '202601')
        self.write(self.february, '202602', new=True)
        self.engine.load_snapshot(self.model, [january], {'month': '202601'}, [january.name], complete=True)

    def write(self, file, month, *, new=False, cents='2.50', name='Model A'):
        with file.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream, delimiter='\t')
            writer.writerow(('month', 'order', 'model', 'name', 'amount'))
            for index in range(20):
                key, model_name = ('0002', 'Model B') if new and index == 19 else ('0001', name)
                writer.writerow((month, f'ORDER-{index}', key, model_name, cents))

    def add_mapping(self):
        from openpyxl import load_workbook
        from src.mart.dimension_excel import apply_dimensions, export_dimensions, preview_dimensions

        path = self.root / 'categories.xlsx'
        export_dimensions(self.engine, 'Model', path)
        workbook = load_workbook(path)
        try:
            workbook['Members']['D1'] = 'Category'
            workbook['Members']['D2'] = 'TV'
            workbook.save(path)
        finally:
            workbook.close()
        apply_dimensions(self.engine, path, preview_dimensions(self.engine, path))

    def test_gui_append_with_backup_then_duplicate_is_read_only(self):
        import duckdb
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.monthly_load_page import MonthlyLoadPage

        self.add_mapping()
        page = MonthlyLoadPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)
        page.open_existing()

        def wait():
            deadline = time.monotonic() + 15
            while page.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(page.busy)
            self.assertNotEqual(page._status[0], 'error', page.status.text())

        def select():
            with patch('src.qt.widgets.monthly_load_page.QFileDialog.getOpenFileName', return_value=(str(self.february), 'CSV')):
                page.file_button.click()
                wait()

        select()
        self.assertIn('신규 적재 가능', page.summary.text())
        self.assertEqual({item.purpose for item in page.sql_view.statements}, {'month_check', 'month_facts'})
        self.assertEqual(page.sql_view.stage, 'inspection')
        self.assertEqual(page.table.model().rows, [('Model', 1, 1)])
        self.assertIn('Model 1개', page.mapping_hint.text())
        self.assertTrue(page.mapping_button.isHidden())
        with patch('src.qt.widgets.monthly_load_page.confirm_dialog', return_value=False) as confirm:
            page.apply.click()
            self.assertIn('나중에 차원 매핑', confirm.call_args.args[2])
        self.assertFalse((self.store.root / 'backups').exists())
        with (patch('src.qt.widgets.monthly_load_page.confirm_dialog', return_value=True),
              patch('src.mart.monthly_load._write_applied_log', side_effect=ValueError('synthetic final log error'))):
            page.apply.click()
            wait()
        self.assertIn('적재 완료', page.summary.text())
        self.assertIn('fact_load', {item.purpose for item in page.sql_view.statements})
        self.assertEqual(page.sql_view.stage, 'application')
        targets = []
        page.mapping_requested.connect(lambda path, dimension: targets.append((path, dimension)))
        page.mapping_button.click()
        self.assertEqual(targets, [(self.store.root, 'Model')])
        reports = []
        page.report_requested.connect(reports.append)
        self.assertFalse(page.report.isHidden())
        page.report.click()
        self.assertEqual(reports, [self.store.root])
        self.assertIn(('amount', '50.00'), page.table.model().rows)
        self.assertEqual(page.retry.text(), '로그 다시 저장')
        backup = Path(page.result['backup'])
        with duckdb.connect(str(backup / 'mart.duckdb'), read_only=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM fact_sales').fetchone()[0], 20)
            self.assertEqual(db.execute('SELECT value FROM mart_user_values').fetchone()[0], 'TV')
        select()
        self.assertIn('이미 적재', page.summary.text())
        self.assertTrue(page.report.isHidden())
        self.assertNotIn('fact_load', {item.purpose for item in page.sql_view.statements})
        self.assertFalse(page.mapping_button.isHidden())
        self.assertTrue(page.mapping_button.isEnabled())
        self.assertIn('Model 1개', page.mapping_hint.text())
        self.assertTrue(page.retry.isEnabled())
        page.retry.click()
        wait()
        log = json.loads((backup / 'update-log.json').read_text(encoding='utf-8'))
        self.assertEqual((log['status'], log['source_rows'], log['loaded_rows']), ('applied', 20, 20))
        view = DatabaseView(self.store.root)
        self.assertEqual(view.page('fact_sales')['total'], 40)
        self.assertTrue(view.verify(None)['matches'])
        self.assertEqual(view.page('dim_Model', search='TV')['rows'][0][-1], 'TV')
        self.assertEqual(view.page('dim_Model')['unmapped'], 1)
        select()
        self.assertIn('이미 적재', page.summary.text())
        self.assertFalse(page.apply.isEnabled())
        self.assertEqual(list(backup.parent.iterdir()), [backup])
        self.assertEqual(view.page('fact_sales')['total'], 40)

    def test_changed_input_and_backup_failure_preserve_january(self):
        approval = preview_month(self.engine, self.february)
        with patch.object(self.engine, '_backup_locked', side_effect=OSError('synthetic backup error')):
            with self.assertRaisesRegex(OSError, 'synthetic backup error'):
                append_month(self.engine, approval)
        self.assertEqual(DatabaseView(self.store.root).page('fact_sales')['total'], 20)
        real_backup = self.engine._backup_locked

        def backup_then_change(destination):
            manifest = real_backup(destination)
            self.write(self.february, '202602', cents='3.00')
            return manifest

        with patch.object(self.engine, '_backup_locked', side_effect=backup_then_change):
            with self.assertRaisesRegex(ValueError, '원본 CSV가 변경되었습니다'):
                append_month(self.engine, approval)
        self.assertEqual(DatabaseView(self.store.root).page('fact_sales')['total'], 20)

    def test_malformed_and_existing_changed_month_are_blocked(self):
        malformed = self.root / 'wrapped.csv'
        malformed.write_text('"month\torder\tmodel\tname\tamount",,\n"202602\t1\t1\ta\t1",,\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '구분자 또는 따옴표'):
            preview_month(self.engine, malformed)
        self.write(self.february, '202601', cents='3.00')
        changed = preview_month(self.engine, self.february)
        self.assertEqual(changed['state'], 'existing')
        with self.assertRaises(ValueError):
            append_month(self.engine, changed)
        self.assertFalse((self.store.root / 'backups').exists())

    def test_new_month_cannot_replace_existing_dimension_attributes(self):
        store = WorkspaceStore(self.registry / 'HistoricalAttributes')
        store.create()
        engine = MartEngine(store, preflight=lambda *_: {'allowed': True})
        model = replace(self.model, dimensions=(replace(self.model.dimensions[0], authority_column='month'),))
        january = self.root / 'jan.csv'
        engine.load_snapshot(model, [january], {'month': '202601'}, [january.name], complete=True)
        self.write(self.february, '202602', name='Changed')
        approval = preview_month(engine, self.february)
        with self.assertRaisesRegex(ValueError, '기존 원본 속성'):
            append_month(engine, approval)
        self.assertEqual(DatabaseView(store.root).page('dim_Model')['rows'], [(1, '0001', 'Model A')])
        self.assertEqual(DatabaseView(store.root).page('fact_sales')['total'], 20)
