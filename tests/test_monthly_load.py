"""Exercise monthly append, reconciliation and duplicate prevention on disposable data."""

import csv
import json
import os
import tempfile
import time
import unittest
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from src.mart import Dimension, MartEngine, MartModel, Measure, WorkspaceStore
from src.mart.database_view import DatabaseView
from src.mart.monthly_load import MonthFormatError, append_month, preview_month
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

        def filled():
            return [button for button in (page.file_button, page.apply, page.retry, page.report)
                    if not button.isHidden() and button.property('primary') == 'true']

        self.assertEqual(filled(), [page.file_button])
        select()
        self.assertEqual(filled(), [page.apply])
        self.assertIn('새로 넣을 수 있음', page.summary.text())
        self.assertEqual({item.purpose for item in page.sql_view.statements}, {'month_check', 'month_facts'})
        self.assertEqual(page.sql_view.stage, 'inspection')
        self.assertEqual(page.table.model().rows, [('Model', 1, 1)])
        self.assertIn('Model 1개', page.mapping_hint.text())
        self.assertTrue(page.mapping_button.isHidden())
        with patch('src.qt.widgets.monthly_load_page.confirm_dialog', return_value=False) as confirm:
            page.apply.click()
            self.assertIn('나중에 ‘대상별 분류 관리’', confirm.call_args.args[2])
        self.assertFalse((self.store.root / 'backups').exists())
        with (patch('src.qt.widgets.monthly_load_page.confirm_dialog', return_value=True),
              patch('src.mart.monthly_load._write_applied_log', side_effect=ValueError('synthetic final log error'))):
            page.apply.click()
            wait()
        self.assertIn('자료 넣기 완료', page.summary.text())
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
        self.assertIn(('amount', Decimal('50.00')), page.table.model().rows)
        self.assertEqual(page.retry.text(), '로그 다시 저장')
        # The unsaved log comes first, then the report.
        self.assertEqual(filled(), [page.retry])
        backup = Path(page.result['backup'])
        with duckdb.connect(str(backup / 'mart.duckdb'), read_only=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM fact_sales').fetchone()[0], 20)
            self.assertEqual(db.execute('SELECT value FROM mart_user_values').fetchone()[0], 'TV')
        select()
        self.assertIn('이미 들어 있습니다', page.summary.text())
        self.assertIn('새 달', page.summary.text())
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
        self.assertIn('이미 들어 있습니다', page.summary.text())
        self.assertEqual(filled(), [page.file_button])
        self.assertFalse(page.apply.isEnabled())
        self.assertEqual(list(backup.parent.iterdir()), [backup])
        self.assertEqual(view.page('fact_sales')['total'], 40)

    def test_blank_amounts_are_explained_before_loading(self):
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.monthly_load_page import MonthlyLoadPage

        page = MonthlyLoadPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)
        page.open_existing()
        # This database has no recorded summary columns, so its single column is checked.
        self.write(self.february, '202602', cents='')
        page.preview = preview_month(self.engine, self.february)
        page._set_status('')
        self.assertIn('빈칸이 있는 숫자 열이 있습니다 · amount 20개', page.mapping_hint.text())
        self.assertFalse(page.mapping_hint.isHidden())
        self.assertTrue(page.apply.isEnabled())
        page.apply_language('en')
        self.assertIn('blank cells · amount 20', page.mapping_hint.text())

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
        with self.assertRaisesRegex(ValueError, '설명 열 값이 새 CSV와 DB에서 다릅니다'):
            append_month(engine, approval)
        self.assertEqual(DatabaseView(store.root).page('dim_Model')['rows'], [(1, '0001', 'Model A')])
        self.assertEqual(DatabaseView(store.root).page('fact_sales')['total'], 20)

    def test_month_format_problems_name_the_format_to_use(self):
        from src.qt.error_text import known_error

        for month, stored, expected in (('2026-02', 6, '202602'), ('2026/02', 6, '202602'), ('', 6, '빈 값'), ('  ', 6, '빈 값'),
                                        ('202613', 6, '없는 달'), ('2026-13', 6, '없는 달'), ('202602 ', 6, '빈칸'), ('２０２６０１', 6, '202602')):
            with self.subTest(month=month):
                self.write(self.february, month)
                with self.assertRaises(MonthFormatError) as caught:
                    preview_month(self.engine, self.february)
                self.assertEqual((caught.exception.column, caught.exception.stored), ('month', stored))
                self.assertIn(expected, known_error('ko', caught.exception))
                self.assertNotRegex(known_error('en', caught.exception), '[가-힣]')

    def test_a_database_with_daily_dates_says_that_months_cannot_be_added(self):
        from src.qt.error_text import known_error

        store = WorkspaceStore(self.registry / 'Daily')
        store.create()
        engine = MartEngine(store, preflight=lambda *_: {'allowed': True})
        daily = self.root / 'daily.csv'
        self.write(daily, '2026-01-15')
        engine.load_snapshot(self.model, [daily], {'month': '2026-01-15'}, [daily.name], complete=True)
        with self.assertRaises(MonthFormatError) as caught:
            preview_month(engine, self.root / 'any.csv')
        self.assertIn('날짜로 저장', known_error('ko', caught.exception))

    def test_totals_are_shown_with_separators_and_every_decimal_place(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QWidget
        from src.qt.widgets.database_view_page import _GridModel

        owner = QWidget()
        self.addCleanup(owner.deleteLater)
        rows = [('a', Decimal('1234567.50')), ('b', 41230), ('c', None), ('d', Decimal('-0.0000001'))]
        for grouped, expected in ((True, ['1,234,567.50', '41,230', '', '-0.0000001']),
                                  (False, ['1234567.50', '41230', '', '-1E-7'])):
            model = _GridModel(owner, grouped=grouped)
            model.replace(('name', 'value'), rows)
            self.assertEqual([model.data(model.index(row, 1)) for row in range(4)], expected)
        self.assertTrue(model.data(model.index(0, 1), Qt.ItemDataRole.TextAlignmentRole) & Qt.AlignmentFlag.AlignRight)

    def test_a_dropped_csv_is_checked_like_a_selected_one(self):
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.monthly_load_page import MonthlyLoadPage

        page = MonthlyLoadPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)
        page._open_dropped([self.february])
        self.assertFalse(page.busy)
        page.open_existing()
        page._open_dropped([self.february, self.february])
        self.assertIn('하나만', page.status.text())
        page._open_dropped([self.root])
        self.assertIn('CSV 또는 TSV', page.status.text())
        page._open_dropped([self.february])
        self.assertFalse(page.busy_bar.isHidden())
        deadline = time.monotonic() + 15
        while page.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertEqual(page.preview['state'], 'new')
        self.assertTrue(page.busy_bar.isHidden())
        self.assertEqual(page.status.text(), '')
