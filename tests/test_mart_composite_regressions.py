"""Regression coverage for composite customer and ship-to keys."""
import csv
import os
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from src.mart.auto_guess import ROLE_DIM_KEY, guess_model_assignments
from src.mart import MartEngine, MartRecipe, WorkspaceStore
from src.mart.model import Dimension, MartModel, Measure
from src.mart.recipes import build_default_recipes
from src.qt.widgets.mart_model_wizard import MartModelWizardDialog

app = QApplication.instance() or QApplication([])


class CompositeRegressions(unittest.TestCase):
    def test_defaults_preserve_all_keys_for_model_and_dict(self):
        model = MartModel("m", "f", (Dimension("customer", ("customer", "ship_to")),),
                          (Measure("sales", "sales"), Measure("cost", "freight cost")),
                          "period", row_key_columns=("period", "customer", "ship_to"))
        for source in (model, asdict(model)):
            recipes = build_default_recipes(source)
            self.assertEqual(len(recipes), 3)
            for recipe in recipes:
                self.assertEqual(recipe.group_by, ("period", "customer", "ship_to"))
            self.assertIn("ship_to", recipes[2].columns)

    def test_customer_ship_to_variants_and_ambiguous_names(self):
        for customer, ship in (("Customer Code", "Ship To"), ("customer_code", "ship_to_code"),
                               ("거래선코드", "납품처코드"), ("거래처코드", "Ship-to")):
            with self.subTest(customer=customer, ship=ship):
                result = guess_model_assignments(["period", customer, ship, "sales"])
                keys = [a for a in result.assignments if a.column_name in (customer, ship)]
                self.assertEqual(len(keys), 2)
                self.assertTrue(all(a.role == ROLE_DIM_KEY for a in keys))
                self.assertEqual(keys[0].dimension_name, keys[1].dimension_name)
        result = guess_model_assignments(["period", "customer_code", "client_code", "ship_to_code"])
        ships = [a for a in result.assignments if a.column_name == "ship_to_code"]
        self.assertFalse(any(a.role == ROLE_DIM_KEY and a.dimension_name == "고객/거래처" for a in ships))

    def test_manual_changes_survive_repeated_guesses_and_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sample.csv"
            path.write_text("period,customer_code,ship_to_code,amount\n202601,C1,S1,10\n", encoding="utf-8")
            dlg = MartModelWizardDialog(None, path)
            for a in dlg.assignments:
                if a.column_name in ("customer_code", "ship_to_code"):
                    a.role, a.dimension_name = ROLE_DIM_KEY, "MyCustomer"
            for _ in range(2):
                dlg._apply_generic_auto_guess()
                self.assertEqual({a.column_name for a in dlg.assignments if a.role == ROLE_DIM_KEY and a.dimension_name == "MyCustomer"}, {"customer_code", "ship_to_code"})
            dlg.close()
            model = MartModel("original name", "f", (Dimension("MyCustomer", ("customer_code", "ship_to_code")),),
                              (Measure("renamed", "amount", unit="EUR"),), "period", row_key_columns=("period", "customer_code", "ship_to_code"))
            dlg = MartModelWizardDialog(None, path, initial_model=model)
            dlg._apply_generic_auto_guess()
            self.assertEqual({a.column_name for a in dlg.assignments if a.role == ROLE_DIM_KEY and a.dimension_name == "MyCustomer"}, {"customer_code", "ship_to_code"})
            dlg._on_finish()
            result = dlg.get_model()
            self.assertEqual(result.name, model.name)
            self.assertEqual(result.measures[0].name, "renamed")
            self.assertEqual(result.measures[0].unit, "EUR")
            dlg.close()

    def test_engine_default_and_explicit_customer_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.csv"
            source.write_text("period,customer,ship_to,amount\n202601,C1,S1,10\n202601,C1,S2,20\n", encoding="utf-8")
            model = MartModel("sales", "sales_fact", (Dimension("customer", ("customer", "ship_to")),),
                              (Measure("amount", "amount"),), "period", row_key_columns=("period", "customer", "ship_to"))
            store = WorkspaceStore(root / "ws")
            store.create()
            engine = MartEngine(store, preflight=lambda *_: {"allowed": True})
            engine.load_snapshot(model, [source], {"period": "202601"}, [source.name], complete=True)
            def rows(recipe):
                manifest = engine.create_recipe_export(recipe)
                self.assertTrue(manifest["recipe_reconciliation"]["matches"])
                with (store.root / "exports" / manifest["candidate"] / "data.csv").open(encoding="utf-8-sig", newline="") as handle:
                    return list(csv.DictReader(handle))
            default = rows(MartRecipe(name="default", mode="wide_rollup", unmapped_policy="other_bucket"))
            self.assertEqual({row["ship_to"] for row in default}, {"S1", "S2"})
            customer = rows(MartRecipe(name="customer", mode="wide_rollup", group_by=("period", "customer"), unmapped_policy="other_bucket"))
            self.assertEqual(len(customer), 1)
            self.assertNotIn("ship_to", customer[0])
