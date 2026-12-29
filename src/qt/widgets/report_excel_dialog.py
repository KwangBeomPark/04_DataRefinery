"""Review an Excel settings workbook before committing report changes."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from src.mart.report_excel import WorkbookSettingsError


_TEXT = {
    'menu': ('Excel 설정', 'Excel settings', 'Ustawienia Excel'),
    'export': ('Excel로 설정 내보내기', 'Export settings to Excel', 'Eksportuj ustawienia do Excela'),
    'import': ('수정본 가져오기', 'Import edited workbook', 'Wczytaj poprawiony arkusz'),
    'file': ('보고서_설정.xlsx', 'Report_settings.xlsx', 'Ustawienia_raportów.xlsx'),
    'review': ('Excel 설정 변경 검토', 'Review Excel settings changes', 'Przejrzyj zmiany z Excela'),
    'summary': ('보고서 {count}개 변경 · 주의 {cautions}개', '{count} reports changed · {cautions} with warnings',
                'Zmienione raporty: {count} · z ostrzeżeniem: {cautions}'),
    'empty': ('현재 설정과 같습니다.', 'The workbook matches the current settings.', 'Arkusz odpowiada bieżącym ustawieniom.'),
    'confirm': ('집계 기준, CSV 열 또는 파일명이 바뀌는 내용을 확인했습니다.',
                'I reviewed the changes to grouping, CSV columns or filenames.',
                'Sprawdziłem zmiany grupowania, kolumn lub nazw plików CSV.'),
    'apply': ('설정 적용', 'Apply settings', 'Zastosuj ustawienia'),
    'change': ('변경 내용', 'Change', 'Zmiana'),
    'before': ('변경 전', 'Before', 'Przed'),
    'after': ('변경 후', 'After', 'Po'),
    'warning': ('주의', 'Warning', 'Uwaga'),
    'name_change': ('이름', 'Name', 'Nazwa'),
    'file_name': ('CSV 파일명 유지', 'CSV filename retained', 'Nazwa pliku CSV bez zmian'),
    'file_renamed': ('CSV 파일명 변경 · 기존 Excel 연결 확인', 'CSV filename changed · check existing Excel connections', 'Zmieniona nazwa pliku CSV · sprawdź połączenia Excela'),
    'db_number': ('DB 번호', 'Database number', 'Numer bazy'),
    'order': ('실행 위치', 'Run position', 'Pozycja wykonania'),
    'added': ('추가한 열', 'Added columns', 'Dodane kolumny'),
    'removed': ('제외한 열 · 기존 Excel 연결 확인', 'Removed columns · check existing Excel connections',
                'Usunięte kolumny · sprawdź połączenia Excela'),
    'grain': ('한 행의 집계 기준', 'Grouping per output row', 'Grupowanie pojedynczego wiersza'),
    'columns': ('CSV 열 순서', 'CSV column order', 'Kolejność kolumn CSV'),
    'filter_change': ('필터', 'Filter', 'Filtr'),
    'all': ('전체', 'All', 'Wszystko'),
    'unmapped': ('미분류', 'Unmapped', 'Bez mapowania'),
    'impact': ('집계 기준, 열 제거 또는 파일명 변경은 이 CSV에 연결된 Power Query·피벗에 영향을 줄 수 있습니다.',
               'Grouping changes, removed columns or renamed files can affect Excel connections to this CSV.',
               'Zmiana grupowania, kolumn lub nazwy pliku może wpływać na połączenia Excela.'),
    'saved': ('설정을 적용했습니다. 여러 개 실행에서 새 순서를 확인할 수 있습니다.',
              'Settings applied. Run multiple shows the new order.', 'Zastosowano ustawienia. „Uruchom kilka” pokaże nową kolejność.'),
    'exported': ('Excel 설정을 저장했습니다. 수정한 뒤 가져오세요.',
                 'Settings workbook saved. Edit it and import the saved copy.', 'Zapisano arkusz ustawień. Edytuj go i wczytaj.'),
}

_ERRORS = {
    'stale': ('이 파일을 내보낸 뒤 설정 또는 열 목록이 바뀌었습니다. 최신 설정을 다시 내보내세요.',
              'Settings or available fields changed after export. Export fresh settings.',
              'Ustawienia lub dostępne pola zmieniły się po eksporcie. Wyeksportuj je ponownie.'),
    'changed_file': ('검토 후 Excel 파일이 바뀌었습니다. 수정본을 다시 가져오세요.',
                     'The workbook changed after review. Import it again.', 'Arkusz zmienił się po przeglądzie. Wczytaj go ponownie.'),
    'different_db': ('선택한 DB에서 내보낸 Excel 파일을 사용하세요.',
                     'Choose a workbook exported from the selected database.', 'Wybierz arkusz wyeksportowany z tej bazy.'),
    'destination': ('DB 작업 폴더 밖에 .xlsx 파일로 저장하세요.',
                    'Save an .xlsx file outside the database workspace.', 'Zapisz plik .xlsx poza folderem bazy.'),
    'layout': ('이 앱에서 내보낸 설정 파일인지, 시트와 머리글이 그대로인지 확인하세요.',
               'Check that this is an exported settings workbook with its original tabs and headers.',
               'Sprawdź, czy arkusz pochodzi z eksportu i zachował nazwy kart oraz nagłówki.'),
    'limit': ('설정 Excel 파일의 크기나 행 수가 너무 큽니다.', 'The workbook is too large.', 'Arkusz jest zbyt duży.'),
    'formula': ('이 설정 칸에는 Excel 수식이나 오류 대신 값을 넣으세요.', 'Enter values in place of formulas or errors.',
                'Wpisz wartości zamiast formuł lub błędów.'),
    'position': ('순서에 1~1,000,000 사이의 정수를 입력하세요.', 'Enter an order from 1 to 1,000,000.',
                 'Wpisz liczbę całkowitą od 1 do 1 000 000.'),
    'duplicate_position': ('순서가 중복됩니다.', 'This order number is already used.', 'Ten numer jest już używany.'),
    'report_code': ('보고서 코드가 중복되었거나 올바르지 않습니다.', 'The report code is invalid or duplicated.',
                    'Kod raportu jest nieprawidłowy lub powtórzony.'),
    'protected': ('기본 템플릿 설정과 기존 CSV 파일명은 내보낸 값을 유지하세요.',
                  'Keep the exported template settings and CSV filenames.', 'Zachowaj ustawienia szablonu i nazwy plików CSV z eksportu.'),
    'name': ('이름은 1~100자 텍스트로 입력하세요.', 'Enter a name of 1–100 characters.', 'Wpisz nazwę o długości 1–100 znaków.'),
    'duplicate_name': ('같은 이름의 보고서가 있습니다.', 'A report already uses this name.', 'Ta nazwa raportu jest już używana.'),
    'filter': ('필터 방식과 열을 확인하세요. 값 일치의 값은 텍스트로 입력하세요.',
               'Check the filter mode and field. Enter exact match values as text.',
               'Sprawdź tryb i kolumnę filtra. Dokładną wartość wpisz jako tekst.'),
    'missing_dataset': ('이 Excel 시트에서 빠진 보고서 행을 복원하세요.', 'Restore the missing report rows on this Excel sheet.', 'Przywróć brakujące wiersze raportów w tym arkuszu Excela.'),
    'column': ('원본 열, 중복 및 포함 여부를 확인하세요.', 'Check the source field, duplicates and include setting.',
               'Sprawdź kolumnę źródłową, powtórzenia i ustawienie uwzględnienia.'),
    'missing_columns': ('기존 열의 행을 복원하세요. 빼려는 열은 ‘제외’를 선택하세요.',
                        'Restore the original columns. Choose Exclude to remove one.',
                        'Przywróć dotychczasowe kolumny. Aby usunąć kolumnę, wybierz Wyklucz.'),
    'recipe': ('결과를 나누는 열(Excel의 ‘차원’) 1~16개와 숫자 열(Excel의 ‘팩트 합계’) 1개 이상을 포함하세요.',
               'Include 1–16 group columns (Dimension in Excel) and at least one number column (Fact total in Excel).', 'Uwzględnij 1–16 kolumn grup (w Excelu „Wymiar”) i co najmniej jedną kolumnę liczbową („Suma faktów”).'),
    'db_number': ('DB 번호는 1~99 사이의 정수입니다. 저장한 번호는 유지하세요.', 'Use a number from 1 to 99 and keep the saved database number.', 'Użyj liczby 1–99 i zachowaj zapisany numer bazy.'),
    'file_number': ('DB 번호를 먼저 입력한 뒤, 중복 없이 파일 순번 1~99를 지정하세요.', 'Set the database number first, then use a unique file number from 1 to 99.', 'Najpierw ustaw numer bazy, potem unikalny numer pliku od 1 do 99.'),
    'fixed_number': ('저장한 파일 순번을 유지하세요.', 'Keep the saved file number.', 'Zachowaj zapisany numer pliku.'),
}


def excel_text(language, key):
    return _TEXT[key][{'ko': 0, 'en': 1, 'pl': 2}.get(language, 1)]


def workbook_error_text(language, error):
    if not isinstance(error, WorkbookSettingsError):
        return str(error)
    message = _ERRORS[error.code][{'ko': 0, 'en': 1, 'pl': 2}.get(language, 1)]
    return ' · '.join(str(item) for item in (error.location, message, error.value) if item not in ('', None))


def review_excel_settings(parent, language, review, dataset_name):
    def t(key):
        return excel_text(language, key)

    dialog = QDialog(parent)
    dialog.setWindowTitle(t('review'))
    dialog.resize(780, 440)
    layout = QVBoxLayout(dialog)
    cautions = sum(change.caution for change in review.changes)
    layout.addWidget(QLabel(t('summary').format(count=len(review.changes), cautions=cautions) if review.has_changes else t('empty')))
    if not review.has_changes:
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        return False
    tree = QTreeWidget()
    tree.setHeaderLabels([t('change'), t('before'), t('after')])
    tree.setColumnWidth(0, 270)
    tree.setColumnWidth(1, 230)
    layout.addWidget(tree, 1)
    if review.before_database_number != review.database_number:
        QTreeWidgetItem(tree, [t('db_number'), '', f'{review.database_number:02}'])

    def describe_filter(recipe):
        if not recipe.filters:
            return t('all')
        field, value = recipe.filters[0]
        return f'{field} = {value or t("unmapped")}'

    for change in review.changes:
        before, after = change.before.recipe, change.after.recipe
        name = dataset_name(change.after)
        root = QTreeWidgetItem(tree, [f'{t("warning")} · {name}' if change.caution else name])
        if change.before.filename != change.after.filename:
            QTreeWidgetItem(root, [t('file_renamed'), change.before.filename, change.after.filename])
        else:
            QTreeWidgetItem(root, [t('file_name'), '', change.after.filename])
        if before.name != after.name:
            QTreeWidgetItem(root, [t('name_change'), before.name, after.name])
        if change.position != change.previous_position:
            QTreeWidgetItem(root, [t('order'), str(change.previous_position), str(change.position)])
        if before.filters != after.filters:
            QTreeWidgetItem(root, [t('filter_change'), describe_filter(before), describe_filter(after)])
        if set(before.group_by) != set(after.group_by):
            QTreeWidgetItem(root, [t('grain'), ' × '.join(before.group_by), ' × '.join(after.group_by)])
        added = ', '.join(field for field in after.columns if field not in before.columns)
        removed = ', '.join(field for field in before.columns if field not in after.columns)
        if added:
            QTreeWidgetItem(root, [t('added'), '', added])
        if removed:
            QTreeWidgetItem(root, [t('removed'), removed, ''])
        if before.columns != after.columns:
            detail = QTreeWidgetItem(root, [t('columns'), ', '.join(before.columns), ', '.join(after.columns)])
            for col in (1, 2):
                detail.setToolTip(col, detail.text(col))
        root.setExpanded(True)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    apply = buttons.addButton(t('apply'), QDialogButtonBox.ButtonRole.AcceptRole)
    apply.setEnabled(not cautions)
    if cautions:
        impact = QLabel(t('impact'))
        impact.setWordWrap(True)
        layout.addWidget(impact)
        confirm = QCheckBox(t('confirm'))
        confirm.stateChanged.connect(lambda _: apply.setEnabled(confirm.checkState() == Qt.CheckState.Checked))
        layout.addWidget(confirm)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted
