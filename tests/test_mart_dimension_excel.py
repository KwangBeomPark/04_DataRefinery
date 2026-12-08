import csv
import tempfile
import unittest
from pathlib import Path

from openpyxl import load_workbook
from src.mart.model import Dimension, ExportDefinition, MartModel, Measure
from src.mart.recipes import MartRecipe
from src.mart.engine import MartEngine
from src.mart.storage import WorkspaceStore
from src.mart.dimension_excel import export_dimensions, preview_dimensions, apply_dimensions, mapping_sql


class DimensionExcelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        store = WorkspaceStore(self.root / 'workspace')
        store.create()
        self.engine = MartEngine(store, preflight=lambda *_: {'allowed': True})
        self.model = MartModel('Sales', 'sales', (Dimension('customer', ('customer', 'ship_to'), ('name',), 'period'),),
                               (Measure('amount', 'amount', 10, 2, 'USD', kind='cost'),), 'period', ('entity',), ('invoice',))
        self.load('2026-01', [('001', '02', '1')])

    def load(self, period, entries):
        path = self.root / (period + '.csv')
        with path.open('w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['period', 'entity', 'invoice', 'customer', 'ship_to', 'name', 'amount'])
            for i, (customer, ship, amount) in enumerate(entries):
                writer.writerow([period, 'A', str(i), customer, ship, 'name', amount])
        self.engine.load_snapshot(self.model, [path], {'period': period, 'entity': 'A'}, [path.name], complete=True)

    def workbook(self, path, edit):
        book = load_workbook(path)
        edit(book['Members'])
        book.save(path)
        book.close()

    def test_round_trip_and_new_only_and_export(self):
        path = self.root / 'exchange.xlsx'
        export_dimensions(self.engine, 'customer', path)
        self.workbook(path, lambda s: (s.cell(1, 5, '관리채널'), s.cell(2, 5, '직영')))
        preview = preview_dimensions(self.engine, path)
        self.assertEqual(preview['changes'][0]['key'], ['001', '02'])
        self.assertEqual(preview['after_nonempty'], 1)
        apply_dimensions(self.engine, path, preview)
        self.assertTrue(apply_dimensions(self.engine, path, preview)['retried'])
        blank = self.root / 'blank.xlsx'
        export_dimensions(self.engine, 'customer', blank)
        self.workbook(blank, lambda s: setattr(s.cell(2, 5), 'value', None))
        blank_preview = preview_dimensions(self.engine, blank)
        self.assertEqual(blank_preview['changes'], [])
        self.assertEqual(tuple(mapping_sql(blank_preview)), ())
        apply_dimensions(self.engine, blank, blank_preview)
        self.assertEqual(self.engine.sample()['rows'][0]['관리채널'], '직영')
        candidate = self.engine.create_export(ExportDefinition('group', ('관리채널', 'amount'), group_by=('관리채널',), filters=(('관리채널', '직영'),)))
        self.assertEqual(candidate['rows'], 1)
        candidate = self.engine.create_recipe_export(MartRecipe(
            'by user attribute', mode='wide_rollup', group_by=('관리채널',),
            filters=(('관리채널', '직영'),), unmapped_policy='other_bucket',
        ))
        self.assertEqual(candidate['rows'], 1)
        self.assertTrue(self.engine.reconcile()['matches'])
        self.load('2026-02', [('001', '02', '2'), ('003', '04', '3')])
        newfile = self.root / 'new.xlsx'
        self.assertEqual(export_dimensions(self.engine, 'customer', newfile, True)['rows'], 1)
        book = load_workbook(newfile, data_only=True)
        self.assertEqual([book['Members'].cell(2, i).value for i in (2, 3)], ['003', '04'])
        book.close()

    def test_reject_formula_no_cache_stale_and_changed_key(self):
        p = self.root / 'test.xlsx'
        export_dimensions(self.engine, 'customer', p)
        self.workbook(p, lambda s: (s.cell(1, 5, 'new'), s.cell(2, 5, '=VLOOKUP(A2,A2:B2,2,FALSE)')))
        with self.assertRaisesRegex(ValueError, '수식 결과'):
            preview_dimensions(self.engine, p)
        self.workbook(p, lambda s: (s.cell(2, 5, 'x'), s.cell(2, 2, 'wrong')))
        with self.assertRaisesRegex(ValueError, '키'):
            preview_dimensions(self.engine, p)
        self.workbook(p, lambda s: s.cell(2, 2, '001'))
        approval = preview_dimensions(self.engine, p)
        self.workbook(p, lambda s: s.cell(2, 5, 'changed'))
        with self.assertRaisesRegex(ValueError, '미리보기'):
            apply_dimensions(self.engine, p, approval)
        self.assertEqual(self.engine.catalog()['revision'], 1)
