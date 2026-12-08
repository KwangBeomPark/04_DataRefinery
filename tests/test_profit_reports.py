from decimal import Decimal
import csv
from pathlib import Path
import tempfile

import unittest

from src.mart.profit_reports import (
    build_profit_report_recipes,
    compare_profit_outputs,
    reconcile_cost_rows,
    suggest_report_role,
)
from src.mart import Dimension, MartEngine, MartModel, Measure, WorkspaceStore
from src.mart.mapping import suggest_mapping_entries


class ProfitReportTests(unittest.TestCase):
    def test_engine_aggregates_group_and_blocks_control_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = WorkspaceStore(root / "workspace")
            store.create()
            engine = MartEngine(store, preflight=lambda *_: {"allowed": True})
            roles = {
                "sales": "kpi", "operating profit": "kpi", "qty": "quantity",
                "material cost": "cost", "freight": "cost", "total cost": "cost_control",
            }
            model = MartModel(
                "Example", "pnl", (Dimension("Customer", ("customer", "ship_to")),),
                tuple(Measure(f"m{i}", col, 15, 2, "QTY" if col == "qty" else "USD")
                      for i, col in enumerate(roles)),
                "month", row_key_columns=("invoice",),
            )
            path = root / "source.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["month", "customer", "ship_to", "invoice", *roles])
                writer.writerows([
                    ("2026-01", "001", "01", "x", 600, 90, 3, 360, 30, 390),
                    ("2026-01", "001", "01", "y", 400, 60, 2, 240, 20, 260),
                ])
            engine.load_snapshot(model, [path], {"month": "2026-01"}, [path.name], complete=True)
            engine.save_account_mapping(suggest_mapping_entries(model))
            groups = ("month", "customer", "ship_to")
            recipes = build_profit_report_recipes(model, roles, groups)
            manifests, summary, detail, controls, subtotals, match = compare_profit_outputs(
                engine, recipes, ("total cost",),
            )
            self.assertTrue(match)
            self.assertEqual(len(summary), 1)
            self.assertEqual(Decimal(summary[0]["sales"]), Decimal(1000))
            self.assertEqual(Decimal(summary[0]["qty"]), Decimal(5))
            self.assertEqual({r["source_column"] for r in detail}, {"material cost", "freight"})
            self.assertEqual(controls[0][-3:], (Decimal(650), Decimal(650), Decimal(0)))
            self.assertEqual(subtotals["total cost"][0][-1], Decimal(0))
            engine.approve_export(manifests[0]["candidate"], "Tester")
            engine.approve_export(manifests[1]["candidate"], "Tester")
            with self.assertRaisesRegex(ValueError, "comparison only"):
                engine.approve_export(manifests[2]["candidate"], "Tester")
    def test_explicit_paired_recipes_and_group_reconciliation(self):
        model = {"period_column": "month", "measures": [
            {"column": name} for name in ("sales", "operating profit", "qty", "material cost", "freight", "total cost", "rate")
        ]}
        roles = {"sales": "kpi", "operating profit": "kpi", "qty": "quantity", "material cost": "cost", "freight": "cost", "total cost": "cost_control", "rate": "exclude"}
        summary, detail, control = build_profit_report_recipes(model, roles, ("month", "ship_to"))
        assert summary.columns == ("month", "ship_to", "sales", "operating profit", "qty")
        assert detail.measures == ("material cost", "freight")
        assert control.columns == ("month", "ship_to", "material cost", "freight", "total cost")
        result = reconcile_cost_rows(
            [{"month": "2026-01", "ship_to": "A", "material cost": "10", "freight": "2"}, {"month": "2026-01", "ship_to": "B", "material cost": "4", "freight": "0"}],
            [{"month": "2026-01", "ship_to": "A", "amount": "10"}, {"month": "2026-01", "ship_to": "A", "amount": "2"}],
            ("month", "ship_to"), ("material cost", "freight"))
        assert result == [("2026-01", "A", Decimal(12), Decimal(12), Decimal(0)), ("2026-01", "B", Decimal(4), Decimal(0), Decimal(4))]
        with self.assertRaisesRegex(ValueError, "누락"):
            build_profit_report_recipes(model, {}, ("month", "ship_to"))


    def test_suggestions_keep_profit_and_rates_separate(self):
        assert suggest_report_role("영업이익", "subtotal_excluded") == "kpi"
        assert suggest_report_role("원가계", "subtotal_excluded") == "cost_control"
        assert suggest_report_role("수량", "non_monetary") == "quantity"
        assert suggest_report_role("매출 비율", "non_monetary") == "exclude"
        assert suggest_report_role("unknown") == "unassigned"
