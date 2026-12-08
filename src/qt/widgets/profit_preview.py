"""Review measure roles and compare paired candidate outputs before publication."""
from __future__ import annotations

from dataclasses import replace
from itertools import islice

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from src.mart.capacity import ResourcePreflight
from src.mart.engine import MartEngine
from src.mart.profit_reports import (
    build_profit_report_recipes,
    compare_profit_outputs,
    suggest_report_role,
)
from src.mart.storage import WorkspaceStore


def open_profit_preview(owner):
    if not owner.current or not owner.model:
        owner.status.setText("작업 공간과 모델을 먼저 선택하세요")
        return
    mappings = {entry.source_column: entry for entry in owner._current_mapping_entries()}
    dialog = QDialog(owner)
    dialog.setWindowTitle("보고 지표와 비용 역할 확인")
    dialog.resize(700, 500)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("월과 거래선 또는 Ship-to 키를 집계 기준에서 선택한 뒤 각 지표의 역할을 확인하세요."))
    from src.qt.widgets.mart_workspace import MultiPick
    group_picker = MultiPick()
    group_picker.set_options(owner.group_cols.options)
    default_keys = [key for dim in owner.model.dimensions for key in dim.key_columns]
    group_picker.set_values(list(dict.fromkeys([
        owner.model.period_column, *(owner.group_cols.values or default_keys),
    ])))
    layout.addWidget(group_picker)
    table = QTableWidget(len(owner.model.measures), 2)
    table.setHorizontalHeaderLabels(["원본 지표", "보고 역할"])
    choices = [("미확정", "unassigned"), ("보고 지표 (매출·원본 영업이익)", "kpi"),
               ("수량", "quantity"), ("개별 원가·비용", "cost"),
               ("원본 비용 합계 (추가 검산)", "cost_control"), ("제외", "exclude")]
    for row, measure in enumerate(owner.model.measures):
        table.setItem(row, 0, QTableWidgetItem(measure.column))
        entry = mappings.get(measure.column)
        combo = QComboBox()
        for label, value in choices:
            combo.addItem(label, value)
        guess = suggest_report_role(measure.column, entry.measure_type if entry else "amount")
        combo.setCurrentIndex(combo.findData(guess))
        table.setCellWidget(row, 1, combo)
    table.resizeColumnsToContents()
    layout.addWidget(table)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return
    roles = {measure.column: table.cellWidget(row, 1).currentData()
             for row, measure in enumerate(owner.model.measures)}
    try:
        recipes = build_profit_report_recipes(owner.model, roles, group_picker.values)
        form = owner._recipe_from_ui()
        recipes = tuple(replace(r, filters=form.filters, period_start=form.period_start,
                                period_end=form.period_end) for r in recipes)
    except ValueError as exc:
        owner.status.setText(str(exc))
        return
    current = owner.current
    controls = tuple(col for col, role in roles.items() if role == "cost_control")

    def work(_):
        engine = MartEngine(WorkspaceStore(current), ResourcePreflight(cancel=owner.cancel_event))
        return compare_profit_outputs(engine, recipes, controls)

    def done(result):
        manifests, summary, detail, reconciliation, control_reconciliations, matches = result
        preview = QDialog(owner)
        preview.setWindowTitle("게시 전 보고서 비교")
        preview.resize(1000, 700)
        body = QVBoxLayout(preview)
        different = sum(row[-1] != 0 for row in reconciliation)
        message = "대사 일치. 요약과 상세는 후보 목록에서 승인할 수 있습니다." if matches else "대사 결과를 확인하세요. 이번 후보는 비교용입니다."
        label = QLabel(f"{message} 차이 또는 빈 금액 {different:,} / {len(reconciliation):,}개 그룹 · 표는 처음 100행")
        label.setWordWrap(True)
        body.addWidget(label)
        tabs = QTabWidget()
        def add_tab(title, headers, rows):
            grid = QTableWidget()
            owner._table(grid, headers, list(islice(rows, 100)))
            tabs.addTab(grid, title)
        pair = QWidget()
        pair_layout = QVBoxLayout(pair)
        for title, records, fallback in (
            ("거래선별 월간 요약", summary, list(recipes[0].columns)),
            ("비용 항목 상세", detail, [*recipes[1].group_by, "account_code", "source_column", "display_name", "major_category", "medium_category", "minor_category", "amount"]),
        ):
            pair_layout.addWidget(QLabel(title))
            headers = list(records[0]) if records else fallback
            grid = QTableWidget()
            owner._table(grid, headers, [[row.get(h, "") for h in headers] for row in records[:100]])
            pair_layout.addWidget(grid)
        tabs.addTab(pair, "두 결과 비교")
        add_tab("원본 개별 비용과 상세 대사", [*recipes[0].group_by, "원본 비용 합", "상세 합", "차이"], reconciliation)
        for col, control_rows in control_reconciliations.items():
            add_tab(f"원본 합계 대사: {col}", [*recipes[0].group_by, col, "상세 합", "차이"], control_rows)
        body.addWidget(tabs)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(preview.reject)
        body.addWidget(close)
        owner.refresh_candidates(manifests[0]["revision"])
        owner.refresh_capacity()
        owner._profit_preview_dialog = preview
        preview.show()

    owner._run(work, done, cancelable=True)
