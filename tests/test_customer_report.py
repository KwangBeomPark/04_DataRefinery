"""Exercise the customer dataset from DuckDB through the Qt preview and CSV."""

import csv
import os
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'offscreen'

from src.mart import MartEngine, WorkspaceStore
from src.mart.customer_report import (
    GROUPS, MEASURES, ReportChangedError, preview_report, report_options, save_dataset, save_report_batch, save_report_csv,
)
from src.mart.dimension_excel import apply_dimensions, export_dimensions, preview_dimensions
from src.mart.model import Dimension, MartModel, Measure
from src.mart.recipes import MartRecipe
from src.qt.app import create_or_get_app


class CustomerReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_or_get_app()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registry = self.root / 'marts'
        self.store = WorkspaceStore(self.registry / 'Pilot')
        self.store.create()
        self.engine = MartEngine(self.store, preflight=lambda *_: {'allowed': True})
        dimensions = (
            Dimension('customer', ('Ship To Customer',), ('Bill To Customer', 'Bill To Customer Name')),
            Dimension('model', ('Model Suffix',), ('Division', 'Product Lvl4 Code', 'Product Lvl4')),
            Dimension('company', ('Subsidiary', 'Subsidiary(R&R)')),
        )
        measures = tuple(Measure(f'm{index}', name, unit='qty', scale=0, kind='quantity') if name == 'Sales Qty'
                         else Measure(f'm{index}', name, precision=38, scale=13, unit='USD')
                         for index, name in enumerate(MEASURES))
        model = MartModel('Pilot', 'profit', dimensions, measures, 'YYYYMM', row_key_columns=(
            'YYYYMM', 'Subsidiary', 'Subsidiary(R&R)', 'Model Suffix', 'Ship To Customer',
        ))
        source = self.root / 'source.csv'
        with source.open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.writer(handle)
            writer.writerow([*(name for name in GROUPS if name != 'Others'), 'Ship To Customer', *MEASURES])
            amounts = {'Material Cost': '0', 'Selling': '0.00000005'}
            for month, ship, customer, qty in (('202601','S01','001',2), ('202601','S02','001',3), ('202602','S03','002',4)):
                writer.writerow([month, 'A', 'RR', customer, 'Buyer ' + customer, 'TV', 'P01', 'TVs', 'M01', ship,
                                 qty, *(amounts.get(field, '1.2500000000001') for field in MEASURES[1:])])
        self.engine.load_all_scopes(model, [source], [source.name], complete=True)
        self._set_category('Retail')

    def _set_category(self, category):
        from openpyxl import load_workbook

        path = self.root / f'mapping-{category}.xlsx'
        export_dimensions(self.engine, 'customer', path)
        book = load_workbook(path)
        try:
            sheet = book['Members']
            sheet['E1'] = 'Others'
            sheet['E2'] = sheet['E3'] = category
            book.save(path)
        finally:
            book.close()
        apply_dimensions(self.engine, path, preview_dimensions(self.engine, path))

    def test_group_sum_filter_and_stale_preview(self):
        options = report_options(self.engine)
        self.assertEqual(options.periods, ('202601','202602'))
        source = options.datasets[0].recipe
        empty = save_dataset(self.engine, replace(source, name='Empty only', filters=(('Others', ''),)))
        retail = save_dataset(self.engine, replace(source, name='Retail only', filters=(('Others', 'Retail'),)))
        original_db = sha256(self.store.database.read_bytes()).digest()
        preview = preview_report(self.engine, '202601', '202602')
        self.assertTrue(preview.matches)
        self.assertEqual(preview.total_rows, 2)
        self.assertEqual(preview.rows[0][3:6], ('001', 'Buyer 001', 'Retail'))
        self.assertEqual(preview.rows[0][len(GROUPS)], Decimal(5))
        self.assertEqual(preview.rows[0][len(GROUPS) + 1], Decimal('2.5000000000002'))
        self.assertEqual(preview_report(self.engine, '202601', '202602', empty).total_rows, 1)
        self.assertEqual(preview_report(self.engine, '202601', '202602', retail).total_rows, 1)
        output = self.root / 'report.csv'
        # A refused save must raise the exact message that the screens translate.
        from src.qt.error_text import known_error
        with self.assertRaises(ValueError) as refused:
            save_report_csv(self.engine, replace(preview, total_rows=0), self.root / 'refused.csv')
        self.assertTrue(known_error('ko', refused.exception))
        self.assertFalse((self.root / 'refused.csv').exists())
        self.assertEqual(save_report_csv(self.engine, preview, output), output)
        with output.open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.reader(handle))
        self.assertEqual(tuple(rows[0]), GROUPS + MEASURES)
        self.assertEqual(rows[1][3], '001')
        self.assertEqual(rows[1][rows[0].index('Material Cost')], '0.0000000000000')
        self.assertEqual(rows[1][rows[0].index('Selling')], '0.0000001000000')
        self.assertEqual(sha256(self.store.database.read_bytes()).digest(), original_db)
        with self.assertRaises(FileExistsError):
            save_report_csv(self.engine, preview, output)
        self._set_category('Online')
        with self.assertRaisesRegex(ValueError, 'database changed'):
            save_report_csv(self.engine, preview, self.root / 'stale.csv')
        self.assertFalse((self.root / 'stale.csv').exists())
        self.assertEqual(list(self.root.glob('.profit-*.tmp')), [])

    def test_excel_review_applies_as_one_catalog_and_controls_csv_order(self):
        from openpyxl import load_workbook
        from src.mart.report_excel import apply_settings, export_settings, preview_settings

        groups = ('YYYYMM', 'Bill To Customer')
        recipe = MartRecipe('Summary', group_by=groups, columns=groups + ('Net Sales',))
        summary = save_dataset(self.engine, recipe)
        detail = save_dataset(self.engine, replace(recipe, name='Detail'))
        path = self.root / 'settings.xlsx'
        before_db = sha256(self.store.database.read_bytes()).digest()
        self.assertEqual(export_settings(self.engine, path, 'ko'), path)
        self.assertEqual(preview_settings(self.engine, path).changes, ())
        with self.assertRaises(FileExistsError):
            export_settings(self.engine, path, 'ko')
        with closing(load_workbook(path)) as book:
            self.assertEqual(book['_DataRefinery'].sheet_state, 'veryHidden')
            sheet = book['데이터셋 목록']
            sheet['B6'], sheet['C6'], sheet['C5'] = 'Summary updated', 5, 50
            sheet['D6'], sheet['E6'], sheet['F6'] = '값 일치', 'Bill To Customer', '001'
            self.assertEqual(sheet['F6'].number_format, '@')
            columns = book['출력 열 설정']
            columns['E6'] = '제외'
            columns['C8'], columns['E8'], columns['F8'] = 'Sales Qty', '포함', 20
            columns.append(('R02', '', 'Division', '', '포함', 20))
            columns['F7'] = 30
            book.save(path)
        approval = preview_settings(self.engine, path)
        self.assertEqual([item.id for item in approval.datasets], [summary.id, detail.id, 'profit'])
        self.assertTrue(approval.changes[0].caution)
        self.assertEqual(report_options(self.engine).datasets[1], summary)
        applied = apply_settings(self.engine, path, approval)
        updated = applied.datasets[0]
        self.assertEqual(updated.filename, summary.filename)
        self.assertEqual(updated.recipe.columns, ('YYYYMM', 'Division', 'Sales Qty', 'Net Sales'))
        self.assertEqual(updated.recipe.filters, (('Bill To Customer', '001'),))
        self.assertEqual([item.id for item in report_options(self.engine).datasets], [summary.id, detail.id, 'profit'])
        self.assertEqual(sha256(self.store.database.read_bytes()).digest(), before_db)
        self.assertEqual(preview_report(self.engine, '202601', '202602').dataset.id, 'profit')
        outcomes = save_report_batch(self.engine, applied.datasets, '202601', '202602', self.root)
        self.assertEqual([token for token, _, _ in outcomes], [summary.id, detail.id, 'profit'])
        self.assertTrue(all(path is not None for _, path, _ in outcomes), outcomes)
        with (self.root / summary.filename).open(encoding='utf-8-sig', newline='') as stream:
            self.assertEqual(tuple(next(csv.reader(stream))), updated.recipe.columns)
        newest = save_dataset(self.engine, replace(recipe, name='Another'))
        self.assertEqual([item.id for item in report_options(self.engine).datasets], [summary.id, detail.id, 'profit', newest.id])

    def test_numbered_files_are_staged_and_replaced_with_backup(self):
        from openpyxl import load_workbook
        from src.mart.report_excel import apply_settings, export_settings, preview_settings
        from src.mart.team_share import prepare_share_batch, publish_shared, share_batches, share_destination

        groups = ('YYYYMM',)
        recipe = MartRecipe('Annual sales', group_by=groups, columns=groups + ('Net Sales',))
        first = save_dataset(self.engine, recipe)
        second = save_dataset(self.engine, replace(recipe, name='Annual cost'))
        path = export_settings(self.engine, self.root / 'settings.xlsx', 'ko')
        with closing(load_workbook(path)) as book:
            sheet = book['데이터셋 목록']
            sheet['B2'], sheet['H6'], sheet['H7'] = 3, 10, 11
            sheet['C6'], sheet['C7'] = 30, 20
            book.save(path)
        approval = preview_settings(self.engine, path)
        self.assertTrue(all(change.caution for change in approval.changes))
        applied = apply_settings(self.engine, path, approval)
        reports = applied.datasets[1:]
        self.assertEqual([item.id for item in reports], [second.id, first.id])
        self.assertEqual([item.filename for item in reports], ['03-11_Annual_cost.csv', '03-10_Annual_sales.csv'])
        edited = save_dataset(self.engine, replace(reports[0].recipe, name='Cost renamed'), reports[0])
        self.assertEqual((edited.number, edited.filename), (11, reports[0].filename))
        reports = report_options(self.engine).datasets[1:]
        batch, entries = prepare_share_batch(self.engine, reports, '202601', '202602')
        self.assertEqual(share_batches(self.store)[0][0], batch)
        destination = self.root / 'shared'
        destination.mkdir()
        old = destination / reports[0].filename
        old.write_bytes(b'old shared file')
        os.utime(old, (946684800, 946684800))
        names = [entry['file'] for entry in entries]
        result = publish_shared(self.store, batch, names, destination)
        self.assertTrue(all(row[1] for row in result[3]), result)
        self.assertEqual(Path(result[3][0][2]).read_bytes(), b'old shared file')
        self.assertGreater(old.stat().st_mtime, 946684800)
        self.assertEqual(share_destination(self.store), str(destination))
        for item in entries:
            self.assertEqual(sha256((destination / item['file']).read_bytes()).hexdigest(), item['sha256'])
        self.assertEqual(publish_shared(self.store, batch, names, destination)[3][0][2], '')

    def test_shared_replace_failure_leaves_shared_file_and_ready_csv(self):
        from src.mart.team_share import prepare_share_batch, publish_shared

        dataset = report_options(self.engine).datasets[0]
        token, rows = prepare_share_batch(self.engine, [dataset], '202601', '202602')
        self.assertTrue(rows[0]['sha256'])
        shared = self.root / 'shared'
        shared.mkdir()
        target = shared / dataset.filename
        target.write_bytes(b'previous')
        with patch('src.mart.team_share._replace', side_effect=PermissionError('locked synthetic CSV')):
            result = publish_shared(self.store, token, [target.name], shared)
        self.assertFalse(result[3][0][1])
        self.assertEqual(target.read_bytes(), b'previous')
        self.assertTrue(publish_shared(self.store, token, [target.name], shared)[3][0][1])

    def test_share_screen_opens_draft_for_verified_output(self):
        from src.mart.team_share import prepare_share_batch
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.team_share_page import TeamSharePage

        dataset = report_options(self.engine).datasets[0]
        prepare_share_batch(self.engine, [dataset], '202601', '202602')
        page = TeamSharePage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)
        page.open_existing()
        self.assertFalse(page.mail.isEnabled())
        shared = self.root / 'shared'
        shared.mkdir()
        page.folder.setText(str(shared))
        with patch('src.qt.widgets.team_share_page.confirm_dialog', return_value=True):
            page.publish.click()
            deadline = time.monotonic() + 10
            while page.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertFalse(page.busy)
        self.assertTrue(page.mail.isEnabled(), page.status.text())
        with patch('src.qt.widgets.team_share_page.QDesktopServices.openUrl', return_value=True) as opened:
            page.mail.click()
        uri = opened.call_args.args[0]
        self.assertEqual(uri.scheme(), 'mailto')
        self.assertIn(dataset.filename, uri.query())
        self.assertIn('202602', uri.query())

    def test_excel_settings_validation_and_stale_approval(self):
        from openpyxl import load_workbook
        from src.mart.report_excel import WorkbookSettingsError, apply_settings, export_settings, preview_settings

        base = report_options(self.engine).datasets[0]
        original = save_dataset(self.engine, replace(base.recipe, name='Summary'))
        path = self.root / 'settings.xlsx'
        export_settings(self.engine, path, 'en')
        catalog = self.store.root / self.store.REPORT_CATALOG
        initial = catalog.read_bytes()

        def change(sheet, **cells):
            with closing(load_workbook(path)) as book:
                for address, value in cells.items():
                    book[sheet][address] = value
                book.save(path)

        change('Datasets', C6=10)
        with self.assertRaises(WorkbookSettingsError) as duplicate:
            preview_settings(self.engine, path)
        self.assertEqual((duplicate.exception.code, duplicate.exception.location), ('duplicate_position', 'Datasets!6'))
        change('Datasets', C6=20, D6='Exact match', E6='Bill To Customer', F6=1)
        with self.assertRaises(WorkbookSettingsError) as numeric:
            preview_settings(self.engine, path)
        self.assertEqual(numeric.exception.code, 'filter')
        change('Datasets', F6='001')
        approval = preview_settings(self.engine, path)
        self.assertEqual(approval.datasets[1].recipe.filters, (('Bill To Customer', '001'),))
        change('Datasets', F6='002')
        with self.assertRaises(WorkbookSettingsError) as changed:
            apply_settings(self.engine, path, approval)
        self.assertEqual(changed.exception.code, 'changed_file')
        self.assertEqual(catalog.read_bytes(), initial)
        save_dataset(self.engine, replace(original.recipe, name='Updated in app'), original)
        with self.assertRaises(WorkbookSettingsError) as stale:
            preview_settings(self.engine, path)
        self.assertEqual(stale.exception.code, 'stale')

    def test_qt_excel_menu_reviews_and_confirms_before_applying(self):
        from openpyxl import load_workbook
        from PySide6.QtWidgets import QCheckBox, QDialogButtonBox, QTreeWidget
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.customer_report_page import CustomerReportPage

        groups = ('YYYYMM', 'Bill To Customer')
        source = save_dataset(self.engine, MartRecipe('Summary', group_by=groups, columns=groups + ('Net Sales',)))
        page = CustomerReportPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)
        module = 'src.qt.widgets.customer_report_page'
        path = self.root / 'qt-settings.xlsx'

        def wait():
            deadline = time.monotonic() + 15
            while page.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(page.busy)
            self.assertNotEqual(page._status[0], 'error', page.status.toolTip())

        page.open_existing()
        wait()
        self.assertEqual(page.excel_button.text(), 'Excel 설정')
        with (patch(f'{module}.QFileDialog.getSaveFileName', return_value=(str(path), 'Excel')),
              patch(f'{module}.QDesktopServices.openUrl', return_value=True) as opened):
            page.excel_export.trigger()
            wait()
        opened.assert_called_once()
        with closing(load_workbook(path)) as book:
            book['출력 열 설정']['E6'] = '제외'
            book['데이터셋 목록']['C6'] = 5
            book.save(path)

        reviews = []

        def review(dialog):
            reviews.append(dialog.windowTitle())
            self.assertEqual(report_options(self.engine).datasets[1], source)
            tree = dialog.findChild(QTreeWidget)
            self.assertTrue(tree.topLevelItem(0).text(0).startswith('주의'))
            buttons = dialog.findChild(QDialogButtonBox)
            apply, = [button for button in buttons.buttons() if button.text() == '설정 적용']
            self.assertFalse(apply.isEnabled())
            dialog.findChild(QCheckBox).setChecked(True)
            self.assertTrue(apply.isEnabled())
            apply.click()
            return dialog.result()

        with patch(f'{module}.QFileDialog.getOpenFileName', return_value=(str(path), 'Excel')):
            with patch(f'{module}.review_excel_settings', return_value=False) as cancelled:
                page.excel_import.trigger()
                wait()
            cancelled.assert_called_once()
            self.assertEqual(report_options(self.engine).datasets[1], source)
            with patch('src.qt.widgets.report_excel_dialog.QDialog.exec', review):
                page.excel_import.trigger()
                wait()
            self.assertEqual(reviews, ['Excel 설정 변경 검토'])
        self.assertEqual(page._status[0], 'excel_applied')
        self.assertEqual(page.datasets.itemData(0).id, source.id)
        self.assertEqual(page.datasets.itemData(0).recipe.group_by, ('YYYYMM',))

    def test_qt_select_preview_filter_and_save(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QComboBox, QDialogButtonBox, QLineEdit, QListWidget, QPlainTextEdit
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.customer_report_page import CustomerReportPage

        page = CustomerReportPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)

        def wait():
            deadline = time.monotonic() + 15
            while page.busy and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.01)
            self.assertFalse(page.busy)
            self.assertNotEqual(page._status[0], 'error', page.status.toolTip())

        with patch('src.qt.widgets.customer_report_page.ResourcePreflight', return_value=self.engine.preflight):
            page.open_existing()
            wait()
            self.assertEqual((page.start.currentData(), page.end.currentData()), ('202601', '202602'))
            self.assertFalse(page.save_button.isEnabled())
            page.preview_button.click()
            wait()
            self.assertEqual(page.table.model().columnCount(), 26)
            self.assertTrue(page.save_button.isEnabled())

            def edit(dialog):
                name, value, *_ = dialog.findChildren(QLineEdit)
                name.setText('Retail overview')
                filter_column = dialog.findChild(QComboBox)
                filter_column.setCurrentIndex(filter_column.findData('Others'))
                value.setText('Retail')
                groups, measures = dialog.findChildren(QListWidget)
                for items, wanted in ((groups, {'YYYYMM', 'Bill To Customer'}), (measures, {'Net Sales', 'Sales Qty'})):
                    for index in range(items.count()):
                        item = items.item(index)
                        item.setCheckState(Qt.CheckState.Checked if item.text() in wanted else Qt.CheckState.Unchecked)
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
                return dialog.result()

            with patch('src.qt.widgets.customer_report_page.QDialog.exec', edit):
                page.copy.click()
                wait()
            self.assertEqual(page.datasets.currentText(), 'Retail overview')
            self.assertFalse(page.save_button.isEnabled())
            page.refresh.click()
            wait()
            self.assertEqual(page.datasets.currentText(), 'Retail overview')
            page.preview_button.click()
            wait()
            self.assertEqual(page.result.total_rows, 1)
            self.assertEqual(page.table.model().columnCount(), 4)
            statement, = page.sql_view.statements
            self.assertIn('WHERE "Others"=?', statement.sql)
            self.assertIn('GROUP BY "YYYYMM","Bill To Customer"', statement.sql)
            self.assertNotIn('Retail', statement.sql)
            self.assertNotIn('202601', statement.sql)

            def view_sql(dialog):
                editor = dialog.findChild(QPlainTextEdit)
                self.assertTrue(editor.isReadOnly())
                self.assertEqual(editor.toPlainText(), statement.sql)
                button, = [b for b in dialog.findChild(QDialogButtonBox).buttons() if b.text() == 'SQL 복사']
                button.click()
                return dialog.result()

            with (patch('src.qt.widgets.sql_view.QDialog.exec', view_sql),
                  patch('src.qt.widgets.sql_view.QApplication.clipboard') as clipboard):
                page.sql_view.view.trigger()
            clipboard.return_value.setText.assert_called_once_with(statement.sql)
            output = self.root / 'qt.csv'
            with patch('src.qt.widgets.customer_report_page.QFileDialog.getSaveFileName', return_value=(str(output), 'CSV')):
                page.save_button.click()
                wait()
            self.assertEqual(page._status[0], 'saved')
            self.assertTrue(output.is_file())

            def choose_batch(dialog):
                items = dialog.findChild(QListWidget)
                for index in range(items.count()):
                    items.item(index).setCheckState(Qt.CheckState.Checked)
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
                return dialog.result()

            with (patch('src.qt.widgets.customer_report_page.QDialog.exec', choose_batch),
                  patch('src.qt.widgets.customer_report_page.QFileDialog.getExistingDirectory', return_value=str(self.root)),
                  patch.object(page, '_show_table') as table):
                page.batch_button.click()
                wait()
            self.assertEqual(page._status, ('batch_done', {'saved': 2, 'failed': 0}))
            self.assertEqual([row[0] for row in table.call_args.args[2]], ['거래선 월간 수익성', 'Retail overview'])
            self.assertEqual([item.subject for item in page.sql_view.statements], ['profit', 'Retail overview'])
            page.end.setCurrentIndex(0)
            self.assertFalse(page.sql_view.statements)

    def test_blank_bill_to_and_partial_join_cannot_produce_a_verified_csv(self):
        import duckdb

        with duckdb.connect(str(self.store.database)) as db:
            db.execute('UPDATE dim_customer SET "Bill To Customer"=? WHERE "Ship To Customer"=?', ['', 'S01'])
        preview = preview_report(self.engine, '202601', '202601')
        self.assertEqual(preview.blank_key_rows, 1)
        self.assertFalse(preview.matches)
        target = self.root / 'blocked.csv'
        with self.assertRaisesRegex(ValueError, 'failed validation'):
            save_report_csv(self.engine, preview, target)
        self.assertFalse(target.exists())

        build_source = self.engine._build_filtered_source

        def partial_source(*args):
            sql, params = build_source(*args)
            return sql + ' AND 1=0', params

        with patch.object(self.engine, '_build_filtered_source', side_effect=partial_source):
            with self.assertRaisesRegex(ValueError, 'fact totals'):
                preview_report(self.engine, '202601', '202601')

    def test_batch_uses_saved_order_and_protects_existing_files(self):
        groups = ('YYYYMM', 'Bill To Customer')
        basic = MartRecipe('By buyer', group_by=groups, columns=groups+('Net Sales',))
        first = save_dataset(self.engine, basic)
        second = save_dataset(self.engine, replace(basic, name='TV only', filters=(('Division', 'TV'),)))
        empty = save_dataset(self.engine, replace(basic, name='No rows', filters=(('Division', 'Unknown'),)))
        same_name = save_dataset(self.engine, replace(basic, columns=groups+('COGS',)), first)
        with self.assertRaises(ReportChangedError):
            save_dataset(self.engine, basic, first)
        updated = save_dataset(self.engine, replace(basic, name='Renamed'), same_name)
        self.assertEqual((updated.id, updated.filename), (first.id, first.filename))
        with self.assertRaisesRegex(ValueError, 'changed'):
            save_dataset(self.engine, replace(basic, name='Stale edit'), first)
        (self.root / updated.filename).write_text('existing', encoding='utf-8')
        outcomes = save_report_batch(self.engine, [updated, empty, second], '202601', '202602', self.root)
        self.assertEqual([r[0] for r in outcomes], [updated.id, empty.id, second.id])
        self.assertEqual([r[1] for r in outcomes], [None, None, self.root / second.filename])
        self.assertEqual((self.root / updated.filename).read_text(encoding='utf-8'), 'existing')
        self.assertFalse((self.root / empty.filename).exists())
        self.assertEqual(list(self.root.glob('.profit-*.tmp')), [])
        recovery = self.root / 'recovery'
        recovery.mkdir()
        export = self.engine._export_query

        def abort_first(db, model, definition, scope, **flags):
            if definition.name == updated.recipe.name:
                db.execute("SELECT CAST('invalid' AS INTEGER)")
            return export(db, model, definition, scope, **flags)

        with patch.object(self.engine, '_export_query', side_effect=abort_first):
            outcomes = save_report_batch(self.engine, [updated, second], '202601', '202602', recovery)
        self.assertIn('Conversion', outcomes[0][2])
        self.assertEqual(outcomes[1][1], recovery / second.filename)
        backup = self.root / 'backup'
        self.engine.backup(backup)
        restored = self.root / 'restored'
        self.engine.restore_backup(backup, restored, self.engine.preflight)
        self.assertIn(second, report_options(MartEngine(WorkspaceStore(restored))).datasets)

    def test_a_workspace_without_others_still_supports_custom_reports(self):
        import duckdb
        from src.qt.jobs import create_qt_job_runner
        from src.qt.widgets.customer_report_page import CustomerReportPage

        groups = ('YYYYMM', 'Bill To Customer')
        original = save_dataset(self.engine, MartRecipe('Retail only', group_by=groups,
                                columns=groups+('Net Sales',), filters=(('Others', 'Retail'),)))
        with duckdb.connect(str(self.store.database)) as db:
            db.execute("DELETE FROM mart_user_values WHERE name='Others'")
            db.execute("DELETE FROM mart_user_fields WHERE name='Others'")
        options = report_options(self.engine)
        self.assertNotIn('Others', options.dimensions)
        self.assertEqual(options.datasets[0].id, 'monthly')
        self.assertTrue(preview_report(self.engine, '202601', '202602').matches)
        page = CustomerReportPage('ko', create_qt_job_runner(), self.registry)
        self.addCleanup(page.close)
        page.open_existing()
        deadline = time.monotonic() + 10
        while page.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(page.busy)
        index = page.datasets.findText('Retail only')
        self.assertGreaterEqual(index, 0)
        page.datasets.setCurrentIndex(index)
        with patch('src.qt.widgets.customer_report_page.info_dialog') as notice:
            page.edit.click()
        self.assertIn('Others', notice.call_args.args[2])
        self.assertIn(original, report_options(self.engine).datasets)
