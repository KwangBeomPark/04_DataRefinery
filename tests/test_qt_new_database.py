import csv
import json
import os
import time
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest

from src.mart.engine import MartEngine
from src.mart.model import model_from_dict
from src.mart.storage import WorkspaceStore
from src.qt.app import create_or_get_app
from src.qt.jobs import create_qt_job_runner
from src.qt.widgets.new_database_page import CLASSIFY, DIMENSIONS, FACT, GRAIN, NATURAL_KEYS, REVIEW, SOURCE, NewDatabasePage


class NewDatabasePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_or_get_app()

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "workspaces"
        self.source = self.root.parent / "sample.csv"
        self.make_source(self.source, "2026-01")
        self.page = NewDatabasePage("ko", create_qt_job_runner(), self.root)
        self.addCleanup(self.dispose_page, self.page)
        self.page.resize(1248, 650)
        self.page.show()

    @staticmethod
    def make_source(path, month):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["month", "customer", "ship_to", "model", "category", "sales", "cost", "quantity"])
            writer.writerows([
                [month, "001", "001", "0007", "TV", "1000.50", "650.00", "5"],
                [month, "001", "002", "0007", "TV", "800.25", "510.00", "4"],
            ])

    @staticmethod
    def dispose_page(page):
        page.discard_check()
        page.close()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)

    def wait(self, page=None):
        page = page or self.page
        deadline = time.monotonic() + 10
        while page.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(page.busy, "Background verification did not finish")

    def select(self, *columns):
        self.page._clear_checked_columns()
        if self.page.step == DIMENSIONS and any(
            self.page.table.isColumnHidden(self.page.columns.index(column)) for column in columns
        ):
            self.page.purpose_filter.setCurrentIndex(self.page.purpose_filter.findData("all_columns"))
        for column in columns:
            self.click_header(column)

    def click_header(self, column, modifiers=Qt.KeyboardModifier.NoModifier, *, checkbox=False):
        header = self.page.table.horizontalHeader()
        index = self.page.columns.index(column)
        self.assertFalse(self.page.table.isColumnHidden(index), column)
        self.page.table.scrollTo(self.page.table.model().index(0, index))
        x = header.sectionSize(index) // 2 if checkbox else 13
        y = 10 if checkbox else header.height() // 2
        point = QPoint(header.sectionViewportPosition(index) + x, y)
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, modifiers, pos=point)

    def assign(self, role, columns, dimension=None, unit=None):
        page = self.page
        self.select(*columns)
        page.role.setCurrentIndex(page.role.findData(role))
        if dimension:
            index = page.target.findData(dimension)
            page.target.setCurrentIndex(index if index >= 0 else page.target.findData(None))
        if unit:
            page.unit.setCurrentIndex(page.unit.findData(unit))
            page.currency.setText("USD")
        with patch("src.qt.widgets.new_database_page.QInputDialog.getText", return_value=(dimension, True)):
            page.apply.click()

    def build_model_in_ui(self):
        page = self.page
        page.open_source(self.source)
        self.wait()
        self.assertEqual(page.table.item(0, 3).text(), "0007")
        page.name.setText("Profit")
        self.suggest_and_confirm_classification()
        for column in ("month", "customer", "ship_to", "model"):
            self.click_header(column)
        page.set_key.click()
        page.next.click()
        self.assertEqual(page.step, DIMENSIONS)
        self.assign("period", ["month"])
        self.assign("group_dimension", ["customer", "ship_to"], "Customer")
        self.assign("group_dimension", ["model", "category"], "Model")
        page.next.click()
        self.confirm_natural("Customer", "customer", "ship_to")
        self.confirm_natural("Model", "model")
        page.next.click()
        self.assertEqual(page.step, FACT)
        self.assign("measure", ["sales", "cost"], unit="unit_value")
        self.assign("measure", ["cost"], unit="unit_cost")
        self.assign("measure", ["quantity"], unit="unit_quantity")

    def confirm_natural(self, name, *columns):
        page = self.page
        self.assertEqual(page.step, NATURAL_KEYS)
        page.key_dimension.setCurrentIndex(page.key_dimension.findData(name))
        checked = set(page._stage_checks())
        for column in page.columns:
            if (column in checked) != (column in columns):
                self.click_header(column)
        page.confirm_natural.click()

    def suggest_and_confirm_classification(self):
        page = self.page
        page.next.click()
        self.assertEqual(page.step, CLASSIFY)
        page.suggest_purposes.click()
        page.next.click()
        self.assertEqual(page.step, GRAIN, page.status.toolTip())

    def test_first_load_uses_the_saved_contract_for_a_second_period(self):
        self.build_model_in_ui()
        page = self.page
        self.assertFalse(page.name.isReadOnly())
        page.name.setText("월간 수익성")
        self.assertEqual(page.file_label.toolTip(), str(self.source))
        self.assertGreater(page.table.height(), 400)
        self.assertEqual(page._unassigned(), [])
        page.save.click()
        restored = NewDatabasePage("en", create_qt_job_runner(), self.root)
        self.addCleanup(self.dispose_page, restored)
        restored.restore_draft()
        self.wait(restored)
        self.assertEqual(restored._model(), page._model())
        page.next.click()
        self.assertEqual(page.step, REVIEW)
        self.assertEqual((page.sql_view.text(), page.sql_view.view.text()), ('더보기', 'SQL 보기'))
        planned = tuple(page._planned_sql())
        self.assertTrue(any('PRIMARY KEY(scope,row_key)' in item.sql for item in planned))
        self.assertFalse(page.sql_view.statements)
        self.assertTrue(page.name.isReadOnly())
        page.table_choice.setCurrentIndex(page.table_choice.findData("dimension:Model"))
        self.assertEqual(page.table.rowCount(), 1)
        self.assertEqual(page.table.item(0, 0).text(), "0007")
        self.assertFalse((self.root / "월간 수익성").exists())
        page.next.click()
        self.wait()
        self.assertIsNotNone(page.pending, page.status.toolTip())
        self.assertTrue(set(planned) <= page.sql_view.statements.keys())
        self.assertEqual(page.sql_view.stage, 'first_check')
        self.assertIn('fact_load', {item.purpose for item in page.sql_view.statements})
        self.assertIn("첫 자료 넣기 가능", page.progress.text())
        self.assertFalse((self.root / "월간 수익성").exists())
        self.assertTrue(page.pending.reconcile["matches"])
        self.assertIn("sk", page.pending.tables["dim_Model"][0])
        # The comparison with the source opens by itself, before the first load.
        self.assertEqual(page.table_choice.currentData(), "totals")
        self.assertIn("행 수와 합계가 원본과 같습니다", page.help.text())
        self.assertEqual(page.table.rowCount(), 4)
        self.assertEqual(page.table.item(1, 1).text(), "sales (USD)")
        self.assertEqual(page.table.item(1, 2).text(), "1800.75")
        self.assertEqual(page.table.item(1, 3).text(), "1800.75")
        page.next.click()
        self.wait()
        self.assertIsNotNone(page.result, page.status.toolTip())
        self.assertTrue(set(planned) <= page.sql_view.statements.keys())
        self.assertIn("첫 자료 넣기 완료", page.progress.text())
        self.assertEqual(page.status.text(), "이 PC에 저장했습니다")
        page.resize(1100, 650)
        self.app.processEvents()
        self.assertEqual(page.status.toolTip(), str(self.root / "월간 수익성"))
        page.apply_language("en")
        self.assertEqual(page.status.text(), "Saved on this PC")
        page.apply_language("ko")
        store = WorkspaceStore(self.root / "월간 수익성")
        selected = []
        page.structure_requested.connect(selected.append)
        page.open_structure.click()
        self.assertEqual(selected, [store.root])
        reports, months = [], []
        page.report_requested.connect(reports.append)
        page.month_requested.connect(months.append)
        self.assertEqual(page.next.text(), "이 자료로 보고서 보기")
        page.next.click()
        page.add_month.click()
        self.assertEqual((reports, months), ([store.root], [store.root]))
        self.assertIsNotNone(page.result)
        expected = page._model()
        saved = model_from_dict(json.loads((store.root / "model.json").read_text(encoding="utf-8")))
        self.assertEqual(expected, saved)
        self.assertEqual(saved.dimensions[0].key_columns, ("customer", "ship_to"))
        self.assertEqual([m.unit for m in saved.measures], ["USD", "USD", "qty"])
        self.assertEqual([m.kind for m in saved.measures], ["value", "cost", "quantity"])

        february = self.source.with_name("february.csv")
        self.make_source(february, "2026-02")
        engine = MartEngine(store, preflight=lambda *_: {"allowed": True})
        engine.load_snapshot(saved, [february], {"month": "2026-02"}, [february.name], complete=True)
        self.assertEqual(len(engine.catalog()["scopes"]), 2)
        self.assertTrue(engine.reconcile()["matches"])
        self.assertEqual(engine.sample()["rows"][2]["model"], "0007")
        with patch("src.qt.widgets.new_database_page.choose_file_dialog", return_value="") as choose:
            page.again.click()
        choose.assert_called_once()
        self.assertEqual((page.step, page.result, page.sample), (SOURCE, None, None))
        self.assertTrue(page.again.isHidden())

    def test_draft_opened_after_a_full_check_never_publishes_the_checked_design(self):
        self.build_model_in_ui()
        page = self.page
        page.name.setText("Draft B")
        page.save.click()
        page.name.setText("Checked A")
        page.next.click()
        page.next.click()
        self.wait()
        self.assertIsNotNone(page.pending, page.status.toolTip())
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.restore_draft()
        self.wait()
        self.assertEqual(page.name.text(), "Draft B")
        self.assertIsNone(page.pending)
        page.next.click()
        self.wait()
        self.assertEqual(page.step, REVIEW)
        self.assertFalse((self.root / "Checked A").exists())
        self.assertEqual(list(self.root.parent.glob(".mart-new-*")), [])

    def test_unreadable_draft_after_a_full_check_keeps_the_design_and_its_error(self):
        self.build_model_in_ui()
        page = self.page
        page.save.click()
        page.next.click()
        page.next.click()
        self.wait()
        self.assertIsNotNone(page.pending, page.status.toolTip())
        self.source.unlink()
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.restore_draft()
        self.wait()
        self.assertEqual(page.step, FACT)
        self.assertIsNone(page.pending)
        self.assertEqual(len(page.measures), 3)
        self.assertIn(self.source.name, page.status.toolTip())

    def test_start_new_keeps_unfinished_work(self):
        self.build_model_in_ui()
        with patch("src.qt.widgets.new_database_page.choose_file_dialog") as choose:
            self.page.start_new()
        choose.assert_not_called()
        self.assertEqual(self.page.step, FACT)
        self.assertEqual(len(self.page.measures), 3)

    def test_unassigned_columns_and_stale_source_block_first_load(self):
        self.build_model_in_ui()
        page = self.page
        self.assign("clear", ["cost"])
        self.assertFalse(page.next.isEnabled())
        self.assertIn("숫자 열 2/3개 설정", page.progress.text())
        page.next.click()
        self.assertEqual(page.step, FACT)
        page.unassigned.click()
        self.assertEqual(page._selected_columns(), ("cost",))
        self.assign("measure", ["cost"], unit="unit_cost")
        self.assertTrue(page.next.isEnabled())
        page.next.click()
        self.make_source(self.source, "2026-02")
        page.next.click()
        self.wait()
        self.assertIsNone(page.pending)
        self.assertTrue(page.review_error.isVisible())
        self.assertIn("오류 상세 보기", page.review_error_action.text())
        self.assertEqual(page.next.text(), page.t("verify"))
        self.assertFalse((self.root / "Profit").exists())

    def test_usd_bulk_warning_preserves_quantity_until_confirmed(self):
        self.build_model_in_ui()
        page = self.page
        self.select("sales", "cost", "quantity")
        page.unit.setCurrentIndex(page.unit.findData("unit_value"))
        page.currency.setText("USD")
        self.assertIn("선택 3열 · 금액 · USD", page.fact_summary.text())
        self.assertIn("수량 후보 1열", page.fact_summary.text())
        self.assertIn("기존 유형 변경 2열", page.fact_summary.text())
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=False) as prompt:
            page.apply.click()
        prompt.assert_called_once()
        self.assertEqual(page.measures["quantity"].unit, "qty")
        self.assertEqual(page.measures["cost"].kind, "cost")
        self.click_header("quantity")
        self.assertIn("기존 유형 변경 1열", page.fact_summary.text())
        with patch("src.qt.widgets.new_database_page.confirm_dialog") as prompt:
            page.apply.click()
        prompt.assert_not_called()
        self.assertEqual(page.measures["sales"].unit, "USD")
        self.assertEqual(page.measures["cost"].kind, "value")
        self.assertEqual(page.measures["quantity"].unit, "qty")
        self.select("quantity")
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.apply.click()
        self.assertEqual(page.measures["quantity"].unit, "USD")

    def test_sample_duplicate_rows_are_comparable_and_block_after_period_assignment(self):
        self.source.write_text(
            "month,customer,ship_to,model,category,sales,cost,quantity\n"
            "2026-01,001,001,0007,TV,100,65,5\n"
            "2026-01,001,001,0007,TV,80,51,4\n"
            "2026-01,001,002,0007,TV,90,60,3\n",
            encoding="utf-8",
        )
        page = self.page
        page.open_source(self.source)
        self.wait()
        self.suggest_and_confirm_classification()
        for column in ("month", "customer", "ship_to", "model"):
            self.click_header(column)
        page.set_key.click()
        self.assertTrue(page.next.isEnabled())
        page.grain_duplicate_rows.click()
        self.assertEqual([page.table.isRowHidden(index) for index in range(3)], [False, False, True])
        page.next.click()
        self.assertTrue(all(not page.table.isRowHidden(index) for index in range(3)))
        self.assertEqual(page.step, DIMENSIONS)
        self.assign("period", ["month"])
        self.assign("group_dimension", ["customer", "ship_to"], "Customer")
        self.assign("group_dimension", ["model", "category"], "Model")
        self.assertFalse(page.next.isEnabled())
        self.assertIn("같은 기간에 동일 조합 1개", page.progress.text())
        page.grain_duplicate_rows.click()
        self.assertEqual(page.step, GRAIN)
        self.assertTrue(page.table.isRowHidden(2))

    def test_matching_keys_in_separate_periods_can_proceed_with_legacy_row_key(self):
        self.source.write_text(
            "month,customer,ship_to,model,category,sales,cost,quantity\n"
            "2026-01,001,001,0007,TV,100,65,5\n"
            "2026-02,001,001,0007,TV,80,51,4\n",
            encoding="utf-8",
        )
        self.build_model_in_ui()
        page = self.page
        page.previous.click()
        page.previous.click()
        self.assertEqual(page.step, DIMENSIONS)
        page.row_keys = tuple(column for column in page.row_keys if column != page.period_column)
        page._refresh()
        self.assertEqual(page.period_column, "month")
        self.assertNotIn("month", page.row_keys)
        self.assertFalse(page.grain_duplicate_rows.isVisible())
        self.assertTrue(page.next.isEnabled())

    def test_review_duplicate_beyond_sample_reports_source_line_and_returns_to_grain(self):
        with self.source.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["month", "customer", "ship_to", "model", "category", "sales", "cost", "quantity"])
            rows = [["2026-01", "001", f"{index:03}", "0007", "TV", "10", "6", "1"] for index in range(61)]
            writer.writerows([*rows, rows[-1]])
        self.build_model_in_ui()
        page = self.page
        page.next.click()
        self.assertEqual(page.step, REVIEW)
        self.assertIn("검사 대기", page.progress.text())
        page.next.click()
        self.assertIn("검사 중", page.progress.text())
        self.assertFalse(page.next.isEnabled())
        self.wait()
        self.assertIn("수정 필요", page.progress.text())
        self.assertIn("2026-01", page.review_error.text())
        self.assertIn("62, 63", page.review_error.text())
        page.review_error_action.click()
        self.assertEqual(page.step, GRAIN)
        self.assertEqual(page.period_column, "month")
        self.assertEqual(set(page.measures), {"sales", "cost", "quantity"})
        self.assertIsNone(page.pending)
        self.assertIn("62, 63", page.status.toolTip())

    def test_review_missing_dimension_key_returns_to_its_natural_key(self):
        with self.source.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["month", "customer", "ship_to", "model", "category", "sales", "cost", "quantity"])
            writer.writerows([
                ["2026-01", "001", f"{index:03}", "0007", "TV" if index < 60 else "", "10", "6", "1"]
                for index in range(61)
            ])
        self.build_model_in_ui()
        page = self.page
        page.previous.click()
        self.confirm_natural("Model", "category")
        page.next.click()
        page.next.click()
        page.next.click()
        self.wait()
        self.assertIn("CSV 62번째 줄", page.review_error.text())
        page.review_error_action.click()
        self.assertEqual(page.step, NATURAL_KEYS)
        self.assertEqual(page.key_dimension.currentData(), "Model")
        self.assertIn("category", page.status.toolTip())

    def test_sample_scale_is_a_form_suggestion_until_applied(self):
        self.source.write_text(
            "month,customer,ship_to,model,category,sales,cost,quantity\n"
            "2026-01,001,001,0007,TV,1000.1234567800,650.1234567890123,5\n",
            encoding="utf-8",
        )
        self.build_model_in_ui()
        page = self.page
        self.select("sales", "cost")
        page.unit.setCurrentIndex(page.unit.findData("unit_value"))
        self.assertEqual(page.scale.currentIndex(), 2)
        self.assertIn("소수 13자리", page.fact_scale_suggestion.text())
        page.fact_scale_suggestion.click()
        self.assertEqual(page.scale.currentIndex(), 13)
        self.assertEqual((page.measures["sales"].scale, page.measures["cost"].scale), (2, 2))
        page.apply.click()
        self.assertEqual((page.measures["sales"].scale, page.measures["cost"].scale), (13, 13))
        self.assertEqual((page.measures["sales"].precision, page.measures["cost"].precision), (38, 38))
        self.assertEqual(page.measures["quantity"].scale, 0)
        self.assertEqual(page.measures["quantity"].precision, 18)
        self.select("sales")
        self.assertIn("소수 8자리", page.fact_scale_suggestion.text())

    def test_old_draft_uses_38_digits_for_money_and_keeps_its_scale_and_roles(self):
        self.source.write_text(
            "month,customer,ship_to,model,category,sales,cost,quantity\n"
            "2026-01,001,001,0007,TV,1234567890123456789012345.1234567890123,650.12,5\n",
            encoding="utf-8",
        )
        self.build_model_in_ui()
        page = self.page
        page.scale.setCurrentIndex(13)
        self.assign("measure", ["sales"], unit="unit_subtotal")
        page.save_draft()
        draft = json.loads(page.draft_path.read_text(encoding="utf-8"))
        for measure in draft["model"]["measures"]:
            measure["precision"] = 18
        page.draft_path.write_text(json.dumps(draft), encoding="utf-8")
        original_draft = page.draft_path.read_bytes()

        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.restore_draft()
        self.wait()
        self.assertEqual(page.step, FACT)
        self.assertIn("금액 열 2개", page.status.toolTip())
        self.assertEqual(page.draft_path.read_bytes(), original_draft)
        self.assertEqual((page.measures["sales"].precision, page.measures["sales"].scale), (38, 13))
        self.assertEqual((page.measures["cost"].precision, page.measures["cost"].kind), (38, "cost"))
        self.assertEqual((page.measures["quantity"].precision, page.measures["quantity"].scale), (18, 0))
        self.assertEqual(page.subtotals, {"sales"})
        page.next.click()
        page.table_choice.setCurrentIndex(page.table_choice.findData("measure_list"))
        self.assertEqual(page.table.horizontalHeaderItem(4).text(), "총 자릿수")
        width = {page.table.item(i, 0).text(): page.table.item(i, 4).text() for i in range(page.table.rowCount())}
        self.assertEqual(width, {"sales": "38", "cost": "38", "quantity": "18"})
        page.next.click()
        self.wait()
        self.assertTrue(page.pending.reconcile["matches"])

    def test_legacy_qty_unit_is_not_widened_when_kind_is_missing(self):
        self.build_model_in_ui()
        page = self.page
        page.save_draft()
        draft = json.loads(page.draft_path.read_text(encoding="utf-8"))
        quantity = next(measure for measure in draft["model"]["measures"] if measure["column"] == "quantity")
        quantity.pop("kind")
        page.draft_path.write_text(json.dumps(draft), encoding="utf-8")
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.restore_draft()
        self.wait()
        self.assertEqual((page.measures["quantity"].unit, page.measures["quantity"].precision), ("qty", 18))

    def test_precision_error_guides_batch_adjustment_without_resetting_roles(self):
        self.source.write_text(
            "month,customer,ship_to,model,category,sales,cost,quantity\n"
            "2026-01,001,001,0007,TV,1000.12345678,650.1234567890123,5\n",
            encoding="utf-8",
        )
        before = self.source.read_bytes()
        page = self.page
        page.scale.setCurrentIndex(7)
        self.build_model_in_ui()
        self.assign("measure", ["sales"], unit="unit_subtotal")
        self.assign("measure", ["cost"], unit="unit_cost")
        page.measures["sales"] = replace(page.measures["sales"], precision=22)
        page.next.click()
        page.next.click()
        self.wait()
        self.assertIsNone(page.pending)
        self.assertTrue(page.precision_message.isVisible())
        self.assertIn("소수 8자리", page.precision_message.text())
        self.assertIn("CSV 2번째 줄", page.precision_message.text())
        self.assertIn("2열", page.scale_suggestions.text())
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=False):
            page.scale_suggestions.click()
        self.assertEqual(page.measures["sales"].scale, 7)
        self.assertEqual(page.step, REVIEW)
        page.precision_adjust.click()
        self.assertEqual(page.step, FACT)
        self.assertEqual(page._selected_columns(), ("sales",))
        self.assertEqual(page.unit.currentData(), "unit_subtotal")
        self.assertEqual(page.currency.text(), "USD")
        self.assertEqual(page.scale.currentIndex(), 8)
        self.assertEqual(page.measures["sales"].scale, 7)
        page.apply.click()
        self.assertEqual((page.measures["sales"].precision, page.measures["sales"].scale), (38, 8))
        page.next.click()
        page.next.click()
        self.wait()
        self.assertIn("1열", page.scale_suggestions.text())
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.scale_suggestions.click()
        self.assertEqual(page.step, FACT)
        self.assertEqual({column: (m.scale, m.unit, m.kind) for column, m in page.measures.items()},
                         {"cost": (13, "USD", "cost"), "quantity": (0, "qty", "quantity"), "sales": (8, "USD", "value")})
        self.assertEqual(page.subtotals, {"sales"})
        page.next.click()
        page.next.click()
        self.wait()
        self.assertTrue(page.pending.reconcile["matches"])
        self.assertEqual(self.source.read_bytes(), before)

    def test_excel_unicode_source_preserves_columns_and_codes(self):
        self.source.write_text("month\tmodel\tsales\n2026-01\t0007\t10\n", encoding="utf-16")
        self.page.open_source(self.source)
        self.wait()
        self.assertEqual(self.page.columns, ("month", "model", "sales"))
        self.assertEqual(self.page.table.item(0, 1).text(), "0007")

    def test_database_name_is_separate_from_source_and_preserves_user_edits(self):
        page = self.page
        self.assertEqual(page.name_label.text(), "DB 이름")
        self.assertEqual(page.source_file_label.text(), "원본 파일")
        page.open_source(self.source)
        self.wait()
        self.assertEqual(page.name.text(), self.source.stem)
        page.name.setText("My database")
        other = self.source.with_name("replacement.csv")
        self.make_source(other, "2026-02")
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.open_source(other)
            self.wait()
        self.assertEqual(page.name.text(), "My database")
        self.assertEqual(page.file_label.toolTip(), str(other))
        page.next.click()
        self.assertFalse(page.name.isReadOnly())

    def test_shift_checks_visible_range_and_ctrl_toggles_one_column(self):
        page = self.page
        page.open_source(self.source)
        self.wait()
        page.next.click()
        self.assertEqual(page.step, CLASSIFY)
        self.click_header("month", checkbox=True)
        self.click_header("model", Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(page._selected_columns(), ("month", "customer", "ship_to", "model"))
        self.click_header("customer", Qt.KeyboardModifier.ControlModifier, checkbox=True)
        self.assertEqual(page._selected_columns(), ("month", "ship_to", "model"))

        page.column_search.setText("o")
        self.click_header("cost", Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(page._selected_columns(), ("month", "ship_to", "model", "cost"))
        page.clear_checks.click()
        self.click_header("month", Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(page._selected_columns(), ("month",))
        self.click_header("cost", Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(page._selected_columns(), ("month", "customer", "ship_to", "model", "category", "cost"))
        self.assertFalse(page.purposes)

        page.column_search.clear()
        page.suggest_purposes.click()
        self.click_header("month")
        page.next.click()
        self.assertEqual(page.step, GRAIN)
        self.click_header("model", Qt.KeyboardModifier.ShiftModifier, checkbox=True)
        self.assertEqual(page.source_header.checked_sections, {page.columns.index("model")})
        self.assertFalse(page.row_keys)

    def test_grain_uses_headers_and_marks_only_confirmed_columns(self):
        page = self.page
        page.open_source(self.source)
        self.wait()
        self.suggest_and_confirm_classification()
        self.click_header("month")
        self.click_header("customer")
        self.click_header("model")
        self.assertEqual(page.source_header.checked_sections, {0, 1, 3})
        self.assertEqual(page.row_keys, ())
        page.set_key.click()
        self.assertTrue(page.grain.toolTip().startswith("한 행을 구분하는 열 : "))
        self.assertIn("표본 2행 · 중복 조합 1개", page.grain_check.text())

        self.click_header("ship_to")
        page.set_key.click()
        self.assertEqual(page.row_keys, ("month", "customer", "ship_to", "model"))
        self.assertIn("중복 조합 0개", page.grain_check.text())
        self.click_header("category")
        self.assertEqual(page.source_header.checked_sections, {0, 1, 2, 3, 4})
        self.assertFalse(page.next.isEnabled())
        self.assertIn("한 행을 구분하는 열 확정", page.progress.text())
        page.next.click()
        self.assertEqual(page.step, GRAIN)
        page.save.click()
        self.assertFalse(page.draft_path.exists())
        self.click_header("category")
        page.next.click()
        self.assertEqual(page.step, DIMENSIONS)
        self.assertFalse(page.next.isEnabled())
        self.assertIn("기간 열 지정", page.progress.text())
        page.next.click()
        self.assertEqual(page.role.currentData(), "period")
        self.assertIn("이미 넣은 달", page.help.text())
        self.assertIn("기간을 지정해야 다음 단계로", page.help.text())
        self.assertEqual(page._model().period_column, "")
        self.assign("period", ["category"])
        self.assertEqual(page._model().period_column, "")
        self.assign("period", ["month"])
        self.assertEqual(page._model().period_column, "month")
        self.assertIn("기간 열", page.table.horizontalHeaderItem(0).text())
        self.assertEqual(page.table.item(0, 0).background().color().name(), "#fff0ca")
        self.assign("period", ["model"])
        self.assertEqual(page.table.item(0, 3).background().color().name(), "#fff0ca")
        self.assertEqual(page.table.item(0, 0).background().style(), Qt.BrushStyle.NoBrush)

    def test_reassigning_period_preserves_the_grain_from_an_older_draft(self):
        self.build_model_in_ui()
        self.page.save_draft()
        data = json.loads(self.page.draft_path.read_text(encoding="utf-8"))
        data["version"] = 1
        data["step"] = 2
        del data["purposes"]
        del data["subtotals"]
        data["model"]["row_key_columns"].remove("month")
        data["model"]["dimensions"][0]["key_columns"].remove("ship_to")
        self.page.open_source(self.source, data)
        self.wait()

        self.assertEqual(self.page.row_keys, ("customer", "ship_to", "model"))
        self.assertEqual(self.page.step, CLASSIFY)
        self.assertEqual(self.page.purposes["ship_to"], "dimension_candidate")
        self.page.next.click()
        self.page.next.click()
        self.assertEqual(self.page.step, DIMENSIONS)
        self.assign("clear", ["month"])
        self.assertEqual(self.page.period_column, "")
        self.assertEqual(self.page._grain_columns(), ("month", "customer", "ship_to", "model"))
        self.assign("period", ["month"])
        self.assertEqual(self.page.period_column, "month")

    def test_assignment_guide_shows_model_key_and_higher_levels_separately(self):
        self.source.write_text(
            "month,model,product_level,division,bill_to,ship_to,bill_to_name,ship_to_name,sales\n"
            "2026-01,0007,TV,Video,001,002,Customer,Delivery site,10\n",
            encoding="utf-8",
        )
        page = self.page
        page.open_source(self.source)
        self.wait()
        self.suggest_and_confirm_classification()
        self.assertIn("값 조합으로 원본의 각 행을 구분", page.help.text())
        for column in ("month", "model", "bill_to", "ship_to"):
            self.click_header(column)
        page.set_key.click()
        page.next.click()
        page.next.click()
        self.assertIn("기간을 지정해야 다음 단계로", page.help.text())

        self.assign("period", ["month"])
        self.assertEqual(page.role.currentData(), "group_dimension")
        self.assertIn("month", page.status.toolTip())
        self.assertIn("한데 묶습니다", page.help.text())
        self.assign("group_dimension", ["model", "product_level", "division"], "Model")
        self.assertEqual(page.dimensions["Model"].key_columns, ())
        self.assertTrue(page.table.isColumnHidden(page.columns.index("division")))
        self.assign("group_dimension", ["bill_to", "ship_to", "bill_to_name", "ship_to_name"], "Customer and ship-to")
        page.next.click()
        self.assertEqual(page.step, NATURAL_KEYS)
        self.assertIn("자동으로 만들어집니다", page.internal_id.text())
        self.assertFalse(page.next.isEnabled())
        page.next.click()
        self.assertEqual(page.step, NATURAL_KEYS)
        self.confirm_natural("Model", "model")
        self.assertIn("묶음 1/2개 확인", page.progress.text())
        self.confirm_natural("Customer and ship-to", "bill_to", "ship_to")
        self.assertTrue(page.next.isEnabled())
        dimension = page.dimensions["Model"]
        self.assertEqual(dimension.key_columns, ("model",))
        self.assertEqual(dimension.attributes, ("product_level", "division"))
        customer = page.dimensions["Customer and ship-to"]
        self.assertEqual(customer.key_columns, ("bill_to", "ship_to"))
        self.assertEqual(customer.attributes, ("bill_to_name", "ship_to_name"))

        for language in ("en", "pl"):
            page.apply_language(language)
            self.assertIn({"en": "model code", "pl": "kod modelu"}[language], page.help.text())

    def test_old_draft_group_reopens_for_natural_key_confirmation(self):
        self.build_model_in_ui()
        page = self.page
        page.save_draft()
        draft = json.loads(page.draft_path.read_text(encoding="utf-8"))
        draft["version"] = 2
        draft["step"] = 4
        draft.pop("grain_only")
        draft.pop("confirmed_keys")
        model = next(dim for dim in draft["model"]["dimensions"] if dim["name"] == "Model")
        model["key_columns"] = ["model", "category"]
        model["attributes"] = []
        page.draft_path.write_text(json.dumps(draft), encoding="utf-8")

        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.restore_draft()
        self.wait()
        self.assertEqual(page.step, DIMENSIONS)
        self.assertEqual(page.confirmed_keys, set())
        self.assertEqual(page.dimensions["Model"].key_columns, ("model", "category"))
        page.next.click()
        self.assertEqual(page.step, NATURAL_KEYS)
        page.next.click()
        self.assertEqual(page.step, NATURAL_KEYS)

        self.confirm_natural("Model", "model")
        self.confirm_natural("Customer", "customer", "ship_to")
        page.next.click()
        self.assertEqual(page.step, FACT)
        self.assertEqual(page.dimensions["Model"].attributes, ("category",))
        self.assertEqual(set(page.measures), {"sales", "cost", "quantity"})

    def test_natural_key_conflict_shows_the_row_and_blocks_confirmation(self):
        self.build_model_in_ui()
        page = self.page
        page.previous.click()
        page.key_dimension.setCurrentIndex(page.key_dimension.findData("Customer"))
        self.click_header("ship_to")
        self.assertIn("설명 열의 값 충돌 1개", page.key_sample.text())
        self.assertTrue(page.key_issue.isVisible())
        self.assertFalse(page.confirm_natural.isEnabled())
        page.key_issue.click()
        self.assertIn("2 · ship_to", page.status.toolTip())
        self.assertIn("구분하는 열 후보", page.table.horizontalHeaderItem(page.columns.index("customer")).text())
        page.next.click()
        self.assertEqual(page.step, NATURAL_KEYS)
        self.click_header("ship_to")
        self.assertTrue(page.confirm_natural.isEnabled())
        self.assertFalse(page.key_issue.isVisible())

    def test_changed_draft_source_requires_key_confirmation_again(self):
        self.build_model_in_ui()
        page = self.page
        page.save_draft()
        self.make_source(self.source, "2026-02")
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            page.restore_draft()
        self.wait()
        self.assertEqual(page.step, NATURAL_KEYS)
        self.assertEqual(page.confirmed_keys, set())
        self.assertIn("원본 내용이 바뀌었습니다", page.status.toolTip())
        self.assertEqual(page.dimensions["Model"].key_columns, ("model",))

    def test_saving_a_different_draft_asks_before_replacing_the_saved_one(self):
        self.build_model_in_ui()
        page = self.page
        page.save_draft()
        previous = page.draft_path.read_bytes()
        page.name.setText("Second workspace")
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=False) as confirmation:
            page.save_draft()
        confirmation.assert_called_once()
        self.assertEqual(page.draft_path.read_bytes(), previous)

    def test_assignment_overview_groups_columns_and_opens_the_chosen_column(self):
        self.build_model_in_ui()
        page = self.page
        page.previous.click()
        page.previous.click()
        page.overview_button.click()
        sections = [page.overview_tree.topLevelItem(i) for i in range(page.overview_tree.topLevelItemCount())]
        self.assertTrue(any("Model · 구분하는 열 확정됨" in item.text(0) for item in sections))
        self.assertIn("숫자 열 3개", sections[-1].text(0))
        self.assertEqual(sections[-1].childCount(), 0)
        self.assertTrue(all(item.child(i).text(0) != "cost" for item in sections for i in range(item.childCount())))
        page.next.click()
        page.next.click()
        self.assertEqual(page.step, FACT)
        self.assign("clear", ["cost"])
        page.overview_button.click()
        self.assertTrue(page.overview_tree.isVisible())
        self.assertFalse(page.apply.isVisible())
        tree = page.overview_tree
        assigned, unassigned = (tree.topLevelItem(i) for i in range(2))
        self.assertEqual([group.childCount() for group in (assigned, unassigned)], [2, 1])
        self.assertIn("sales\n숫자 열 (USD)", [assigned.child(i).text(0) for i in range(2)])
        self.assertEqual(unassigned.child(0).text(0), "cost")
        self.assertEqual(page._unassigned(), ["cost"])
        assigned.setExpanded(True)

        self.app.processEvents()
        point = tree.visualItemRect(unassigned.child(0)).center()
        QTest.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.assertFalse(tree.isVisible())
        self.assertTrue(page.apply.isVisible())
        self.assertEqual(page._selected_columns(), ("cost",))

        self.assign("measure", ["cost"], unit="unit_cost")
        page.overview_button.click()
        self.assertTrue(tree.topLevelItem(0).isExpanded())
        self.assertEqual(tree.topLevelItem(1).childCount(), 0)
        page.previous.click()
        page.previous.click()
        page.previous.click()
        self.assertTrue(page.set_key.isVisible())
        self.assertFalse(tree.isVisible())

    def test_wide_fact_subtotal_is_preserved_and_tagged_for_reconciliation(self):
        self.build_model_in_ui()
        page = self.page
        self.assign("measure", ["cost"], unit="unit_subtotal")
        page.save_draft()
        data = json.loads(page.draft_path.read_text(encoding="utf-8"))
        self.assertEqual(data["subtotals"], ["cost"])
        page.next.click()
        self.assertEqual(page.step, REVIEW)
        self.assertEqual(page.table_choice.currentData(), "design")
        self.assertIsNone(page.source_header.checked_sections)
        self.assertIn("소계 (합계 비교용)", [page.table.item(i, 0).text() for i in range(page.table.rowCount())])
        page.next.click()
        self.wait()
        self.assertIsNotNone(page.pending, page.status.toolTip())
        page.next.click()
        self.wait()
        engine = MartEngine(WorkspaceStore(self.root / "Profit"))
        self.assertEqual(engine.load_account_mapping()[0].measure_type, "subtotal_excluded")
        self.assertTrue(engine.reconcile()["matches"])
        self.assertEqual(engine.sample()["rows"][0]["cost"], "650.00")

    def test_fact_search_and_bulk_selection_preserve_existing_subtotal(self):
        self.build_model_in_ui()
        page = self.page
        self.assign("measure", ["cost"], unit="unit_subtotal")
        self.assign("clear", ["sales"])
        page.select_visible.click()
        self.assertEqual(page._selected_columns(), ("sales",))
        self.assertTrue(page.clear_checks.isEnabled())
        page.clear_checks.click()
        self.assertEqual(page._selected_columns(), ())
        self.assertFalse(page.clear_checks.isEnabled())
        self.assertEqual(page.subtotals, {"cost"})
        page.select_visible.click()
        page.column_search.setText("cost")
        self.assertTrue(page.table.isColumnHidden(page.columns.index("sales")))

        self.assertEqual(page._selected_columns(), ())
        page.column_search.clear()
        page.purpose_filter.setCurrentIndex(page.purpose_filter.findData("pending_filter"))
        self.assertTrue(page.table.isColumnHidden(page.columns.index("cost")))
        page.select_visible.click()
        self.assertEqual(page._selected_columns(), ("sales",))
        page.role.setCurrentIndex(page.role.findData("measure"))
        page.unit.setCurrentIndex(page.unit.findData("unit_value"))
        page.currency.setText("USD")
        page.apply.click()
        self.assertEqual(page.subtotals, {"cost"})
        self.assertTrue(page.table.isColumnHidden(page.columns.index("sales")))

    def test_unreadable_draft_remains_intact_and_reports_file_access(self):
        self.build_model_in_ui()
        page = self.page
        page.save_draft()
        original = page.draft_path.read_bytes()
        with patch.object(Path, "read_text", side_effect=PermissionError("access denied")):
            page.restore_draft()
            self.assertIn("초안 파일에 접근할 권한이 없습니다", page.status.toolTip())
            page.save_draft()
            self.assertIn(str(page.draft_path), page.status.toolTip())
        self.assertEqual(page.draft_path.read_bytes(), original)

    def test_source_and_classification_show_remaining_work_and_clear_checks(self):
        page = self.page
        self.assertFalse(page.next.isEnabled())
        page.open_source(self.source)
        self.wait()
        page.name.clear()
        self.assertFalse(page.next.isEnabled())
        self.assertIn("DB 이름 입력", page.progress.text())
        page.name.setText("Profit")
        self.assertTrue(page.next.isEnabled())
        page.next.click()
        self.assertFalse(page.next.isEnabled())
        self.assertIn("열 용도 0/8개 지정", page.progress.text())
        page.select_visible.click()
        self.assertEqual(len(page.source_header.checked_sections), 8)
        page.clear_checks.click()
        self.assertEqual(page.source_header.checked_sections, set())
        self.assertEqual(page.purposes, {})
        page.suggest_purposes.click()
        self.assertTrue(page.next.isEnabled())
        page.name.clear()
        self.assertFalse(page.next.isEnabled())

    def test_moving_dimension_columns_requires_confirmation_and_invalidates_keys(self):
        self.build_model_in_ui()
        self.page.previous.click()
        self.page.previous.click()
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=False) as confirmation:
            self.assign("group_dimension", ["category"], "Customer")
        self.assertTrue(confirmation.called)
        self.assertEqual(self.page.dimensions["Customer"].key_columns, ("customer", "ship_to"))
        self.assertEqual(self.page.dimensions["Model"].attributes, ("category",))
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=True):
            self.assign("group_dimension", ["category"], "Customer")
        self.assertEqual(self.page.dimensions["Customer"].attributes, ("category",))
        self.assertEqual(self.page.dimensions["Model"].attributes, ())
        self.assertEqual(self.page.confirmed_keys, set())

    def test_unusable_names_are_explained_before_any_column_work(self):
        page = self.page
        page.open_source(self.source)
        self.wait()
        (self.root / "Taken").mkdir(parents=True)
        for name, reason in (("매출/2026", "문자는 쓸 수 없습니다"), ("CON", "Windows"), ("Sales.", "마침표"),
                             ("taken" if os.name == "nt" else "Taken", "이미 있습니다"), ("", "DB 이름 입력")):
            with self.subTest(name=name):
                page.name.setText(name)
                self.assertIn(reason, page.progress.text())
                self.assertFalse(page.next.isEnabled())
        page.name.setText("Sales 2026")
        self.assertTrue(page.next.isEnabled())
        page.next.click()
        page.suggest_purposes.click()
        self.assertTrue(page.next.isEnabled())
        page.name.setText("Taken")
        self.assertFalse(page.next.isEnabled())
        self.assertIn("이미 있습니다", page.progress.text())

    def test_missing_currency_is_explained_beside_the_field(self):
        self.build_model_in_ui()
        page = self.page
        self.select("sales")
        page.unit.setCurrentIndex(page.unit.findData("unit_value"))
        for text, usable in (("", False), ("$", False), ("원화", False), ("usd", True), ("PLN", True)):
            with self.subTest(text=text):
                page.currency.setText(text)
                self.assertEqual(page.apply.isEnabled(), usable)
                self.assertEqual(page.currency_error.isVisible(), not usable)
        page.currency.setText("EU")
        for language, size in (("ko", (1280, 640)), ("ko", (820, 570)), ("pl", (820, 570)), ("en", (820, 570))):
            page.apply_language(language)
            page.resize(*size)
            self.app.processEvents()
            for widget in (page.help, page.currency, page.currency_error, page.fact_summary, page.apply):
                needed = (widget.heightForWidth(widget.width()) if widget.hasHeightForWidth()
                          else widget.minimumSizeHint().height())
                self.assertGreaterEqual(widget.height(), needed, (size, widget.text()))
            # Without system fonts the text can be wider than the panel may become.
            self.assertTrue(page.side.width() <= page.side_scroll.viewport().width()
                            or page.side_scroll.width() == page.side_scroll.maximumWidth(), language)
        page.apply_language("ko")
        page.currency.clear()
        page.unit.setCurrentIndex(page.unit.findData("unit_quantity"))
        self.assertTrue(page.apply.isEnabled())
        self.assertFalse(page.currency_error.isVisible())
        self.assertFalse(page.currency_label.isVisible())

    def test_confirming_a_key_moves_to_the_next_unconfirmed_dimension(self):
        self.build_model_in_ui()
        page = self.page
        page.previous.click()
        self.assertEqual(page.step, NATURAL_KEYS)
        page.confirmed_keys.clear()
        self.confirm_natural("Model", "model")
        self.assertEqual(page.key_dimension.currentData(), "Customer")
        self.assertIn("Model 확정", page.status.toolTip())
        self.assertNotIn("Customer", page.confirmed_keys)
        self.confirm_natural("Customer", "customer", "ship_to")
        self.assertEqual(page.key_dimension.currentData(), "Customer")
        self.assertTrue(page.next.isEnabled())

    def test_columns_can_be_checked_from_the_keyboard(self):
        page = self.page
        page.open_source(self.source)
        self.wait()
        self.suggest_and_confirm_classification()
        page.activateWindow()
        page.table.setFocus()
        self.app.processEvents()
        self.assertEqual(page.table.currentColumn(), 0)
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        QTest.keyClick(page.table, Qt.Key.Key_Right)
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        self.assertEqual(page._checked_grain, {"month", "customer"})
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        self.assertEqual(page._checked_grain, {"month"})
        # Fact columns are hidden in this step, so the keyboard cannot reach them.
        for _ in range(12):
            QTest.keyClick(page.table, Qt.Key.Key_Right)
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        self.assertEqual(page._checked_grain, {"month", "category"})
        page.table.setCurrentCell(0, page.columns.index("sales"))
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        # The first key only moves to a visible column.
        self.assertEqual(page._checked_grain, {"month", "category"})
        self.assertFalse(page.table.isColumnHidden(page.table.currentColumn()))
        # A header click and a jump also move the keyboard, so Space acts on the column just used.
        self.click_header("model")
        self.assertIn("model", page._checked_grain)
        QTest.keyClick(page.table, Qt.Key.Key_Space)
        self.assertNotIn("model", page._checked_grain)
        page._jump("customer")
        self.assertEqual(page.table.currentColumn(), page.columns.index("customer"))

    def drop(self, *paths):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        self.page.dropEvent(event)
        self.app.processEvents()
        self.wait()

    def test_a_daily_period_warns_before_the_database_is_built(self):
        self.make_source(self.source, "2026-01-15")
        self.build_model_in_ui()
        page = self.page
        page.previous.click()
        page.previous.click()
        self.assertEqual(page.step, DIMENSIONS)
        self.assertIn("날짜별 자료입니다", page.period_label.text())
        page.apply_language("en")
        self.assertIn("single days", page.period_label.text())
        while page.step < REVIEW:
            page.next.click()
        self.assertIn("single days", page.help.text())
        for _ in range(2):
            page.next.click()
            self.wait()
        self.assertIsNotNone(page.result, page.status.toolTip())
        self.assertFalse(page.add_month.isEnabled())
        self.assertIn("single days", page.add_month.toolTip())

    def test_a_monthly_period_has_no_daily_warning(self):
        self.build_model_in_ui()
        self.assertNotIn("날짜별", self.page.period_label.text())
        self.assertEqual(self.page.add_month.toolTip(), "")

    def test_a_dropped_csv_takes_the_same_path_as_the_button(self):
        page = self.page
        # Explorer drops land on the child under the pointer; it must pass them on to the page.
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(self.source))])
        for child in (page.name, page.table.viewport(), page.side):
            event = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                                    Qt.KeyboardModifier.NoModifier)
            event.ignore()
            QCoreApplication.sendEvent(child, event)
            self.assertTrue(event.isAccepted(), child)
        other = self.root.parent / "notes.txt"
        other.write_text("x", encoding="utf-8")
        self.drop(self.source, other)
        self.assertIsNone(page.sample)
        self.assertIn("하나만", page.status.toolTip())
        self.drop(other)
        self.assertIsNone(page.sample)
        tabbed = self.root.parent / "sample.tsv"
        tabbed.write_text(self.source.read_text(encoding="utf-8-sig").replace(",", "\t"), encoding="utf-8")
        self.drop(tabbed)
        self.assertEqual(page.path, tabbed)
        self.assertEqual(page.columns[:2], ("month", "customer"))
        with patch("src.qt.widgets.new_database_page.confirm_dialog", return_value=False) as ask:
            self.drop(self.source)
        ask.assert_called_once()
        self.assertEqual(page.path, tabbed)
        page.next.click()
        self.drop(self.source)
        self.assertEqual(page.path, tabbed)
