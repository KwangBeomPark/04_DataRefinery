"""Explain common errors in the screen language and say how to fix them."""

import re

from src.mart.monthly_load import MonthFormatError

_MESSAGES = {
    'Choose an absolute shared folder path.': (
        '공유 폴더 경로가 올바르지 않습니다. ‘폴더 선택’으로 실제 폴더를 다시 고르세요.',
        'The shared folder path is not valid. Use Choose folder to pick the actual folder.',
        'Ścieżka folderu współdzielonego jest nieprawidłowa. Użyj „Wybierz folder” i wskaż właściwy folder.'),
    'The shared folder could not be found.': (
        '공유 폴더를 찾지 못했습니다. 회사 네트워크 연결을 확인하고 ‘폴더 선택’으로 다시 고르세요.',
        'The shared folder could not be found. Check the network connection, then pick it again with Choose folder.',
        'Nie znaleziono folderu współdzielonego. Sprawdź połączenie sieciowe i ponownie użyj „Wybierz folder”.'),
    'Choose a shared folder outside the Data Refinery workspaces.': (
        '이 폴더는 앱이 DB를 보관하는 곳입니다. 팀원이 함께 보는 다른 폴더를 고르세요.',
        'The app keeps its databases in this folder. Choose another folder that your team can open.',
        'W tym folderze aplikacja przechowuje bazy. Wybierz inny folder, dostępny dla zespołu.'),
    'A dataset with this name already exists.': (
        '같은 이름의 보고서가 이미 있습니다. 다른 이름으로 저장하세요.',
        'A report with this name already exists. Save it under a different name.',
        'Raport o tej nazwie już istnieje. Zapisz go pod inną nazwą.'),
    'The fact totals do not match the totals after joining dimensions.': (
        '대상별 묶음을 붙인 뒤 행 수나 합계가 달라져 보고서를 만들지 않았습니다. DB 안의 연결이 어긋났을 수 있으니, DB 이름과 기간을 이 앱의 관리자에게 알려 주세요.',
        'The report was not created because the row count or totals changed after the groups were added. Links in the database may be broken. Send the database name and period to the person who manages this app.',
        'Raport nie powstał, bo po dołączeniu grup zmieniła się liczba wierszy lub sumy. Powiązania w bazie mogą być uszkodzone. Podaj nazwę bazy i okres osobie, która zarządza tą aplikacją.'),
    'The report has no rows or its totals or keys failed validation.': (
        '이 기간에 자료가 없거나, 합계나 빈칸 검사를 통과하지 못했습니다. 보고서 화면에서 미리보기로 확인하세요.',
        'There is no data for this period, or the totals or blank-value check failed. Preview the report to see which.',
        'Brak danych dla tego okresu albo kontrola sum lub pustych wartości nie powiodła się. Sprawdź podgląd raportu.'),
}

_MONTH_FORMAT = {
    'stored': (
        '이 DB의 월은 ‘{example}’ 형식인데 CSV의 ‘{column}’ 열에는 ‘{value}’가 있습니다. CSV를 같은 형식으로 맞춘 뒤 다시 선택하세요.',
        'This database stores months as {example}, but the CSV column {column} contains {value}. Use the same format in the CSV, then select it again.',
        'Baza zapisuje miesiące w formacie {example}, a kolumna {column} w CSV zawiera {value}. Popraw format w CSV i wybierz plik ponownie.'),
    'invalid': (
        'CSV의 ‘{column}’ 열에 있는 ‘{value}’는 없는 달입니다. 값을 고친 뒤 다시 선택하세요. 예: {example}',
        'The CSV column {column} contains {value}, which is not a real month. Correct it, then select the file again. Example: {example}',
        'Kolumna {column} w CSV zawiera {value}, a takiego miesiąca nie ma. Popraw wartość i wybierz plik ponownie. Przykład: {example}'),
    'spaces': (
        'CSV의 ‘{column}’ 열에 있는 ‘{value}’ 앞이나 뒤에 빈칸이 있습니다. 빈칸을 지운 뒤 다시 선택하세요.',
        'The value {value} in the CSV column {column} has a space before or after it. Remove the space, then select the file again.',
        'Wartość {value} w kolumnie {column} ma spację na początku lub na końcu. Usuń spację i wybierz plik ponownie.'),
    'any': (
        'CSV의 ‘{column}’ 열에 ‘{value}’가 있습니다. 월은 202602 또는 2026-02 형식으로 맞춘 뒤 다시 선택하세요.',
        'The CSV column {column} contains {value}. Write months as 202602 or 2026-02, then select the file again.',
        'Kolumna {column} w CSV zawiera {value}. Zapisz miesiące jako 202602 lub 2026-02 i wybierz plik ponownie.'),
    'daily': (
        '이 DB는 기간을 2026-02-15 같은 날짜로 저장합니다. 이 화면은 한 달 단위 자료만 추가할 수 있습니다.',
        'This database stores dates such as 2026-02-15. This screen can only add data by month.',
        'Ta baza przechowuje daty, np. 2026-02-15. Na tym ekranie można dodawać tylko dane miesięczne.'),
}
_BLANK = ('빈 값', 'a blank value', 'pustą wartość')


def known_error(language, error):
    """Return a readable explanation, or an empty string when only the original text exists."""
    position = {'ko': 0, 'en': 1, 'pl': 2}.get(language, 1)
    if isinstance(error, MonthFormatError):
        value = error.value.strip()
        digits = re.fullmatch(r'[0-9]{4}-?([0-9]{2})', value)
        if error.stored == 10:
            kind = 'daily'
        elif value and value != error.value:
            kind = 'spaces'
        elif digits and not 1 <= int(digits[1]) <= 12:
            kind = 'invalid'
        else:
            kind = 'stored' if error.stored else 'any'
        return _MONTH_FORMAT[kind][position].format(
            column=error.column, value=value[:40] or _BLANK[position],
            example='202602' if error.stored == 6 else '2026-02',
        )
    message = _MESSAGES.get(str(error))
    return message[position] if message else ''


def error_text(language, error):
    return known_error(language, error) or str(error)
