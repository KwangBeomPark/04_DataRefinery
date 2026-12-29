import csv
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from src.mart.customer_report import preview_report, report_options, save_report_csv
from src.mart.capacity import Measurement, ResourcePreflight
from src.mart.engine import DuplicateFactRowError, MartEngine, MeasurePrecisionError
from src.mart.mapping import AccountMappingEntry
from src.mart.model import Dimension, MartModel, Measure, model_from_dict
from src.mart.monthly_load import append_month, preview_month
from src.mart.new_database import prepare_new_database, sample_csv
from src.mart.recipes import MartRecipe
from src.mart.storage import WorkspaceStore


class NewDatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.registry = self.root / 'registry'
        self.source = self.root / 'source.csv'
        self.model = MartModel('매출', 'sales', (Dimension('customer', ('customer',), ('name',)),),
                               (Measure('amount', 'amount'),), 'period', (), ('invoice',),
                               source_delimiter=';')
        self.preflight = lambda *_: {'allowed': True}

    def write(self, rows):
        with self.source.open('w', encoding='utf-8-sig', newline='') as out:
            writer = csv.writer(out, delimiter=';')
            writer.writerow(['period', 'invoice', 'customer', 'name', 'amount'])
            writer.writerows(rows)

    def prepare(self, *, on_phase=None):
        preview = sample_csv(self.source, delimiter=';')
        return prepare_new_database(self.registry, '새 DB', self.model, self.source,
                                    expected_source_hash=preview['source_hash'], preflight=self.preflight, on_phase=on_phase)

    def test_publish_reconcile_reload_and_add_month(self):
        self.write([['2026-01', '1', '001', '한글', '10.25']])
        preview = sample_csv(self.source, delimiter=';')
        self.assertEqual(preview['rows'][0]['name'], '한글')
        pending = self.prepare()
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertTrue(pending.reconcile['matches'])
        self.assertEqual(pending.result['input_rows'], 1)
        target = pending.publish()
        restored = model_from_dict(json.loads((target / 'model.json').read_text(encoding='utf-8')))
        self.assertEqual(restored, self.model)
        engine = MartEngine(WorkspaceStore(target), preflight=self.preflight)
        replay = engine.load_snapshot(restored, [self.source], {'period': '2026-01'},
                                      [self.source.name], complete=True)
        self.assertFalse(replay['changed'])
        self.write([['2026-02', '2', '001', '한글', '2.50']])
        engine.load_snapshot(restored, [self.source], {'period': '2026-02'}, [self.source.name], complete=True)
        self.assertEqual(len(engine.catalog()['scopes']), 2)
        self.assertTrue(engine.reconcile()['matches'])

    def monthly_summary(self, measures, rows, mappings=()):
        """Create a database with these measures and return its built-in monthly summary."""
        self.model = replace(self.model, measures=tuple(Measure(name, name) for name in measures))
        with self.source.open('w', encoding='utf-8-sig', newline='') as out:
            writer = csv.writer(out, delimiter=';')
            writer.writerow(['period', 'invoice', 'customer', 'name', *measures])
            writer.writerows(rows)
        with prepare_new_database(self.registry, 'summary', self.model, self.source, preflight=self.preflight,
                                  expected_source_hash=sample_csv(self.source, delimiter=';')['source_hash'],
                                  account_mappings=mappings) as pending:
            engine = MartEngine(WorkspaceStore(pending.publish()), preflight=self.preflight)
        return engine, report_options(engine).datasets[0]

    def test_a_new_database_summarises_every_complete_measure(self):
        engine, summary = self.monthly_summary(
            ('quantity', 'subtotal', 'sales', 'cost', 'rebate'),
            [['2026-01', '1', '001', 'a', '1', '9', '10.50', '4', ''],
             ['2026-01', '2', '001', 'a', '2', '9', '20.25', '5', '3']],
            (AccountMappingEntry('subtotal', measure_type='subtotal_excluded'),))
        # A single blank rebate would empty the month's total and block saving the whole file.
        self.assertEqual((summary.id, summary.recipe.columns), ('monthly', ('period', 'quantity', 'sales', 'cost')))
        preview = preview_report(engine, '2026-01', '2026-01', summary)
        self.assertTrue(preview.matches)
        self.assertEqual(preview.rows, (('2026-01', Decimal('3.00'), Decimal('30.75'), Decimal('9.00')),))
        saved = save_report_csv(engine, preview, self.root / 'monthly.csv')
        self.assertEqual(saved.read_text(encoding='utf-8-sig').splitlines()[0], 'period,quantity,sales,cost')

    def test_the_summary_columns_stay_fixed_and_older_databases_keep_one(self):
        import duckdb
        engine, summary = self.monthly_summary(('sales', 'cost'), [['2026-01', '1', '001', 'a', '10', '4']])
        with self.source.open('w', encoding='utf-8-sig', newline='') as out:
            csv.writer(out, delimiter=';').writerows(
                [['period', 'invoice', 'customer', 'name', 'sales', 'cost'], ['2026-02', '2', '001', 'a', '20', '']])
        engine.load_snapshot(self.model, [self.source], {'period': '2026-02'}, [self.source.name], complete=True)
        self.assertEqual(report_options(engine).datasets[0], summary)
        with duckdb.connect(str(engine.workspace.database)) as db:
            db.execute("DELETE FROM mart_meta WHERE key='monthly_measures'")
        self.assertEqual(report_options(engine).datasets[0].recipe.columns, ('period', 'sales'))

    def test_a_database_with_blanks_everywhere_never_summarises_a_subtotal(self):
        _, summary = self.monthly_summary(('subtotal', 'sales', 'cost'), [['2026-01', '1', '001', 'a', '9', '', '']],
                                          iter([AccountMappingEntry('subtotal', measure_type='subtotal_excluded')]))
        self.assertEqual(summary.recipe.columns, ('period', 'sales'))

    def test_blanks_in_a_later_month_are_reported_before_loading(self):
        engine, summary = self.monthly_summary(
            ('sales', 'cost', 'rebate'), [['2026-01', '1', '001', 'a', '10', '4', '']])
        february = self.root / 'february.csv'
        with february.open('w', encoding='utf-8-sig', newline='') as out:
            csv.writer(out, delimiter=';').writerows(
                [['period', 'invoice', 'customer', 'name', 'sales', 'cost', 'rebate'],
                 ['2026-02', '2', '001', 'a', '20', '', ''], ['2026-02', '3', '001', 'a', '5', '1', '']])
        approval = preview_month(engine, february)
        # The rebate was never in the summary, so only the cost would block saving it.
        self.assertEqual(approval['blank_measures'], [('cost', 1)])
        append_month(engine, approval)
        self.assertEqual(report_options(engine).datasets[0], summary)
        self.assertFalse(preview_report(engine, '2026-01', '2026-02', summary).matches)
        self.assertTrue(preview_report(engine, '2026-01', '2026-01', summary).matches)

    def test_late_invalid_scope_no_visible_workspace_or_stage(self):
        for rows in ([['2026-01', '1', '1', 'a', '1'], ['', '2', '2', 'b', '2']],
                     [['2026-01', '1', '1', 'a', '1'], ['202602', '2', '2', 'b', '2']],
                     [['2026-01', '1', '1', 'a', '1'], ['2026-02', '2', '2', 'b', 'bad']]):
            with self.subTest(rows=rows):
                self.write(rows)
                with self.assertRaises(ValueError):
                    self.prepare()
                self.assertEqual(list(self.registry.iterdir()), [])
                self.assertEqual(list(self.root.glob('.mart-new-*')), [])

    def test_no_overwrite_and_source_change(self):
        self.write([['2026-01', '1', '1', 'a', '1']])
        pending = self.prepare()
        target = self.registry / '새 DB'
        target.mkdir()
        (target / 'keep').write_text('keep')
        with self.assertRaises(OSError):
            pending.publish()
        self.assertEqual((target / 'keep').read_text(), 'keep')
        pending.cleanup()
        target.rename(self.registry / 'existing')
        pending = self.prepare()
        self.write([['2026-01', '1', '1', 'a', '2']])
        with self.assertRaises(ValueError):
            pending.publish()
        pending.cleanup()
        self.assertFalse(target.exists())

    def test_decimal_failure_locates_the_source_and_retries_without_rounding(self):
        original = self.model.measures[0]
        self.model = replace(self.model, measures=(replace(original, scale=7),))
        rows = [['2026-01', '1', '1', 'a', '10.123456700'], ['2026-02', '2', '1', 'a', '42.1234567890123']]
        self.write(rows)
        before = self.source.read_bytes()
        with self.assertRaises(MeasurePrecisionError) as failure:
            self.prepare()
        issue = failure.exception
        self.assertEqual((issue.measure.column, issue.source_line, issue.integer_digits, issue.fraction_digits),
                         ('amount', 3, 2, 13))
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertEqual(list(self.root.glob('.mart-new-*')), [])
        self.model = replace(self.model, measures=(replace(original, scale=13),))
        with self.prepare() as pending:
            columns, records = pending.tables['fact_sales']
            self.assertEqual([row[columns.index('amount')] for row in records],
                             [Decimal(row[-1]) for row in rows])
            self.assertTrue(pending.reconcile['matches'])
        self.assertEqual(self.source.read_bytes(), before)

    def test_excess_integer_digits_are_reported_separately(self):
        self.model = replace(self.model, measures=(Measure('amount', 'amount', precision=6, scale=2),))
        self.write([['2026-01', '1', '1', 'a', '10000.200']])
        with self.assertRaises(MeasurePrecisionError) as failure:
            self.prepare()
        self.assertEqual((failure.exception.integer_digits, failure.exception.fraction_digits), (5, 1))

    def test_38_digit_money_loads_and_exports_exact_annual_totals(self):
        amount = "1234567890123456789012345.1234567890123"
        total = "2469135780246913578024690.2469135780246"
        self.model = replace(self.model, measures=(Measure("amount", "amount", precision=38, scale=13, unit="USD"),))
        self.write([["2026-01", "1", "001", "A", amount], ["2026-02", "2", "001", "A", amount]])
        with self.prepare() as pending:
            self.assertTrue(pending.reconcile["matches"])
            target = pending.publish()
        engine = MartEngine(WorkspaceStore(target), preflight=self.preflight)
        engine.save_account_mapping([AccountMappingEntry("amount", "amount", "100", "Amount", "Revenue")])
        for mode, column in (("wide_raw", "amount"), ("wide_rollup", "Revenue"), ("long_detail", "amount")):
            with self.subTest(mode=mode):
                manifest = engine.create_recipe_export(MartRecipe(
                    f"Annual {mode}", mode=mode, group_by=("customer",), columns=("customer", "amount"),
                ))
                recon = manifest["recipe_reconciliation"]
                self.assertTrue(recon["matches"])
                self.assertEqual(recon["total_source_amount"], total)
                path = target / "exports" / manifest["candidate"] / "data.csv"
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    self.assertEqual(next(csv.DictReader(stream))[column], total)

    def test_bad_names_and_preview_changed(self):
        self.write([['2026-01', '1', '1', 'a', '1']])
        preview = sample_csv(self.source, delimiter=';')
        for name in ('../escape', 'CON', 'LPT1.txt', 'bad.', 'a/b'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                prepare_new_database(self.registry, name, self.model, self.source,
                                     expected_source_hash=preview['source_hash'], preflight=self.preflight)
        self.write([['2026-01', '1', '1', 'a', '3']])
        with self.assertRaises(ValueError):
            prepare_new_database(self.registry, 'new', self.model, self.source,
                                 expected_source_hash=preview['source_hash'], preflight=self.preflight)

    def test_multi_scope_and_cleanup(self):
        self.write([['2026-01', '1', '1', 'a', '1'], ['2026-02', '1', '2', 'b', '2']])
        phases = []
        pending = self.prepare(on_phase=phases.append)
        self.assertEqual(phases, ['source', 'staging', 'totals'])
        self.assertEqual(pending.result['scopes_loaded'], 2)
        self.assertTrue(pending.reconcile['matches'])
        pending.cleanup()
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertEqual(list(self.root.glob('.mart-new-*')), [])

    def test_duplicate_fact_failure_reports_only_the_confirmed_scope_and_csv_lines(self):
        repeated = ['2026-01', '문서 "A"', '001', 'a', '1']
        self.write([repeated, repeated])
        with self.assertRaises(DuplicateFactRowError) as failure:
            self.prepare()
        self.assertEqual((failure.exception.period, failure.exception.source_lines), ('2026-01', (2, 3)))
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertEqual(list(self.root.glob('.mart-new-*')), [])
        rows = [repeated] + [['2026-01', str(index), '001', 'a', '1'] for index in range(999)] + [repeated]
        self.write(rows)
        with self.assertRaises(DuplicateFactRowError) as failure:
            self.prepare()
        self.assertEqual(failure.exception.source_lines, (1002,))

    def test_filtered_periods_count_only_their_rows_against_cumulative_limit(self):
        self.write([['2026-01', '1', '1', 'a', '1'], ['2026-01', '2', '1', 'a', '1'],
                    ['2026-02', '3', '2', 'b', '2']])
        available = Measurement(20 * 1024**3, 'test', 'test', datetime.now(timezone.utc))
        self.preflight = ResourcePreflight(reserve_bytes=0, space_probe=lambda _: available,
                                          memory_probe=lambda: available)
        self.preflight.profile = replace(self.preflight.profile, rows=3)
        with self.prepare() as pending:
            self.assertEqual([item['rows'] for item in pending.catalog['scopes']], [2, 1])

    def test_failed_cleanup_permanently_revokes_publication(self):
        self.write([['2026-01', '1', '1', 'a', '1']])
        pending = self.prepare()
        stage = next(self.root.glob('.mart-new-*'))
        (stage / 'workspace' / 'model.json').unlink()
        with patch('src.mart.new_database.shutil.rmtree', side_effect=PermissionError('locked')):
            with self.assertRaises(PermissionError):
                pending.cleanup()
        with self.assertRaises(ValueError):
            pending.publish()
        self.assertEqual(list(self.registry.iterdir()), [])
