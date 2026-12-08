"""Small UI adapter for dimension attribute workbook exchange."""
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QInputDialog,
                               QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout)
from pathlib import Path

from src.mart.dimension_excel import export_dimensions, preview_dimensions, apply_dimensions
from src.mart.engine import MartEngine
from src.mart.storage import WorkspaceStore


def export_dialog(owner):
    if not owner.current or owner._busy:
        owner.status.setText(owner.t(83))
        return
    current = owner.current
    outcome = []

    def loaded():
        if not outcome or owner.current != current:
            return
        catalog = outcome[0]
        model = catalog.get('model') or {}
        names = [d['name'] for d in model.get('dimensions', [])]
        if not names:
            return
        dimension, ok = QInputDialog.getItem(owner, '차원 속성 내보내기', '차원', names, 0, False)
        if not ok:
            return
        mode, ok = QInputDialog.getItem(owner, '내보낼 멤버', '대상', ['전체 멤버', '신규 또는 미분류만'], 0, False)
        if not ok:
            return
        path, _ = QFileDialog.getSaveFileName(
            owner, '차원 멤버 저장', '', 'Excel (*.xlsx)',
            options=QFileDialog.Option.DontConfirmOverwrite,
        )
        if not path:
            return
        if Path(path).suffix.lower() != '.xlsx':
            path += '.xlsx'
        if Path(path).exists():
            owner.status.setText({
                "ko": "이미 있는 Excel 파일입니다. 다른 이름을 지정하세요.",
                "en": "The workbook already exists. Choose a different name.",
                "pl": "Skoroszyt już istnieje. Wybierz inną nazwę.",
            }[owner.language_code])
            return
        def done(result):
            owner.home_status.setText(f"엑셀 저장: {result['rows']:,}건 · 버전 {result['revision']}")
        owner._run(lambda _: export_dimensions(MartEngine(WorkspaceStore(current)), dimension, path, mode != '전체 멤버'), done)
    owner._run(lambda _: MartEngine(WorkspaceStore(current)).catalog(), outcome.append, on_finished=loaded)


def import_dialog(owner):
    if not owner.current or owner._busy:
        owner.status.setText(owner.t(83))
        return
    current = owner.current
    path, _ = QFileDialog.getOpenFileName(owner, '차원 속성 가져오기', '', 'Excel (*.xlsx)')
    if not path:
        return
    outcome = []

    def show():
        if not outcome or owner.current != current:
            return
        preview = outcome[0]
        dialog = QDialog(owner)
        dialog.setWindowTitle('적용 전 변경 확인')
        dialog.resize(950, 580)
        layout = QVBoxLayout(dialog)
        changes = preview['changes']
        label = QLabel(f"{preview['dimension']} · 파일 {preview['rows']:,}건 / 전체 {preview['total_members']:,}건 · "
                       f"값이 있는 속성 {preview['before_nonempty']:,} → {preview['after_nonempty']:,}개 · 변경 {len(changes):,}개\n"
                       '빈 셀은 기존 값을 유지합니다. 아래는 앞 1,000건입니다.')
        label.setWordWrap(True)
        layout.addWidget(label)
        table = QTableWidget(min(len(changes), 1000), 4)
        table.setHorizontalHeaderLabels(['차원 키', '속성', '기존 값', '새 값'])
        for i, change in enumerate(changes[:1000]):
            for j, value in enumerate((str(change['key']), change['field'], change['before'], change['after'])):
                table.setItem(i, j, QTableWidgetItem(value))
        table.resizeColumnsToContents()
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            def done(result):
                owner.home_status.setText(f"차원 속성 적용: {result['changed']:,}개 · 버전 {result['revision']}")
            applied = []
            def updated(result):
                applied.append(result)
                done(result)
            def refresh():
                if applied and owner.current == current:
                    owner.inspect_database()
            owner._run(lambda _: apply_dimensions(MartEngine(WorkspaceStore(current)), path, preview),
                       updated, on_finished=refresh)
    owner._run(lambda _: preview_dimensions(MartEngine(WorkspaceStore(current)), path), outcome.append,
               on_finished=show)
