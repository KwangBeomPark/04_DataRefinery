"""Compact, source-first editor for the first load of a new mart."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from PySide6.QtCore import QLineF, QRect, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHeaderView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QSizePolicy,
    QStyle,
    QStyleOptionHeader,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.atomic_write import atomic_write_json
from src.background_jobs import JobCallbacks
from src.csv_processing import sniff_source
from src.mart.auto_guess import ATTR_SUFFIX_RE, KEY_SUFFIX_RE, MEASURE_NAME_RE, PERIOD_RE
from src.mart.engine import (
    DuplicateFactRowError,
    MartEngine,
    MeasurePrecisionError,
    MissingModelKeyError,
    _period_kind,
    required_decimal_scale,
    validate_mart_model,
)
from src.mart.mapping import AccountMappingEntry
from src.mart.model import Dimension, MartModel, Measure, model_from_dict
from src.mart.new_database import prepare_new_database, sample_csv
from src.qt.dialogs import choose_file_dialog, confirm_dialog

from .empty_state import next_step_text
from .sql_view import SqlView

SOURCE, CLASSIFY, GRAIN, DIMENSIONS, NATURAL_KEYS, FACT, REVIEW = range(7)
_PURPOSES = ("dimension_candidate", "fact_candidate", "excluded")
_MONEY_UNITS = ("unit_value", "unit_cost", "unit_subtotal")
_MONEY_PRECISION = 38
_FACT_UNIT_LABELS = {
    "unit_value": "amount_measure", "unit_cost": "cost_measure", "unit_subtotal": "subtotal_measure",
    "unit_quantity": "quantity_measure", "unit_other": "unit_other",
}
_QUANTITY_NAME = re.compile(r"(?:(?<![A-Za-z])(?:qty|quantity)|수량)\s*(?:\([^)]*\))?\s*$", re.IGNORECASE)
_CHECK_STAGES = (CLASSIFY, GRAIN, DIMENSIONS, NATURAL_KEYS, FACT)
_EDIT_ROLES = {
    CLASSIFY: _PURPOSES,
    DIMENSIONS: ("group_dimension", "period", "fact_identity", "clear"),
    FACT: ("measure", "clear"),
}

_LABELS = {
    "name": ("DB 이름", "Database name", "Nazwa bazy"),
    "source_file": ("원본 파일", "Source file", "Plik źródłowy"),
    "source": ("원본 선택", "Choose source", "Wybierz źródło"),
    "restore": ("초안 열기", "Open draft", "Otwórz szkic"),
    "draft_access_denied": (
        "초안 파일에 접근할 권한이 없습니다. 현재 Windows 계정의 파일 권한을 확인하세요.\n{path}",
        "Access to the draft file was denied. Check the current Windows account's permissions.\n{path}",
        "Brak dostępu do pliku szkicu. Sprawdź uprawnienia bieżącego konta Windows.\n{path}",
    ),
    "file": ("CSV 원본을 선택하세요.", "Choose a source CSV.", "Wybierz źródłowy CSV."),
    "steps": (
        "원본|열의 용도 나누기|팩트 한 행을 구분|차원에 열 묶기|Natural Key 지정|가로형 팩트 구성|검토·첫 적재",
        "Source|Sort columns|Fact row key|Group dimension columns|Natural keys|Wide fact table|Review and load",
        "Źródło|Podział kolumn|Klucz faktu|Grupuj kolumny wymiarów|Klucze naturalne|Szeroka tabela faktów|Kontrola i import",
    ),
    "stage_indicator": ("{current}/{total} · {title}", "{current}/{total} · {title}", "{current}/{total} · {title}"),
    "classify_help": (
        "월·코드·이름·분류는 ‘기준·차원에 쓸 열’, 매출·원가·수량은 ‘팩트 값에 쓸 열’입니다. 머리글을 체크하고 용도를 배정하세요. 이렇게 나누면 다음 단계에서 기준·차원에 쓸 열만 볼 수 있습니다.",
        "Group months, codes, names and classifications as keys or dimensions, and sales, costs and quantities as fact values. Check the headers and assign a purpose. The next step shows only keys and dimension candidates.",
        "Przypisz okresy, kody, nazwy i klasyfikacje do kluczy lub wymiarów, a sprzedaż, koszty i ilości do faktów. Zaznacz nagłówki i przypisz przeznaczenie. W następnym kroku zobaczysz klucze i kandydatów na wymiary.",
    ),
    "dimension_candidate": ("기준·차원에 쓸 열", "Keys and dimensions", "Klucze i wymiary"),
    "fact_candidate": ("팩트 값에 쓸 열", "Fact values", "Wartości faktów"),
    "unclassified": ("용도 미분류", "Purpose unassigned", "Brak przeznaczenia"),
    "all_columns": ("모든 열", "All columns", "Wszystkie kolumny"),
    "pending_filter": ("미설정 열", "Unassigned columns", "Nieprzypisane kolumny"),
    "assigned_filter": ("설정한 열", "Assigned columns", "Przypisane kolumny"),
    "search_columns": ("열 이름 검색", "Find a column", "Znajdź kolumnę"),
    "suggest_purposes": ("표본으로 용도 제안", "Suggest from sample", "Zaproponuj na podstawie próbki"),
    "suggested_purposes": (
        "미분류 열 {count}개에 용도 제안을 적용했습니다. 목록을 확인하고 다른 용도는 직접 지정하세요.",
        "Suggestions assigned to {count} unclassified columns. Review and adjust as needed.",
        "Przypisano propozycje do {count} kolumn. Sprawdź i popraw w razie potrzeby.",
    ),
    "select_visible": ("보이는 열 모두 체크", "Check all visible columns", "Zaznacz widoczne kolumny"),
    "select_pending_facts": ("보이는 미설정 열 모두 체크", "Check all visible unassigned columns", "Zaznacz widoczne nieprzypisane kolumny"),
    "select_pending_short": ("미설정 모두 체크", "Check unassigned", "Zaznacz nieprzypisane"),
    "clear_checks": ("체크 모두 해제", "Uncheck all", "Odznacz wszystko"),
    "header_check_help": (
        "클릭·Ctrl+클릭으로 한 열을 체크하거나 해제합니다. Shift+클릭으로 보이는 열의 범위를 체크합니다.",
        "Click or Ctrl+click to toggle one column. Shift+click to check a range of visible columns.",
        "Kliknij lub użyj Ctrl, aby przełączyć jedną kolumnę. Użyj Shift, aby zaznaczyć zakres widocznych kolumn.",
    ),
    "stage_progress": ("필수 조건 {done}/{total}", "Required steps {done}/{total}", "Warunki {done}/{total}"),
    "stage_waiting": ("남은 작업 · {items}", "Still needed · {items}", "Pozostało · {items}"),
    "stage_ready": ("진행 가능", "Ready to proceed", "Można przejść dalej"),
    "need_source": ("CSV 원본 선택", "Choose a source CSV", "Wybierz plik CSV"),
    "need_name": ("DB 이름 입력", "Enter a database name", "Podaj nazwę bazy"),
    "purpose_progress": ("열 용도 {done}/{total}개 지정", "Column purposes {done}/{total}", "Przeznaczenie kolumn {done}/{total}"),
    "need_fact_short": ("팩트 후보 1개 이상 지정", "Select at least one fact column", "Wskaż co najmniej jedną kolumnę faktów"),
    "need_dim_short": ("기준·차원 후보 1개 이상 지정", "Select at least one key or dimension column", "Wskaż co najmniej jedną kolumnę klucza lub wymiaru"),
    "grain_progress": ("Unique팩트 행 기준 확정", "Confirm the unique fact row key", "Potwierdź klucz unikalnego wiersza faktów"),
    "period_progress": ("적재 기간 지정", "Set the load period", "Ustaw okres importu"),
    "group_progress": ("차원 {count}개 생성", "{count} dimensions created", "Utworzone wymiary: {count}"),
    "group_remaining": ("차원 미지정 {count}열", "{count} unassigned dimension columns", "Nieprzypisane kolumny wymiarów: {count}"),
    "no_overlaps": ("차원 간 열 중복 해소", "Resolve columns shared across dimensions", "Rozwiąż nakładanie się kolumn wymiarów"),
    "fact_progress": ("팩트 값 {done}/{total}열 설정", "Fact measures {done}/{total} configured", "Ustawione miary faktów {done}/{total}"),
    "fact_selection": ("선택 {count}열 · {unit}{scale}", "{count} columns · {unit}{scale}", "Wybrano {count} kolumn · {unit}{scale}"),
    "fact_selection_scale": (" · 소수 {scale}자리", " · {scale} decimal places", " · miejsca dziesiętne: {scale}"),
    "fact_precision": ("총 자릿수", "Total digits", "Liczba cyfr"),
    "fact_money_precision": (" · 총 {precision}자리", " · {precision} total digits", " · {precision} cyfr łącznie"),
    "draft_money_precision": (
        "초안의 금액 열 {count}개에 총 {precision}자리 저장 한도를 적용했습니다.",
        "Applied the {precision}-digit storage limit to {count} monetary columns in the draft.",
        "Ustawiono limit {precision} cyfr dla {count} kolumn kwot w szkicu.",
    ),
    "fact_type_changes": ("기존 유형 변경 {count}열", "Changes the type of {count} assigned columns", "Zmiana rodzaju {count} przypisanych kolumn"),
    "fact_quantity_warning": (
        "수량 후보 {count}열 포함 · {columns}",
        "Includes {count} possible quantity columns · {columns}",
        "Możliwe kolumny ilości: {count} · {columns}",
    ),
    "fact_quantity_count": ("수량 후보 {count}열 포함", "Includes {count} possible quantity columns", "Możliwe kolumny ilości: {count}"),
    "fact_quantity_confirm": (
        "{warning}\n선택한 {count}열에 {currency}를 적용할까요? 수량으로 둘 열은 돌아가서 선택을 해제할 수 있습니다.",
        "{warning}\nApply {currency} to all {count} selected columns? Go back to uncheck columns you want to keep as quantities.",
        "{warning}\nZastosować {currency} do wszystkich {count} kolumn? Wróć, aby odznaczyć kolumny ilości.",
    ),
    "fact_scale_suggestion": ("표본 추천 · 소수 {scale}자리 채우기", "Use sample suggestion · {scale} places", "Użyj sugestii próbki · {scale} miejsc"),
    "fact_scale_suggestion_help": (
        "선택 열의 표본 숫자에서 필요한 자릿수를 계산했습니다. 이 버튼은 입력값만 채우며, 열에 적용한 후 전체 원본 검사에서 다시 확인합니다.",
        "Based on numeric values in the selected columns' sample. This only fills the input. After applying it, check the entire source.",
        "Na podstawie liczb z próbki zaznaczonych kolumn. Przycisk tylko wypełnia pole. Po zastosowaniu przeprowadź pełną kontrolę.",
    ),
    "model_valid": ("저장 구조 확인", "Check the database structure", "Sprawdź strukturę bazy"),
    "review_waiting": ("검사 대기 · 전체 원본 검사를 실행하세요.", "Awaiting check · Check the entire source.", "Oczekiwanie · Sprawdź całe źródło."),
    "review_checking": ("검사 중 · 원본을 읽고 있습니다.", "Checking · Reading the source.", "Kontrola · Odczytywanie źródła."),
    "review_staging": ("검사 중 · 임시 DB에 적재하고 있습니다.", "Checking · Loading the temporary database.", "Kontrola · Import do tymczasowej bazy."),
    "review_totals": ("검사 중 · 행 수와 합계를 비교하고 있습니다.", "Checking · Comparing counts and totals.", "Kontrola · Porównywanie liczby wierszy i sum."),
    "review_fix": ("수정 필요 · 오른쪽 안내를 확인하세요.", "Changes needed · See the guidance on the right.", "Wymaga poprawy · Sprawdź wskazówki po prawej."),
    "review_load_failed": ("첫 적재 실패 · 오른쪽 오류 안내를 확인하세요.", "First load failed · See the error on the right.", "Import nie powiódł się · Sprawdź błąd po prawej."),
    "review_can_load": ("첫 적재 가능 · 전체 원본 검사가 끝났습니다.", "Ready to load · Full source check completed.", "Gotowe do importu · Pełna kontrola zakończona."),
    "review_publishing": ("첫 적재 중 · 검증한 DB를 저장하고 있습니다.", "First load · Saving the verified database.", "Pierwszy import · Zapisywanie zweryfikowanej bazy."),
    "review_loaded": ("첫 적재 완료 · 결과를 확인하세요.", "First load complete · Review the results.", "Import zakończony · Sprawdź wyniki."),
    "review_duplicate": (
        "{period}에 같은 Unique팩트 행 조합이 있습니다. CSV 줄 {lines}부터 확인하고, 행을 구별할 열을 다시 검토하세요.",
        "The same fact row key occurs in {period}. Check CSV line(s) {lines} and review the columns that identify a row.",
        "Ten sam klucz wiersza faktów występuje w okresie {period}. Sprawdź wiersze CSV {lines} i kolumny klucza.",
    ),
    "review_missing_key": (
        "CSV {line}번째 줄의 ‘{column}’ 키 값이 비어 있습니다. 원본과 키 설정을 확인하세요.",
        "The key ‘{column}’ is empty on CSV line {line}. Check the source and key settings.",
        "Klucz „{column}” jest pusty w wierszu CSV {line}. Sprawdź źródło i ustawienia klucza.",
    ),
    "review_generic_error": (
        "작업이 완료되지 않았습니다. 상세 오류를 확인한 뒤 다시 시도하세요.",
        "The operation did not finish. Check the error details before retrying.",
        "Operacja nie została zakończona. Przed ponowieniem sprawdź szczegóły błędu.",
    ),
    "review_edit_grain": ("Unique팩트 행 검토", "Review the fact row key", "Sprawdź klucz wiersza faktów"),
    "review_edit_key": ("Natural Key 설정으로", "Review the natural key", "Przejdź do klucza naturalnego"),
    "review_error_details": ("오류 상세 보기", "Show error details", "Pokaż szczegóły błędu"),
    "purpose_in_use": (
        "용도를 바꾸려면 아래 열의 기존 설정을 해당 단계에서 먼저 해제하세요.\n{columns}",
        "Clear the following assignments before changing these column purposes.\n{columns}",
        "Przed zmianą przeznaczenia usuń poniższe przypisania.\n{columns}",
    ),
    "goto_classify": ("열의 용도 나누기로", "Sort columns", "Przejdź do podziału kolumn"),
    "goto_grain": ("팩트 한 행을 구분으로", "Set the fact row key", "Ustaw klucz faktu"),
    "goto_dimensions": ("차원에 열 묶기로", "Group dimension columns", "Grupuj kolumny wymiarów"),
    "goto_natural_keys": ("Natural Key 지정으로", "Choose natural keys", "Wybierz klucze naturalne"),
    "goto_fact": ("가로형 팩트 구성으로", "Configure wide fact", "Skonfiguruj fakty"),
    "fact_wide_help": (
        "단위와 유형이 같은 열을 함께 적용하세요. ‘소계·대사’로 지정한 원본 소계는 상세 비용 합계에서 제외합니다.",
        "Assign columns with the same unit and type together. Mark source subtotals for reconciliation to exclude them from detailed cost totals.",
        "Przypisuj razem kolumny o tej samej jednostce i rodzaju. Oznacz sumy do uzgodnienia, aby wyłączyć je z sum kosztów szczegółowych.",
    ),
    "unit_subtotal": ("소계·대사 (통화 입력)", "Subtotal for reconciliation (enter currency)", "Suma pośrednia do uzgodnienia (waluta)"),
    "subtotal_measure": ("소계·대사", "Subtotal for reconciliation", "Suma pośrednia do uzgodnienia"),
    "cost_measure": ("개별 비용", "Individual cost", "Koszt szczegółowy"),
    "amount_measure": ("금액", "Amount", "Kwota"),
    "quantity_measure": ("수량", "Quantity", "Ilość"),
    "grain": ("Unique팩트 행", "Unique fact row", "Unikalny wiersz faktów"),
    "grain_key": ("Unique팩트 행", "Part of fact row key", "Część klucza faktu"),
    "unset": ("미지정", "Unassigned", "Nieprzypisane"),
    "sample": ("표본 미리보기", "Sample preview", "Podgląd próbki"),
    "source_help": ("DB 이름과 CSV를 선택하세요. 원본 표에서 열 이름과 값 예시를 확인할 수 있습니다.", "Name the database and choose a CSV. Check the headers and example values in the source table.", "Podaj nazwę bazy i wybierz CSV. Sprawdź nagłówki i przykładowe wartości w tabeli."),
    "grain_heading": ("팩트 한 행을 어떻게 구분할까요?", "What identifies one fact row?", "Co identyfikuje jeden wiersz faktów?"),
    "grain_help": (
        "예를 들어 월 × R&R × 모델 × 배송처를 합친 조합으로 팩트 한 행을 구분합니다. 다음 단계에서 모델 차원을 만들 때는 모델 코드로 모델 하나를 구분합니다.\n\n"
        "월이나 날짜를 포함해 기준으로 쓸 열의 머리글을 하나씩 체크한 뒤 아래 버튼으로 확정하세요.",
        "For example, the complete month × R&R × model × ship-to combination identifies one fact row. In the next step, the model code can identify one member of the model dimension.\n\n"
        "Check the header of each key column, including the month or date, then confirm with the button below.",
        "Na przykład pełna kombinacja miesiąca, R&R, modelu i miejsca dostawy identyfikuje jeden wiersz faktów. W następnym kroku kod modelu może identyfikować jeden element wymiaru modeli.\n\n"
        "Zaznacz nagłówki kolumn klucza, w tym miesiąc lub datę, a potem potwierdź przyciskiem poniżej.",
    ),
    "period": ("적재 기간", "Load period", "Okres importu"),
    "period_help": (
        "월이나 날짜가 들어 있는 열을 하나 고르세요. 다음 파일을 적재할 때 새 기간인지, 이미 적재한 기간인지 확인하는 기준입니다. 같은 기간이면 재적재 또는 정정 여부를 확인합니다.\n\n"
        "기간을 지정하지 않으면 설계 검토와 첫 적재를 진행할 수 없습니다. 월·날짜가 없는 자료에는 코드 기준 갱신이나 전체 교체 같은 별도 기준이 필요합니다.",
        "Choose one column containing a month or date. Later loads use it to identify a new period or a period already loaded. For an existing period, check whether the file is a repeat or a correction.\n\n"
        "A period is required to review the design and run the first load. Files without a month or date need a separate rule, such as updating by business key or replacing all rows.",
        "Wybierz jedną kolumnę z miesiącem lub datą. Przy następnym imporcie pozwoli ona rozpoznać nowy okres albo okres już załadowany. Dla istniejącego okresu sprawdź, czy plik jest powtórzeniem, czy korektą.\n\n"
        "Okres jest wymagany do sprawdzenia projektu i pierwszego importu. Pliki bez miesiąca lub daty wymagają osobnej reguły, np. aktualizacji według klucza lub zastąpienia wszystkich wierszy.",
    ),
    "period_ready_help": (
        "적재 기간 지정이 끝났습니다. 다음 파일을 올릴 때 이 열로 새 기간인지, 이미 적재한 기간인지 구분합니다.\n\n"
        "이제 역할을 ‘차원 테이블에 묶기’로 바꾸고 모델이나 거래선 관련 열을 함께 골라 보세요.",
        "The load period is set. It identifies new and previously loaded periods when you add files.\n\n"
        "Next, select the model or customer columns and choose Group into dimension.",
        "Okres importu jest ustawiony. Przy dodawaniu plików pozwala rozpoznać nowy lub już załadowany okres.\n\n"
        "Następnie zaznacz kolumny modelu lub klienta i wybierz Grupuj w wymiarze.",
    ),
    "set_key": ("선택한 열로 팩트 행 기준 확정", "Confirm selected fact row keys", "Potwierdź zaznaczone klucze faktów"),
    "confirm_grain": ("머리글에서 기준 열을 체크하고 팩트 행 기준을 확정하세요.", "Check the key columns in the headers and confirm the fact row key.", "Zaznacz nagłówki kolumn klucza i potwierdź klucz wiersza faktów."),
    "grain_sample_check": (
        "표본 {rows}행 · 중복 조합 {duplicates}개\n전체 원본 검사는 첫 적재 전에 진행합니다.",
        "Sample: {rows} rows · {duplicates} duplicate combinations\nAll source rows are checked before the first load.",
        "Próbka: {rows} wierszy · powtórzone kombinacje: {duplicates}\nPełna kontrola następuje przed pierwszym importem.",
    ),
    "grain_show_duplicates": ("동일 조합 행 보기", "Show matching sample rows", "Pokaż pasujące wiersze próbki"),
    "grain_show_all": ("전체 표본 보기", "Show all sample rows", "Pokaż całą próbkę"),
    "period_duplicate_warning": (
        "같은 적재 기간에 동일 조합 {count}개 · 3단계에서 행 기준 확인",
        "{count} duplicate combinations in one load period · Review the row key in step 3",
        "Powtórzone kombinacje w okresie: {count} · Sprawdź klucz w kroku 3",
    ),
    "role": ("역할", "Role", "Rola"),
    "target": ("대상 차원", "Target dimension", "Wymiar docelowy"),
    "create_dim": ("새 차원 만들기…", "New dimension…", "Nowy wymiar…"),
    "dim_name": ("차원 이름", "Dimension name", "Nazwa wymiaru"),
    "dim_key": ("Natural Key", "Natural key", "Klucz naturalny"),
    "group_dimension": ("차원 테이블에 묶기", "Group into dimension", "Grupuj w wymiarze"),
    "group_dimension_help": (
        "같은 대상을 설명하는 열을 한 차원에 묶습니다. 예를 들어 Model Suffix·Product Level·Division을 체크해 ‘모델’로 묶으세요. 다음 단계에서 이 중 Natural Key를 고릅니다.",
        "Group columns that describe the same subject. For example, check Model Suffix, Product Level and Division and group them as Model. Choose its natural key in the next step.",
        "Zgrupuj kolumny opisujące ten sam obiekt. Na przykład zaznacz Model Suffix, Product Level i Division i zgrupuj je jako Model. Klucz naturalny wybierzesz w następnym kroku.",
    ),
    "fact_identity": ("팩트에만 유지", "Keep in the fact table only", "Zachowaj tylko w tabeli faktów"),
    "fact_identity_help": (
        "전표 번호나 라인 번호처럼 행을 구분하는 데만 쓰는 열에 적용합니다. Unique팩트 행 기준과 팩트 테이블에는 남고, 별도 차원은 만들지 않습니다.",
        "Select fact row key columns that do not need a dimension, such as a document or line number.",
        "Wybierz kolumny klucza faktu, które nie wymagają wymiaru, np. numer dokumentu lub pozycji.",
    ),
    "fact_identity_required": ("Unique팩트 행 기준에 포함된 열만 팩트에만 유지할 수 있습니다. 적재 기간은 별도 역할을 유지합니다.", "Only fact row key columns can use this role. The load period keeps its own role.", "Tej roli mogą używać tylko kolumny klucza faktu. Okres importu zachowuje swoją rolę."),
    "move_dimension_columns": (
        "기존 차원에서 다음 열을 빼시겠습니까? 남은 차원은 Natural Key를 다시 확인해야 하며, 열이 모두 빠진 차원은 초안에서 제거됩니다.\n{columns}",
        "Remove these columns from their current dimensions? Confirm the remaining natural keys again. Dimensions with no columns are removed from the draft.\n{columns}",
        "Usunąć te kolumny z obecnych wymiarów? Potwierdź ponownie pozostałe klucze. Puste wymiary zostaną usunięte ze szkicu.\n{columns}",
    ),
    "dimension_overview": ("차원 구성 현황", "Dimension overview", "Podgląd wymiarów"),
    "dimension_edit": ("차원 열 편집으로", "Back to dimension columns", "Wróć do kolumn wymiarów"),
    "dimension_overview_help": (
        "차원별 열과 Natural Key 상태를 확인합니다. 이름 아래의 열을 눌러 원본에서 찾을 수 있습니다.",
        "Review the columns and natural key status per dimension. Select a column to find it in the source grid.",
        "Sprawdź kolumny i stan klucza naturalnego wymiaru. Wybierz kolumnę, aby znaleźć ją w źródle.",
    ),
    "dimension_status": ("{name} · {status}", "{name} · {status}", "{name} · {status}"),
    "unnumbered_facts": (
        "팩트 후보 {count}열 · 6단계에서 설정",
        "{count} fact candidates · step 6",
        "{count} kolumn faktów · krok 6",
    ),
    "key_confirmed": ("키 확인 완료", "Key confirmed", "Klucz potwierdzony"),
    "key_pending": ("키 확인 필요", "Key needs confirmation", "Klucz wymaga potwierdzenia"),
    "key_progress": ("차원 {done}/{total}개 확인 · {status}", "{done}/{total} dimensions confirmed · {status}", "Potwierdzone wymiary: {done}/{total} · {status}"),
    "ungrouped_filter": ("아직 묶지 않은 차원 열", "Ungrouped dimension columns", "Niezgrupowane kolumny wymiarów"),
    "key_dimension": ("Natural Key를 정할 차원", "Dimension for the natural key", "Wymiar klucza naturalnego"),
    "natural_help": (
        "차원을 하나 고르고 원본에서 한 대상을 식별하는 열을 체크하세요. 모델은 Model Suffix 하나, 거래선·배송처는 코드 두 개를 쓸 수 있습니다. 체크한 열은 키, 나머지는 속성으로 확정합니다.",
        "Choose a dimension and check the source columns that identify one member. Model may use Model Suffix alone. Customer and ship-to may need both codes. The checked columns become keys and the others become attributes.",
        "Wybierz wymiar i zaznacz kolumny identyfikujące jeden element. Model może używać Model Suffix, a klient i miejsce dostawy obu kodów. Zaznaczone kolumny będą kluczem, pozostałe atrybutami.",
    ),
    "natural_confirm": ("Natural Key 확정", "Confirm natural key", "Potwierdź klucz naturalny"),
    "natural_candidate": ("키 후보", "Key candidate", "Kandydat na klucz"),
    "natural_issue": ("문제 행 보기", "Show problem row", "Pokaż problematyczny wiersz"),
    "natural_issue_tip": ("빈 키나 속성 충돌을 해결해야 확정할 수 있습니다.", "Resolve empty keys or attribute conflicts before confirming.", "Przed potwierdzeniem rozwiąż problemy z pustymi kluczami lub atrybutami."),
    "automatic_id": ("DB 연결용 내부 ID는 적재할 때 자동 생성됩니다.", "Database IDs are generated automatically when loading.", "Identyfikatory bazy powstaną automatycznie przy imporcie."),
    "natural_stats": (
        "표본 {rows}행 · 고유 키 {keys}개\n빈 키 {blank}행 · 속성 충돌 {conflicts}개",
        "Sample {rows} rows · {keys} distinct keys\n{blank} rows with empty keys · {conflicts} attribute conflicts",
        "Próbka {rows} wierszy · {keys} różnych kluczy\nPuste klucze: {blank} · konflikty atrybutów: {conflicts}",
    ),
    "confirm_all_natural": (
        "다음 차원의 Natural Key를 확정하세요. {dimensions}",
        "Confirm the natural keys of these dimensions. {dimensions}",
        "Potwierdź klucze naturalne tych wymiarów. {dimensions}",
    ),
    "dim_attr": ("차원 속성", "Dimension attribute", "Atrybut wymiaru"),
    "unit_cost": ("비용 (통화 입력)", "Cost (enter currency)", "Koszt (podaj walutę)"),
    "measure": ("팩트 값", "Fact measure", "Miara faktu"),
    "measure_help": (
        "매출·원가·수량처럼 더할 수 있는 숫자입니다. 단위가 같은 머리글을 체크하고 단위와 소수 자릿수를 확인한 뒤 적용하세요. 금액과 수량은 따로 배정합니다.",
        "Fact measures are additive values such as sales, cost or quantity. Check the headers for columns with the same unit, confirm the unit and decimal places, then apply. Assign amounts and quantities separately.",
        "Miary to wartości addytywne, np. sprzedaż, koszt lub ilość. Zaznacz nagłówki o tej samej jednostce, sprawdź jednostkę i miejsca dziesiętne, a potem zastosuj. Kwoty i ilości przypisz osobno.",
    ),
    "excluded": ("적재에서 제외", "Exclude from load", "Wyklucz z importu"),
    "excluded_help": (
        "DB에 넣지 않을 열을 골라 적용하세요. 원본 CSV에는 그대로 남습니다. 하단 ‘미지정’을 누르면 역할을 정하지 않은 다음 열로 이동합니다.",
        "Select columns to omit from the database and apply. They stay in the source CSV. Use Unassigned at the bottom to jump to the next column without a role.",
        "Zaznacz kolumny do pominięcia w bazie i zastosuj. Pozostają w pliku CSV. Przycisk Nieprzypisane prowadzi do następnej kolumny bez roli.",
    ),
    "clear": ("팩트 지정 해제", "Clear fact assignment", "Usuń przypisanie faktu"),
    "clear_dimension": ("차원·기간 지정 해제", "Clear dimension or period assignment", "Usuń przypisanie wymiaru lub okresu"),
    "clear_dimension_help": (
        "잘못 묶은 열을 빼거나 잘못 고른 적재 기간을 해제합니다. 원본과 Unique팩트 행 기준은 그대로이며, 해당 열의 역할을 이 단계에서 다시 정할 수 있습니다.",
        "Remove a column from its dimension or clear the load period. The source and fact row key stay intact. You can assign the column again here.",
        "Usuń kolumnę z wymiaru lub usuń okres importu. Źródło i klucz wiersza faktów pozostają. Tutaj możesz ponownie przypisać kolumnę.",
    ),
    "clear_help": (
        "선택한 열에 지정한 역할을 해제합니다. 기준을 바꾸려면 ‘이전’을 눌러 ‘팩트 한 행을 구분’ 단계로 돌아가세요.",
        "Remove the assigned roles from the selected columns. To edit the fact row key, go back to Row grain.",
        "Usuń przypisane role z zaznaczonych kolumn. Aby zmienić klucz wiersza faktów, wróć do poprzedniego kroku.",
    ),
    "unit": ("단위", "Unit", "Jednostka"),
    "unit_value": ("금액 (통화 입력)", "Amount (enter currency)", "Kwota (podaj walutę)"),
    "unit_quantity": ("수량 (개수)", "Quantity (count)", "Ilość (sztuki)"),
    "unit_other": ("기타 가산 값", "Other additive measure", "Inna miara addytywna"),
    "currency": ("통화, 예: USD", "Currency, e.g. USD", "Waluta, np. USD"),
    "scale": ("소수 자릿수", "Decimal places", "Miejsca dziesiętne"),
    "apply": ("선택한 열에 적용", "Apply to selected columns", "Zastosuj do zaznaczonych kolumn"),
    "selected_columns": ("선택한 열 · {names}", "Selected columns · {names}", "Zaznaczone kolumny · {names}"),
    "choose_columns": ("먼저 표에서 열을 선택하세요.", "Select columns in the table first.", "Najpierw zaznacz kolumny w tabeli."),
    "choose_period": ("행 기준에서 월이나 날짜 열 하나를 골라 적재 기간으로 지정하세요.", "Select one month or date column from the row keys and assign it as the load period.", "Wybierz jedną kolumnę miesiąca lub daty z klucza wiersza i przypisz ją jako okres importu."),
    "keep_grain": ("기간과 행 기준에 쓰는 열은 팩트 값 또는 제외로 배정할 수 없습니다.", "Period and row key columns cannot be measures or exclusions.", "Kolumny okresu i klucza wiersza nie mogą być miarami ani wykluczeniami."),
    "input_needed": ("차원 이름과 금액 통화를 확인하세요.", "Check the dimension name or currency.", "Sprawdź nazwę wymiaru lub walutę."),
    "previous": ("이전", "Back", "Wstecz"),
    "next": ("다음", "Next", "Dalej"),
    "save": ("초안 저장", "Save draft", "Zapisz szkic"),
    "saved": ("초안을 저장했습니다.", "Draft saved.", "Zapisano szkic."),
    "replace_source": ("새 원본을 열면 현재 열 배정이 초기화됩니다. 계속할까요?", "A new source resets the current column assignments. Continue?", "Nowe źródło wyczyści przypisania kolumn. Kontynuować?"),
    "restore_confirm": ("현재 화면의 설정을 저장한 초안으로 바꿀까요?", "Replace current screen settings with the saved draft?", "Zastąpić ustawienia zapisanym szkicem?"),
    "replace_draft": ("저장된 ‘{name}’ 초안을 현재 초안으로 바꿀까요?", "Replace the saved draft for {name} with the current draft?", "Zastąpić zapisany szkic {name} bieżącym szkicem?"),
    "draft_source_changed": ("저장 이후 원본 내용이 바뀌었습니다. 각 차원의 Natural Key를 다시 확인하세요.", "The source changed after saving. Confirm each natural key again.", "Źródło zmieniło się od zapisu. Potwierdź ponownie klucze naturalne."),
    "schema_changed": ("저장한 초안과 원본 열이 다릅니다. 새 원본 작업으로 시작하세요.", "Source headers differ from the draft. Start again with the current source.", "Nagłówki różnią się od szkicu. Zacznij od aktualnego źródła."),
    "review": ("설계 검토", "Review design", "Sprawdź projekt"),
    "design_overview": ("저장할 구조 요약", "Database design summary", "Podsumowanie struktury"),
    "design_setting": ("설정 내용", "Configuration", "Ustawienie"),
    "review_measures": ("팩트 열과 단위", "Fact columns and units", "Kolumny i jednostki faktów"),
    "review_column": ("원본 열", "Source column", "Kolumna źródłowa"),
    "wide_count": ("가로형 · {count}열", "Wide · {count} columns", "Szeroki układ · {count} kolumn"),
    "missing_model_roles": (
        "이전의 열 용도와 배정을 확인하세요. 모델에 반영되지 않은 열\n{columns}",
        "Review the earlier column purposes and assignments. Columns missing from the model\n{columns}",
        "Sprawdź przeznaczenie i wcześniejsze przypisania. Kolumny brakujące w modelu\n{columns}",
    ),
    "verify": ("전체 원본 검사", "Check entire source", "Sprawdź całe źródło"),
    "precision_issue": (
        "‘{column}’ · CSV {line}번째 줄\n현재 정수 {whole}자리와 소수 {scale}자리를 저장할 수 있습니다. 이 값에는 정수 {needed_whole}자리와 소수 {needed_scale}자리가 필요합니다.",
        "‘{column}’ · CSV line {line}\nThe current setting allows {whole} integer and {scale} decimal digits. This value needs {needed_whole} integer and {needed_scale} decimal digits.",
        "„{column}” · wiersz CSV {line}\nUstawienie dopuszcza {whole} cyfr całkowitych i {scale} dziesiętnych. Ta wartość wymaga {needed_whole} cyfr całkowitych i {needed_scale} dziesiętnych.",
    ),
    "precision_adjust": ("문제 열 설정으로", "Edit the affected column", "Przejdź do ustawień kolumny"),
    "precision_status": ("오른쪽에서 문제 열과 필요한 자릿수를 확인하세요.", "See the column and required digits on the right.", "Sprawdź kolumnę i wymagane cyfry po prawej."),
    "measure_scale_limit": (
        "‘{column}’의 저장 한도는 총 {precision}자리입니다. 소수 자릿수를 그 이내로 정하세요.",
        "‘{column}’ can store {precision} digits in total. Select no more than that many decimal places.",
        "„{column}” mieści łącznie {precision} cyfr. Wybierz nie więcej miejsc dziesiętnych.",
    ),
    "quantity_precision_help": (
        "수량 열은 정수로 설정되어 있습니다. 이 값이 수량인지 원본과 열 설정을 확인하세요.",
        "Quantity columns are set to whole numbers. Check the source and the column's value type.",
        "Kolumny ilości przechowują liczby całkowite. Sprawdź źródło i rodzaj wartości kolumny.",
    ),
    "scale_suggestions": ("소수 자릿수 제안 {count}열 보기", "Review scale suggestions for {count} columns", "Sprawdź sugestie dla {count} kolumn"),
    "scale_confirm": (
        "표본과 검사에서 확인한 값을 기준으로 아래 열의 소수 자릿수를 늘릴까요? 통화, 값 종류, 원본 숫자는 유지됩니다. 적용한 뒤 전체 원본 검사를 다시 실행하세요.\n\n{changes}",
        "Increase the decimal places below based on the sample and the failed check? Currency, value types and source values stay the same. Run the full source check again afterward.\n\n{changes}",
        "Zwiększyć liczbę miejsc dziesiętnych na podstawie próbki i wyniku kontroli? Waluta, rodzaje i wartości źródłowe pozostaną bez zmian. Następnie ponów pełną kontrolę.\n\n{changes}",
    ),
    "more_scale_changes": ("외 {count}열", "And {count} more columns", "I jeszcze {count} kolumn"),
    "scale_adjusted": ("소수 자릿수 {count}열을 수정했습니다. 설계를 검토하고 전체 원본 검사를 다시 실행하세요.", "Updated decimal places for {count} columns. Review the design and rerun the full source check.", "Zmieniono miejsca dziesiętne dla {count} kolumn. Sprawdź projekt i ponów pełną kontrolę."),
    "check_help": ("왼쪽 목록에서 저장할 구조, 팩트 열·단위, 차원 표본을 확인하세요. 전체 원본 검사에서는 모든 행을 임시 DB에 적재해 키와 금액·수량의 합계를 대조합니다.", "Use the list on the left to review the design, fact columns and units, or dimension samples. The full source check loads all rows into a temporary database and verifies keys and totals.", "Z listy po lewej wybierz strukturę, kolumny i jednostki faktów lub próbki wymiarów. Pełna kontrola ładuje wszystkie wiersze do bazy tymczasowej i sprawdza klucze oraz sumy."),
    "checked": ("전체 원본 검사 통과 · {scopes}개 범위 · 팩트 {rows}행", "Full source check passed · {scopes} scopes · {rows} fact rows", "Pełna kontrola zakończona · zakresy: {scopes} · wiersze faktów: {rows}"),
    "unassigned": ("미지정 {count}", "Unassigned {count}", "Nieprzypisane: {count}"),
    "overview": ("배정 현황 보기", "View column assignments", "Pokaż przypisania kolumn"),
    "edit_columns": ("열 편집으로 돌아가기", "Back to column editing", "Wróć do edycji kolumn"),
    "overview_hint": (
        "열을 클릭하면 원본 표에서 해당 열을 찾아 바로 편집할 수 있습니다.",
        "Select an entry to find and edit that column in the source table.",
        "Wybierz pozycję, aby znaleźć i edytować kolumnę w tabeli źródłowej.",
    ),
    "overview_assigned": ("배정한 열 {count}개", "Assigned columns ({count})", "Przypisane kolumny ({count})"),
    "overview_unassigned": ("미지정 열 {count}개", "Unassigned columns ({count})", "Nieprzypisane kolumny ({count})"),
    "busy": ("작업 중입니다. 완료까지 잠시 기다려 주세요.", "Working. Wait for the operation to finish.", "Operacja w toku. Poczekaj na zakończenie."),
    "cleanup_error": ("임시 파일 일부를 정리하지 못했습니다.", "Some temporary files could not be removed.", "Nie udało się usunąć części plików tymczasowych."),
    "load": ("첫 적재", "First load", "Pierwszy import"),
    "done": ("DB 생성 완료 · {scopes}개 범위 · 팩트 {rows}행", "Database created · {scopes} scopes · {rows} fact rows", "Baza utworzona · zakresy: {scopes} · wiersze faktów: {rows}"),
    "add_month": ("다음 달 자료 추가", "Add the next month", "Dodaj kolejny miesiąc"),
    "again": ("다른 DB 만들기", "Create another database", "Utwórz kolejną bazę"),
    "totals": ("원본과 팩트 합계 비교", "Source and fact totals", "Sumy źródła i faktu"),
    "relations": ("실제 테이블과 관계", "Actual tables and relationships", "Tabele i relacje w bazie"),
    "open_structure": ("DB 구조 보기", "View database structure", "Pokaż strukturę bazy"),
    "fact": ("팩트", "Fact", "Fakt"),
    "scope": ("적재 범위", "Loaded scope", "Zakres importu"),
    "source_total": ("원본", "Source", "Źródło"),
    "actual_total": ("실제 팩트", "Actual fact", "Fakt rzeczywisty"),
    "row_count": ("행 수", "Row count", "Liczba wierszy"),
    "check": ("검사", "Check", "Kontrola"),
    "match": ("일치", "Match", "Zgodne"),
    "mismatch": ("불일치", "Mismatch", "Różne"),
    "new_title": ("신규 작업", "New work", "Nowe zadanie"),
}


@dataclass(frozen=True)
class SourceSample:
    columns: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    source_hash: str
    encoding: str
    delimiter: str


class _GrainHeader(QHeaderView):
    def __init__(self, parent):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.checked_sections = None
        self.shift_click = False
        self.setSectionsClickable(True)

    def mouseReleaseEvent(self, event):
        self.shift_click = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        try:
            super().mouseReleaseEvent(event)
        finally:
            self.shift_click = False

    def show_checks(self, sections):
        self.checked_sections = sections
        height = 0 if sections is None else 2 * self.fontMetrics().lineSpacing() + 30
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)
        self.viewport().update()

    def paintSection(self, painter, rect, index):
        if self.checked_sections is None:
            super().paintSection(painter, rect, index)
            return
        option = QStyleOptionHeader()
        self.initStyleOptionForIndex(option, index)
        option.rect = rect
        style = self.style()
        style.drawControl(QStyle.ControlElement.CE_HeaderSection, option, painter, self)

        width = 14
        box = QRect(rect.center().x() - width // 2, rect.top() + 5, width, width)
        checked = index in self.checked_sections
        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#0E7490" if checked else "#64748B"))
        painter.setBrush(QColor("#0E7490" if checked else "#FFFFFF"))
        painter.drawRoundedRect(box, 3, 3)
        if checked:
            left, top = box.left(), box.top()
            tick = QPen(QColor("#FFFFFF"))
            tick.setWidthF(1.7)
            tick.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(tick)
            painter.drawLine(QLineF(left + 3.5, top + 7.5, left + 6.5, top + 10.5))
            painter.drawLine(QLineF(left + 6.5, top + 10.5, left + 11.5, top + 4.5))
        painter.restore()

        painter.save()
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)
        option.rect = rect.adjusted(6, 23, -6, -3)
        option.textAlignment = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        option.text = "\n".join(
            option.fontMetrics.elidedText(line, Qt.TextElideMode.ElideRight, max(0, option.rect.width()))
            for line in option.text.split("\n")
        )
        style.drawControl(QStyle.ControlElement.CE_HeaderLabel, option, painter, self)
        painter.restore()


class NewDatabasePage(QWidget):
    """Edit a draft model, inspect a staged database, then publish it locally."""

    created = Signal()
    structure_requested = Signal(object)
    report_requested = Signal(object)
    month_requested = Signal(object)

    def __init__(self, language, runner, root, parent=None):
        super().__init__(parent)
        self.language = language
        self.runner = runner
        self.root = Path(root)
        self.draft_path = self.root.parent / "new_database_draft.json"
        self.busy = False
        self.step = SOURCE
        self.path = None
        self.sample = None
        self.pending = None
        self.result = None
        self._published_path = None
        self.dimensions = {}
        self.measures = {}
        self.purposes = {}
        self.subtotals = set()
        self.excluded = set()
        self.grain_only = set()
        self.confirmed_keys = set()
        self._natural_checks = {}
        self.row_keys = ()
        self._checked_grain = set()
        self._checked_columns = set()
        self._selection_anchor = None
        self._header_step = None
        self._filter_step = None
        self.period_column = ""
        self._highlighted_period = ""
        self._preview_model = None
        self._preview_subtotals = ()
        self._precision_issue = None
        self._suggested_scales = {}
        self._sample_digits = {}
        self._review_issue = None
        self._review_phase = "review_checking"
        self._show_duplicate_rows = False
        self._last_message = ""
        self._saved_design = None
        self._build()
        self.apply_language(language)

    def t(self, key):
        return _LABELS[key][{"ko": 0, "en": 1, "pl": 2}.get(self.language, 1)]

    def _button(self, callback, primary=False):
        button = QPushButton()
        if primary:
            button.setProperty("primary", "true")
        button.clicked.connect(callback)
        return button

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        context = QHBoxLayout()
        self.name_label = QLabel()
        self.name = QLineEdit()
        self.name.setMaximumWidth(225)
        self.name_label.setBuddy(self.name)
        self.source_button = self._button(self._choose_source)
        self.restore_button = self._button(self.restore_draft)
        self.source_file_label = QLabel()
        self.file_label = QLabel()
        self.file_label.setMinimumWidth(0)
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.steps = QLabel()
        self.steps.setTextFormat(Qt.TextFormat.RichText)
        self.file_label.setTextFormat(Qt.TextFormat.PlainText)
        for widget in (self.name_label, self.name, self.source_file_label):
            context.addWidget(widget)
        context.addWidget(self.file_label, 1)
        context.addWidget(self.source_button)
        context.addWidget(self.restore_button)
        context.addWidget(self.steps)
        self.sql_view = SqlView(self, self._planned_sql)
        context.addWidget(self.sql_view)
        layout.addLayout(context)

        stripe = QHBoxLayout()
        self.grain = QLabel()
        self.grain.setTextFormat(Qt.TextFormat.PlainText)
        self.grain.setMinimumWidth(0)
        self.grain.setSizePolicy(self.file_label.sizePolicy())
        self.grain.setStyleSheet(
            "font-weight: 600; color: #17355D; background: #E8F1FD; "
            "border-left: 4px solid #245682; padding: 4px 7px;"
        )
        self.preview_label = QLabel()
        stripe.addWidget(self.grain, 1)
        stripe.addWidget(self.preview_label)
        layout.addLayout(stripe)

        splitter = QSplitter()
        layout.addWidget(splitter, 1)
        table_pane = QWidget()
        left = QVBoxLayout(table_pane)
        left.setContentsMargins(0, 0, 0, 0)
        self.table_choice = QComboBox()
        self.table_choice.currentIndexChanged.connect(self._show_preview_table)
        left.addWidget(self.table_choice)
        self.purpose_filter = QComboBox()
        self.purpose_filter.currentIndexChanged.connect(self._apply_column_filter)
        self.column_search = QLineEdit()
        self.column_search.setClearButtonEnabled(True)
        self.column_search.textChanged.connect(self._apply_column_filter)
        filtering = QHBoxLayout()
        filtering.addWidget(self.purpose_filter)
        filtering.addWidget(self.column_search, 1)
        left.addLayout(filtering)
        self.table = QTableWidget()
        self.source_header = _GrainHeader(self.table)
        self.table.setHorizontalHeader(self.source_header)
        self.source_header.sectionClicked.connect(self._toggle_grain_column)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectColumns)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.itemSelectionChanged.connect(self._refresh_selection)
        left.addWidget(self.table, 1)
        splitter.addWidget(table_pane)

        self.side = QFrame()
        self.side.setProperty("card", "true")
        self.side.setMinimumWidth(230)
        self.side.setMaximumWidth(370)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(12, 10, 12, 10)
        self.overview_button = QPushButton()
        self.overview_button.setCheckable(True)
        self.overview_button.toggled.connect(self._refresh_editor)
        side.addWidget(self.overview_button)
        self.grain_heading = QLabel()
        self.grain_heading.setProperty("heading", "true")
        self.grain_heading.setWordWrap(True)
        side.addWidget(self.grain_heading)
        self.help = QLabel()
        self.help.setWordWrap(True)
        side.addWidget(self.help)
        self.precision_message = QLabel()
        self.precision_message.setTextFormat(Qt.TextFormat.PlainText)
        self.precision_message.setWordWrap(True)
        self.precision_message.setStyleSheet("background: #FFF2DB; color: #713C0D; padding: 6px;")
        self.precision_adjust = self._button(self._edit_failed_measure)
        self.scale_suggestions = self._button(self._apply_suggested_scales)
        for widget in (self.precision_message, self.precision_adjust, self.scale_suggestions):
            side.addWidget(widget)
        self.review_error = QLabel()
        self.review_error.setTextFormat(Qt.TextFormat.PlainText)
        self.review_error.setWordWrap(True)
        self.review_error.setStyleSheet(self.precision_message.styleSheet())
        self.review_error_action = self._button(self._edit_review_issue)
        side.addWidget(self.review_error)
        side.addWidget(self.review_error_action)
        self.purpose_counts = QLabel()
        self.purpose_counts.setWordWrap(True)
        self.suggest_purposes = self._button(self._suggest_column_purposes)
        self.select_visible = self._button(self._check_visible_columns)
        self.clear_checks = self._button(self._clear_checked_columns)
        for widget in (self.purpose_counts, self.suggest_purposes):
            side.addWidget(widget)
        bulk_checks = QHBoxLayout()
        bulk_checks.setSpacing(4)
        bulk_checks.addWidget(self.select_visible)
        bulk_checks.addWidget(self.clear_checks)
        side.addLayout(bulk_checks)
        self.period_label = QLabel()
        self.period_label.setTextFormat(Qt.TextFormat.PlainText)
        self.period_label.setWordWrap(True)
        self.set_key = self._button(self._set_row_key, primary=True)
        self.grain_check = QLabel()
        self.grain_check.setWordWrap(True)
        self.grain_duplicate_rows = self._button(self._toggle_duplicate_rows)
        self.grain_widgets = (self.grain_heading, self.set_key, self.grain_check)
        self.selected = QLabel()
        self.selected.setTextFormat(Qt.TextFormat.PlainText)
        self.selected.setWordWrap(True)
        self.role = QComboBox()
        self.role.currentIndexChanged.connect(self._refresh_editor)
        self.role_label = QLabel()
        self.target = QComboBox()
        self.target_label = QLabel()
        self.unit = QComboBox()
        self.unit.currentIndexChanged.connect(self._refresh_editor)
        self.unit_label = QLabel()
        self.currency = QLineEdit()
        self.scale = QComboBox()
        self.scale_label = QLabel()
        self.scale.addItems([str(places) for places in range(19)])
        self.scale.setCurrentIndex(2)
        self.fact_summary = QLabel()
        self.fact_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.fact_summary.setWordWrap(True)
        self.fact_scale_suggestion = self._button(self._fill_suggested_scale)
        self.apply = self._button(self._apply_assignment)
        self.assign_widgets = (self.period_label, self.selected, self.role_label, self.role, self.apply)
        self.dim_widgets = (self.target_label, self.target)
        self.measure_widgets = (self.unit_label, self.unit, self.currency, self.scale_label, self.scale)
        for widget in (self.set_key, self.grain_check, self.grain_duplicate_rows, self.period_label, self.selected,
                       self.role_label, self.role, *self.dim_widgets, *self.measure_widgets,
                       self.fact_scale_suggestion, self.fact_summary, self.apply):
            side.addWidget(widget)
        self.currency.textChanged.connect(self._refresh_fact_assignment)
        self.scale.currentIndexChanged.connect(self._refresh_fact_assignment)
        self.key_dimension_label = QLabel()
        self.key_dimension = QComboBox()
        self.key_dimension.currentIndexChanged.connect(self._natural_dimension_changed)
        self.key_status = QLabel()
        self.key_status.setWordWrap(True)
        self.key_sample = QLabel()
        self.key_sample.setWordWrap(True)
        self.key_issue = self._button(self._show_natural_issue)
        self.internal_id = QLabel()
        self.internal_id.setWordWrap(True)
        self.confirm_natural = self._button(self._confirm_natural_key, primary=True)
        self.natural_widgets = (
            self.key_dimension_label, self.key_dimension, self.key_status, self.key_sample, self.key_issue,
            self.internal_id, self.confirm_natural,
        )
        for widget in self.natural_widgets:
            side.addWidget(widget)
        self.overview_hint = QLabel()
        self.overview_hint.setWordWrap(True)
        side.addWidget(self.overview_hint)
        self.overview_tree = QTreeWidget()
        self.overview_tree.setHeaderHidden(True)
        self.overview_tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.overview_tree.itemClicked.connect(self._open_overview_column)
        self.overview_tree.itemActivated.connect(self._open_overview_column)
        side.addWidget(self.overview_tree, 1)
        self.side_fill = QWidget()
        side.addWidget(self.side_fill, 1)
        splitter.addWidget(self.side)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([900, 285])

        footer = QHBoxLayout()
        self.unassigned = self._button(self._jump_to_unassigned)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setSizePolicy(self.file_label.sizePolicy())
        self.previous = self._button(self._back)
        self.save = self._button(self.save_draft)
        self.open_structure = self._button(lambda: self.structure_requested.emit(self._published_path))
        self.again = self._button(self.start_new)
        self.add_month = self._button(lambda: self.month_requested.emit(self._published_path))
        self.next = self._button(self._advance, primary=True)
        self.progress = QLabel()
        self.progress.setTextFormat(Qt.TextFormat.PlainText)
        self.progress.setWordWrap(True)
        self.progress.setStyleSheet("background: #EDF3F9; color: #29445F; padding: 4px 7px;")
        layout.addWidget(self.progress)
        footer.addWidget(self.unassigned)
        footer.addWidget(self.status, 1)
        for widget in (self.open_structure, self.again, self.add_month):
            footer.addWidget(widget)
        for widget in (self.previous, self.save, self.next):
            footer.addWidget(widget)
        layout.addLayout(footer)
        self.name.textChanged.connect(self._refresh_navigation)

    def apply_language(self, language):
        self.language = language
        self.sql_view.apply_language(language)
        self.name_label.setText(self.t("name"))
        self.source_file_label.setText(self.t("source_file"))
        self.name.setPlaceholderText(self.t("name"))
        self.column_search.setPlaceholderText(self.t("search_columns"))
        self.currency.setPlaceholderText(self.t("currency"))
        for widget, key in (
            (self.source_button, "source"), (self.restore_button, "restore"),
            (self.grain_heading, "grain_heading"), (self.set_key, "set_key"),
            (self.role_label, "role"), (self.target_label, "target"),
            (self.unit_label, "unit"), (self.scale_label, "scale"),
            (self.apply, "apply"), (self.previous, "previous"), (self.save, "save"),
            (self.suggest_purposes, "suggest_purposes"), (self.select_visible, "select_visible"),
            (self.clear_checks, "clear_checks"),
            (self.precision_adjust, "precision_adjust"),
            (self.key_dimension_label, "key_dimension"), (self.confirm_natural, "natural_confirm"),
            (self.key_issue, "natural_issue"),
            (self.internal_id, "automatic_id"),
        ):
            widget.setText(self.t(key))
        self._set_options(self.unit, [(self.t(key), key) for key in ("unit_value", "unit_cost", "unit_subtotal", "unit_quantity", "unit_other")])
        self._refresh_target()
        if self.step == REVIEW:
            self._refresh_preview_choices()
        else:
            self._refresh_badges()
        self._refresh()

    @staticmethod
    def _set_options(combo, options):
        old = combo.currentData()
        blocked = combo.blockSignals(True)
        combo.clear()
        for label, value in options:
            combo.addItem(label, value)
        index = combo.findData(old)
        if index >= 0:
            combo.setCurrentIndex(index)
        combo.blockSignals(blocked)

    def _message(self, message=""):
        self._last_message = str(message)
        width = max(60, self.status.width())
        self.status.setText(self.status.fontMetrics().elidedText(self._last_message, Qt.TextElideMode.ElideRight, width))
        self.status.setToolTip(self._last_message)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._message(self._last_message)
        self._refresh_file_label()

    def _refresh_file_label(self):
        text = self.path.name if self.path else self.t("file")
        self.file_label.setText(self.file_label.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, max(30, self.file_label.width())))
        self.file_label.setToolTip(str(self.path) if self.path else text)

    def _refresh(self):
        editable = self.step < REVIEW and not self.busy
        self.name.setReadOnly(not editable)
        self.source_button.setVisible(self.step == SOURCE)
        self.source_button.setEnabled(editable)
        self.restore_button.setVisible(self.step == SOURCE and self.draft_path.is_file())
        self.restore_button.setEnabled(editable)
        self._refresh_file_label()
        steps = self.t("steps").split("|")
        self.steps.setText(self.t("stage_indicator").format(current=self.step + 1, total=len(steps), title=steps[self.step]))
        self.steps.setToolTip(" › ".join(steps))
        role_keys = _EDIT_ROLES.get(self.step, ())
        self._set_options(self.role, [
            (self.t("clear_dimension" if self.step == DIMENSIONS and key == "clear" else key), key)
            for key in role_keys
        ])
        if self.step == NATURAL_KEYS:
            self._set_options(self.key_dimension, [(name, name) for name in self.dimensions])
        filtering = self.step in (CLASSIFY, DIMENSIONS, FACT)
        self.purpose_filter.setVisible(filtering)
        self.column_search.setVisible(filtering)
        if self.step == CLASSIFY:
            filter_keys = ("all_columns", *_PURPOSES, "unclassified")
        elif self.step == DIMENSIONS:
            filter_keys = ("ungrouped_filter", "all_columns", "assigned_filter")
        else:
            filter_keys = ("all_columns", "pending_filter", "assigned_filter")
        self._set_options(self.purpose_filter, [(self.t(key), key) for key in filter_keys])
        if self._filter_step != self.step:
            self._filter_step = self.step
            self.overview_button.setChecked(False)
            self.overview_tree.clear()
            self.purpose_filter.setCurrentIndex(0)
            self.column_search.clear()
            if self.step == DIMENSIONS and not self.period_column:
                self.role.setCurrentIndex(self.role.findData("period"))
        self._apply_column_filter()
        self._refresh_grain()
        self.table_choice.setVisible(self.step == REVIEW)
        self.preview_label.setText(self.t("sample") if self.step < REVIEW or not (self.pending or self.result) else "")
        for widget in self.grain_widgets:
            widget.setVisible(self.step == GRAIN)
        self.side.setEnabled(not self.busy)
        self.table.setEnabled(not self.busy)
        self._refresh_editor()
        self._refresh_selection()
        self._refresh_issues()
        self.help.setText(self._help_text())
        self.previous.setVisible(self.step > SOURCE and self.result is None)
        self.previous.setEnabled(not self.busy)
        self.save.setVisible(self.result is None)
        self.save.setEnabled(not self.busy and self.sample is not None)
        for widget, key in ((self.open_structure, "open_structure"), (self.again, "again"), (self.add_month, "add_month")):
            widget.setText(self.t(key))
            widget.setVisible(self.result is not None)
            widget.setEnabled(not self.busy)
        action = ("goto_classify", "goto_grain", "goto_dimensions", "goto_natural_keys", "goto_fact", "review", "verify")[self.step]
        if self.pending is not None:
            action = "load"
        self.next.setText(next_step_text(self.language, "report") if self.result is not None else self.t(action))
        self._refresh_navigation()
        self._refresh_precision_issue()
        self._refresh_review_issue()

    def _refresh_review_issue(self):
        issue = self._review_issue if self.step == REVIEW and not self.busy else None
        show = issue is not None and not isinstance(issue, MeasurePrecisionError)
        self.review_error.setVisible(show)
        self.review_error_action.setVisible(show)
        if not show:
            return
        if isinstance(issue, DuplicateFactRowError):
            message = self.t("review_duplicate").format(period=issue.period, lines=", ".join(map(str, issue.source_lines)))
            action = "review_edit_grain"
        elif isinstance(issue, MissingModelKeyError):
            message = self.t("review_missing_key").format(line=issue.source_line, column=issue.column)
            action = "review_edit_key" if issue.dimension else "review_edit_grain"
        else:
            message = self.t("review_generic_error")
            action = "review_error_details"
        self.review_error.setText(message)
        self.review_error_action.setText(self.t(action))

    def _refresh_precision_issue(self):
        issue = self._precision_issue if self.step == REVIEW and not self.busy else None
        self.precision_message.setVisible(issue is not None)
        self.precision_adjust.setVisible(issue is not None)
        self.scale_suggestions.setVisible(issue is not None and bool(self._suggested_scales))
        if issue is not None:
            measure = issue.measure
            message = self.t("precision_issue").format(
                column=measure.column, line=issue.source_line, whole=measure.precision - measure.scale,
                scale=measure.scale, needed_whole=issue.integer_digits, needed_scale=issue.fraction_digits,
            )
            if measure.kind == "quantity":
                message += "\n" + self.t("quantity_precision_help")
            self.precision_message.setText(message)
            self.scale_suggestions.setText(self.t("scale_suggestions").format(count=len(self._suggested_scales)))

    def _help_text(self):
        if self.busy:
            return self.t("busy")
        if self.result is not None:
            return self._summary_text("done", self.result)
        if self.pending is not None:
            return self._summary_text("checked", self.pending)
        if self.step == FACT:
            return self.t("clear_help" if self.role.currentData() == "clear" else "fact_wide_help")
        if self.step == DIMENSIONS:
            role = self.role.currentData()
            if role == "period" and self.period_column:
                return self.t("period_ready_help")
            if role:
                return self.t("clear_dimension_help" if role == "clear" else f"{role}_help")
        return self.t(("source_help", "classify_help", "grain_help", "group_dimension_help",
                       "natural_help", "fact_wide_help", "check_help")[self.step])

    def _refresh_grain(self):
        text = " × ".join(self._grain_columns()) or self.t("unset")
        full = f"{self.t('grain')} : {text}"
        self.grain.setText(self.grain.fontMetrics().elidedText(full, Qt.TextElideMode.ElideRight, max(80, self.grain.width() - 20)))
        self.grain.setToolTip(full)
        period = f"✓ {self.period_column}" if self.period_column else self.t("unset")
        self.period_label.setText(f"{self.t('period')} · {period}")
        groups = self._sample_duplicate_groups() if self.step == GRAIN else ()
        self.grain_check.setText(
            self.t("grain_sample_check").format(rows=len(self.sample.rows), duplicates=len(groups))
            if self.sample is not None and self.sample.rows and self.row_keys else ""
        )
        blocked = self.step == DIMENSIONS and bool(self._sample_duplicate_groups(within_period=True))
        self.grain_duplicate_rows.setVisible(bool(groups) or blocked)
        if self.step == GRAIN or self._show_duplicate_rows:
            self._show_duplicate_rows = bool(groups) and self._show_duplicate_rows
            visible = {index for group in groups for index in group}
            for index in range(self.table.rowCount()):
                self.table.setRowHidden(index, self._show_duplicate_rows and index not in visible)
        self.grain_duplicate_rows.setText(self.t("grain_show_all" if self._show_duplicate_rows else "grain_show_duplicates"))

    def _toggle_duplicate_rows(self):
        if self.step == DIMENSIONS and not self.busy:
            self._return_to_step(GRAIN)
        self._show_duplicate_rows = not self._show_duplicate_rows
        self._refresh_grain()

    def _grain_columns(self):
        return tuple(dict.fromkeys(filter(None, (self.period_column, *self.row_keys))))

    def start_new(self):
        """Start from a CSV. Unfinished work stays as it is."""
        if self.busy:
            return
        if self.result is not None:
            self._message()
            self._reset()
            self._refresh_badges()
            self._refresh()
        if self.sample is None:
            self._choose_source()

    def _choose_source(self):
        path = choose_file_dialog(self, self.t("source"), "CSV (*.csv)")
        if path:
            self.open_source(Path(path))

    def open_source(self, path, draft=None):
        if self.sample is not None and draft is None and not confirm_dialog(self, self.t("new_title"), self.t("replace_source")):
            return

        changed = self.t("schema_changed")

        def read(_report):
            if draft is None:
                encoding, delimiter = sniff_source(path)
            else:
                saved = model_from_dict(draft["model"])
                encoding, delimiter = saved.source_encoding, saved.source_delimiter
            sample = sample_csv(path, encoding, delimiter, limit=60)
            columns = tuple(sample["header"])
            if draft is not None and tuple(draft["columns"]) != columns:
                raise ValueError(changed)
            return SourceSample(columns, tuple(tuple(row[c] for c in columns) for row in sample["rows"]),
                                sample["source_hash"], encoding, delimiter)

        self._run(read, lambda sample: self._source_opened(path, sample, draft))

    @property
    def columns(self):
        return self.sample.columns if self.sample is not None else ()

    def _source_opened(self, path, sample, draft):
        # A checked design left from other work must never be published as this one.
        self.discard_check()
        self.sql_view.clear()
        name = self.name.text().strip()
        previous_default = self.path.stem.strip() if self.path else ""
        if not name or name == previous_default:
            name = path.stem.strip()
        self.path = path
        self.sample = sample
        self._sample_digits.clear()
        self._show_duplicate_rows = False
        self.step = SOURCE
        self.result = None
        self._preview_model = None
        self._preview_subtotals = ()
        self.row_keys = ()
        self.source_header.show_checks(None)
        self._header_step = None
        self.period_column = ""
        self.purpose_filter.setCurrentIndex(0)
        self.column_search.clear()
        self.overview_tree.clear()
        self.dimensions.clear()
        self.measures.clear()
        self.grain_only.clear()
        self.confirmed_keys.clear()
        self._natural_checks.clear()
        self.purposes.clear()
        self.subtotals.clear()
        self.excluded.clear()
        self.name.setText(name)
        check_keys_again = False
        widened = 0
        if draft is not None:
            model = model_from_dict(draft["model"])
            self.name.setText(model.name)
            self.period_column = model.period_column
            self.row_keys = model.row_key_columns
            self.dimensions.update((dim.name, dim) for dim in model.dimensions)
            for measure in model.measures:
                currency = measure.unit
                if (measure.precision < _MONEY_PRECISION and measure.kind != "quantity"
                        and isinstance(currency, str) and len(currency) == 3
                        and currency.isascii() and currency.isalpha() and currency.upper() != "QTY"):
                    measure = replace(measure, precision=_MONEY_PRECISION)
                    widened += 1
                self.measures[measure.column] = measure
            self.excluded.update(model.excluded_columns)
            if draft["version"] == 1:
                self.purposes.update((column, "dimension_candidate") for column in self._assignments(include_grain=True))
                self.purposes.update((column, "fact_candidate") for column in self.measures)
                self.purposes.update((column, "excluded") for column in self.excluded)
                self.step = CLASSIFY if draft.get("step", 0) else SOURCE
            elif draft["version"] == 2:
                self.purposes.update(draft["purposes"])
                self.subtotals.update(draft.get("subtotals", ()))
                self.step = min(DIMENSIONS, max(SOURCE, draft.get("step", SOURCE)))
            else:
                self.purposes.update(draft["purposes"])
                self.subtotals.update(draft.get("subtotals", ()))
                self.grain_only.update(draft.get("grain_only", ()))
                self.step = min(FACT, max(SOURCE, draft.get("step", SOURCE)))
                if draft.get("source_hash") == sample.source_hash:
                    self.confirmed_keys.update(draft.get("confirmed_keys", ()))
                elif self.step >= NATURAL_KEYS:
                    self.step = NATURAL_KEYS
                    check_keys_again = True
            if draft["version"] < 3:
                grouped = {column for dim in self.dimensions.values() for column in (*dim.key_columns, *dim.attributes)}
                self.grain_only.update(set(self.row_keys).difference(grouped, {self.period_column}))
        self._saved_design = self._design_state()
        self._show_source()
        self._refresh_target()
        messages = [self.t("draft_source_changed")] if check_keys_again else []
        if widened:
            messages.append(self.t("draft_money_precision").format(count=widened, precision=_MONEY_PRECISION))
        if messages:
            self._message("\n".join(messages))

    def _table_rows(self, headers, rows):
        self.table.clear()
        self.table.setRowCount(len(rows))
        self.table.setColumnCount(len(headers))
        self.source_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.setHorizontalHeaderLabels(list(headers))
        for row_index, row in enumerate(rows):
            self.table.setRowHidden(row_index, False)
            for col_index, value in enumerate(row):
                text = "" if value is None else str(value)
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(row_index, col_index, item)
        metrics = self.table.fontMetrics()
        minimum, maximum, padding = (120, 245, 25) if self.step == REVIEW else (
            min(166, max(76, metrics.horizontalAdvance(self.t("grain_key")) + 15)), 166, 16
        )
        for index, header in enumerate(headers):
            self.table.setColumnHidden(index, False)
            self.table.setColumnWidth(index, max(minimum, min(maximum, metrics.horizontalAdvance(header) + padding)))

    def _show_source(self):
        mode = QAbstractItemView.SelectionMode.NoSelection
        self.table.setSelectionMode(mode)
        self._table_rows(self.columns, self.sample.rows if self.sample else ())
        self._highlighted_period = ""
        self._refresh_badges()

    def _selected_columns(self):
        return tuple(column for index, column in enumerate(self.columns)
                     if column in self._checked_columns and not self.table.isColumnHidden(index))

    def _check_visible_columns(self):
        self._selection_anchor = None
        unassigned = set(self._pending_columns()) if self.step == FACT else set(self.columns)
        self._checked_columns = {column for index, column in enumerate(self.columns)
                                 if column in unassigned and not self.table.isColumnHidden(index)}
        self._refresh_grain_header()
        self._refresh_selection()

    def _clear_checked_columns(self):
        self._selection_anchor = None
        self._checked_columns.clear()
        self._refresh_grain_header()
        self._refresh_selection()

    def _apply_column_filter(self):
        self._selection_anchor = None
        if self.step == REVIEW:
            self._refresh_grain_header()
            return
        filtering = self.step in (CLASSIFY, DIMENSIONS, FACT)
        view = self.purpose_filter.currentData() if filtering else None
        search = self.column_search.text().strip().casefold() if filtering else ""
        pending = set(self._pending_columns()) if view in ("assigned_filter", "pending_filter", "ungrouped_filter") else set()
        visible = set()
        for index, column in enumerate(self.columns):
            assigned = self.purposes.get(column, "unclassified")
            shown = self._column_in_stage(column) and search in column.casefold()
            if self.step == CLASSIFY and view not in (None, "all_columns"):
                shown = shown and view == assigned
            elif view in ("pending_filter", "ungrouped_filter"):
                shown = shown and column in pending
            elif view == "assigned_filter":
                shown = shown and column not in pending
            self.table.setColumnHidden(index, not shown)
            if shown:
                visible.add(column)
        self._checked_columns.intersection_update(visible)
        self._refresh_grain_header()
        self._refresh_selection()

    def _column_in_stage(self, column):
        if self.step == NATURAL_KEYS:
            dim = self.dimensions.get(self.key_dimension.currentData())
            return dim is not None and column in (*dim.key_columns, *dim.attributes)
        purpose = {
            GRAIN: "dimension_candidate", DIMENSIONS: "dimension_candidate", FACT: "fact_candidate",
        }.get(self.step)
        return purpose is None or self.purposes.get(column) == purpose

    def _suggest_column_purposes(self):
        missing = [column for column in self.columns if column not in self.purposes]
        for column in missing:
            index = self.columns.index(column)
            values = [row[index].strip() for row in self.sample.rows if row[index].strip()]
            measure_name = MEASURE_NAME_RE.search(column)
            if KEY_SUFFIX_RE.search(column) or ATTR_SUFFIX_RE.search(column) or (PERIOD_RE.search(column) and not measure_name):
                self.purposes[column] = "dimension_candidate"
                continue
            try:
                numbers = [Decimal(value) for value in values]
            except InvalidOperation:
                self.purposes[column] = "fact_candidate" if measure_name else "dimension_candidate"
                continue
            leading_zero = any(value.isdecimal() and len(value) > 1 and value[0] == "0" for value in values)
            if numbers and all(number.is_finite() for number in numbers):
                self.purposes[column] = "dimension_candidate" if leading_zero and not measure_name else "fact_candidate"
            elif not values and measure_name:
                self.purposes[column] = "fact_candidate"
        count = sum(column in self.purposes for column in missing)
        self._refresh_badges()
        self._refresh()
        self._message(self.t("suggested_purposes").format(count=count))

    def _set_column_purposes(self, columns, purpose):
        if purpose not in _PURPOSES:
            return
        in_use = self._assignments(include_grain=True)
        blocked = [f"{column} · {', '.join(in_use[column])}" for column in columns
                   if column in in_use and self.purposes.get(column) not in (purpose, "excluded")]
        if blocked:
            self._message(self.t("purpose_in_use").format(columns="\n".join(blocked)))
            return
        for column in columns:
            self.purposes[column] = purpose
            if purpose == "excluded":
                self.excluded.add(column)
            else:
                self.excluded.discard(column)
        self._clear_checked_columns()
        self._refresh_badges()
        self._refresh()
        self._message()

    def _refresh_selection(self):
        cols = self._selected_columns()
        shown = ", ".join(cols[:3]) + (f" +{len(cols) - 3}" if len(cols) > 3 else "")
        self.selected.setText(
            self.t("selected_columns").format(names=shown) if shown else self.t("choose_columns")
        )
        self.selected.setToolTip(", ".join(cols))
        self.apply.setEnabled(bool(cols))
        self.clear_checks.setEnabled(bool(cols) and not self.busy)
        eligible = set(self._pending_columns()) if self.step == FACT else set(self.columns)
        self.select_visible.setEnabled(
            not self.busy and any(column in eligible and not self.table.isColumnHidden(index)
                                  for index, column in enumerate(self.columns))
        )
        self.set_key.setEnabled(self.step == GRAIN and bool(self._checked_grain))
        self._refresh_fact_assignment()

    def _refresh_grain_header(self):
        if self.step not in _CHECK_STAGES:
            self._header_step = None
            if self.source_header.checked_sections is not None:
                self.source_header.show_checks(None)
            return
        if self._header_step != self.step:
            self._header_step = self.step
            self._selection_anchor = None
            self._checked_columns.clear()
            if self.step == GRAIN:
                self._checked_grain = set(self._grain_columns())
            elif self.step == NATURAL_KEYS:
                self._natural_checks.clear()
            self.table.clearSelection()
            self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        checked = self._stage_checks()
        self.source_header.show_checks({
            index for index, column in enumerate(self.columns) if column in checked
        })

    def _toggle_grain_column(self, index):
        if self.step not in _CHECK_STAGES or self.busy or not 0 <= index < len(self.columns) or self.table.isColumnHidden(index):
            return
        column = self.columns[index]
        checked = self._stage_checks()
        if self.source_header.shift_click:
            anchor = self._selection_anchor
            if anchor is None:
                self._selection_anchor = index
                anchor = index
            header = self.source_header
            start, end = sorted((header.visualIndex(anchor), header.visualIndex(index)))
            for position in range(start, end + 1):
                logical = header.logicalIndex(position)
                if not header.isSectionHidden(logical):
                    checked.add(self.columns[logical])
        else:
            self._selection_anchor = index
            if column in checked:
                checked.remove(column)
            else:
                checked.add(column)
        self._message("")
        self._refresh_grain_header()
        self._refresh_selection()
        if self.step == NATURAL_KEYS:
            self._refresh_natural_status()
        elif self.step == GRAIN:
            self._refresh_navigation()

    def _stage_checks(self):
        if self.step == GRAIN:
            return self._checked_grain
        if self.step == NATURAL_KEYS:
            dimension = self.dimensions.get(self.key_dimension.currentData())
            if dimension is not None:
                return self._natural_checks.setdefault(dimension.name, set(dimension.key_columns))
        return self._checked_columns

    def _assign_period(self, columns):
        if len(columns) != 1 or columns[0] not in self._grain_columns():
            self._message(self.t("choose_period"))
            return
        self._change_period_role(columns[0])
        self.grain_only.discard(self.period_column)
        self.measures.pop(self.period_column, None)
        self.excluded.discard(self.period_column)
        self._clear_checked_columns()
        self._message()
        self._refresh_badges()
        self._refresh()

    def _change_period_role(self, column):
        # Older drafts keep the period separate from the other row keys.
        if column != self.period_column and self.period_column and self.period_column not in self.row_keys:
            self.row_keys = (self.period_column, *self.row_keys)
        self.period_column = column

    def _set_row_key(self):
        columns = tuple(column for column in self.columns if column in self._checked_grain)
        if self.step != GRAIN or not columns:
            return
        self.row_keys = columns
        self.grain_only.intersection_update(columns)
        if self.period_column not in columns:
            self.period_column = ""
        for column in self.row_keys:
            self.measures.pop(column, None)
            self.excluded.discard(column)
        self._refresh_grain()
        self._refresh_badges()
        self._refresh_issues()
        self._message()

    def _refresh_target(self):
        self._set_options(self.target, [(name, name) for name in self.dimensions] + [(self.t("create_dim"), None)])
        self._refresh_editor()

    def _refresh_editor(self):
        kind = self.role.currentData()
        classifying = self.step == CLASSIFY
        assigning = self.step in (DIMENSIONS, FACT)
        natural = self.step == NATURAL_KEYS
        dimension_stage = self.step in (DIMENSIONS, NATURAL_KEYS)
        has_overview = assigning or natural
        overview = has_overview and self.overview_button.isChecked()
        editing = (classifying or assigning) and not overview
        self.overview_button.setVisible(has_overview)
        if dimension_stage:
            self.overview_button.setText(self.t("dimension_edit" if overview else "dimension_overview"))
        else:
            self.overview_button.setText(self.t("edit_columns" if overview else "overview"))
        self.help.setVisible(not overview)
        self.side_fill.setVisible(not overview)
        self.overview_hint.setVisible(overview)
        self.overview_tree.setVisible(overview)
        if overview:
            self.overview_hint.setText(self.t("dimension_overview_help" if dimension_stage else "overview_hint"))
            if dimension_stage:
                self._populate_dimension_overview()
            else:
                self._populate_overview()
        for widget in self.assign_widgets:
            widget.setVisible(editing)
        self.period_label.setVisible(editing and self.step == DIMENSIONS)
        self.purpose_counts.setVisible(classifying)
        self.suggest_purposes.setVisible(classifying)
        bulk = editing and self.step in (CLASSIFY, FACT)
        self.select_visible.setVisible(bulk)
        self.select_visible.setText(self.t("select_pending_short" if self.step == FACT else "select_visible"))
        self.select_visible.setToolTip(self.t("select_pending_facts" if self.step == FACT else "select_visible"))
        self.clear_checks.setVisible(bulk)
        if classifying:
            counts = [f"{self.t(key)} {sum(value == key for value in self.purposes.values())}" for key in _PURPOSES]
            self.purpose_counts.setText(" · ".join(counts))
        for widget in self.dim_widgets:
            widget.setVisible(editing and kind == "group_dimension")
        for widget in self.measure_widgets:
            widget.setVisible(editing and kind == "measure")
        quantity = self.unit.currentData() == "unit_quantity"
        show_measure = editing and kind == "measure"
        self.currency.setVisible(show_measure and self.unit.currentData() in _MONEY_UNITS)
        self.scale_label.setVisible(show_measure and not quantity)
        self.scale.setVisible(show_measure and not quantity)
        for widget in self.natural_widgets:
            widget.setVisible(natural and not overview)
        if natural:
            self._refresh_natural_status()
        self._refresh_fact_assignment()
        if has_overview:
            self.help.setText(self._help_text())

    def _quantity_candidates(self, columns):
        return [
            column for column in columns
            if (column in self.measures and self.measures[column].kind == "quantity") or _QUANTITY_NAME.search(column)
        ]

    def _measure_unit_type(self, measure):
        if measure.column in self.subtotals:
            return "unit_subtotal"
        if measure.kind == "quantity":
            return "unit_quantity"
        if measure.kind == "cost":
            return "unit_cost"
        return "unit_value" if measure.unit else "unit_other"

    def _quantity_warning(self, columns):
        names = ", ".join(columns[:3])
        if len(columns) > 3:
            names += f" +{len(columns) - 3}"
        return self.t("fact_quantity_warning").format(count=len(columns), columns=names)

    def _refresh_fact_assignment(self):
        editing = self.step == FACT and not self.overview_button.isChecked() and self.role.currentData() == "measure"
        cols = self._selected_columns() if editing else ()
        self.fact_summary.setVisible(bool(cols))
        self.fact_scale_suggestion.hide()
        if not cols:
            return
        unit_type = self.unit.currentData()
        money = unit_type in _MONEY_UNITS
        currency = self.currency.text().strip().upper()
        quantity = unit_type == "unit_quantity"
        unit = self.t(_FACT_UNIT_LABELS.get(unit_type, "amount_measure"))
        if money and currency:
            unit += f" · {currency}"
        scale = "" if quantity else self.t("fact_selection_scale").format(scale=self.scale.currentIndex())
        if money:
            scale += self.t("fact_money_precision").format(precision=_MONEY_PRECISION)
        text = self.t("fact_selection").format(count=len(cols), unit=unit, scale=scale)
        candidates = self._quantity_candidates(cols) if money else []
        if candidates:
            text += "\n" + self.t("fact_quantity_count").format(count=len(candidates))
        changed = [column for column in cols if column in self.measures
                   and self._measure_unit_type(self.measures[column]) != unit_type]
        if changed:
            text += "\n" + self.t("fact_type_changes").format(count=len(changed))
        self.fact_summary.setText(text)
        details = [self._quantity_warning(candidates)] if candidates else []
        details.extend(
            f"{column} · {self.t(_FACT_UNIT_LABELS[self._measure_unit_type(self.measures[column])])} → "
            f"{self.t(_FACT_UNIT_LABELS.get(unit_type, 'amount_measure'))}" for column in changed
        )
        self.fact_summary.setToolTip("\n".join(details))
        suggestion = self._sample_scale_for(cols) if money else None
        if suggestion is not None:
            self.fact_scale_suggestion.setText(self.t("fact_scale_suggestion").format(scale=suggestion))
            self.fact_scale_suggestion.setToolTip(self.t("fact_scale_suggestion_help"))
            self.fact_scale_suggestion.setEnabled(suggestion != self.scale.currentIndex() and not self.busy)
            self.fact_scale_suggestion.show()

    def _fill_suggested_scale(self):
        scale = self._sample_scale_for(self._selected_columns())
        if scale is not None:
            self.scale.setCurrentIndex(scale)

    def _sample_column_digits(self, column):
        if column not in self._sample_digits:
            index = self.columns.index(column)
            integer = scale = 0
            has_number = False
            for row in self.sample.rows:
                try:
                    number = Decimal(row[index])
                except InvalidOperation:
                    continue
                if not number.is_finite():
                    continue
                has_number = True
                integer = max(integer, number.adjusted() + 1) if number else integer
                scale = max(scale, required_decimal_scale(number))
            self._sample_digits[column] = (integer, scale) if has_number else None
        return self._sample_digits[column]

    def _sample_scale_for(self, columns):
        if not columns or self.sample is None:
            return None
        digits = []
        for column in columns:
            observed = self._sample_column_digits(column)
            if observed is None:
                return None
            digits.append(observed)
        scale = max(fraction for _, fraction in digits)
        if scale >= self.scale.count():
            return None
        if any(whole + scale > _MONEY_PRECISION for whole, _ in digits):
            return None
        return scale

    def _apply_assignment(self):
        cols = self._selected_columns()
        if not cols:
            return
        role = self.role.currentData()
        if self.step == CLASSIFY:
            self._set_column_purposes(cols, role)
            return
        if self.step == DIMENSIONS:
            self._apply_dimension_group(cols, role)
            return
        if self.step != FACT or role not in _EDIT_ROLES[FACT]:
            return
        if role == "measure" and set(cols).intersection(self._grain_columns()):
            self._message(self.t("keep_grain"))
            return
        unit_type = self.unit.currentData()
        currency = self.currency.text().strip().upper()
        money = unit_type in _MONEY_UNITS
        if role == "measure" and money and (len(currency) != 3 or not currency.isascii() or not currency.isalpha()):
            self._message(self.t("input_needed"))
            return

        quantity = unit_type == "unit_quantity"
        scale = 0 if quantity else self.scale.currentIndex()
        if role == "measure":
            for column in cols:
                current = self.measures.get(column)
                if not money and current is not None and scale > current.precision:
                    self._message(self.t("measure_scale_limit").format(column=column, precision=current.precision))
                    return
            candidates = self._quantity_candidates(cols) if money else []
            if candidates and not confirm_dialog(self, self.t("apply"), self.t("fact_quantity_confirm").format(
                warning=self._quantity_warning(candidates), count=len(cols), currency=currency,
            )):
                return
        for column in cols:
            self.subtotals.discard(column)
            self.excluded.discard(column)
            if role == "measure":
                current = self.measures.get(column) or Measure(column, column)
                self.measures[column] = replace(
                    current, precision=_MONEY_PRECISION if money else current.precision,
                    scale=scale, unit="qty" if quantity else currency if money else "",
                    kind="quantity" if quantity else "cost" if unit_type == "unit_cost" else "value",
                )
                if unit_type == "unit_subtotal":
                    self.subtotals.add(column)
            else:
                self.measures.pop(column, None)
        self._finish_assignment()

    def _finish_assignment(self):
        self._refresh_badges()
        self._refresh_grain()
        self._refresh_issues()
        self._clear_checked_columns()
        self._apply_column_filter()
        self._message()

    def _apply_dimension_group(self, columns, role):
        if role == "period":
            self._assign_period(columns)
            return
        if role == "fact_identity" and any(col not in self.row_keys or col == self.period_column for col in columns):
            self._message(self.t("fact_identity_required"))
            return

        target = None
        if role == "group_dimension":
            target = self.target.currentData()
            if target is None:
                entered, accepted = QInputDialog.getText(self, self.t("create_dim"), self.t("dim_name"))
                if not accepted:
                    return
                target = entered.strip()
                if not target or any(name.casefold() == target.casefold() for name in self.dimensions):
                    self._message(self.t("input_needed"))
                    return
        moves = [f"{name} · {column}" for name, dim in self.dimensions.items() if name != target
                 for column in columns if column in (*dim.key_columns, *dim.attributes)]
        if moves and not confirm_dialog(
            self, self.t("dimension_overview"), self.t("move_dimension_columns").format(columns="\n".join(moves))
        ):
            return

        for name, current in list(self.dimensions.items()):
            if name == target:
                continue
            keys = tuple(column for column in current.key_columns if column not in columns)
            attrs = tuple(column for column in current.attributes if column not in columns)
            if keys != current.key_columns or attrs != current.attributes:
                self.confirmed_keys.discard(name)
                if keys or attrs:
                    self.dimensions[name] = replace(current, key_columns=keys, attributes=attrs)
                else:
                    del self.dimensions[name]
        if target is not None:
            current = self.dimensions.get(target, Dimension(target, ()))
            attrs = tuple(dict.fromkeys((*current.attributes, *(col for col in columns if col not in current.key_columns))))
            if attrs != current.attributes:
                self.confirmed_keys.discard(target)
            self.dimensions[target] = replace(current, attributes=attrs)
        self.grain_only.difference_update(columns)
        if role == "fact_identity":
            self.grain_only.update(columns)
        if role == "clear" and self.period_column in columns:
            self._change_period_role("")
        self._refresh_target()
        self.target.setCurrentIndex(self.target.findData(None))
        self._finish_assignment()

    def _natural_dimension_changed(self):
        if self.step == NATURAL_KEYS:
            self._apply_column_filter()
            self._refresh_natural_status()

    def _refresh_natural_status(self):
        self._refresh_badges()
        name = self.key_dimension.currentData()
        confirmed = self.confirmed_keys.difference(self._changed_natural_keys())
        status = "key_confirmed" if name in confirmed else "key_pending"
        self.key_status.setText(self.t("key_progress").format(
            done=len(confirmed), total=len(self.dimensions), status=self.t(status)
        ) if name else "")
        keys = self._stage_checks()
        stats, issue = self._natural_sample()
        self.confirm_natural.setEnabled(bool(keys) and not self.busy and issue is None)
        self.confirm_natural.setToolTip(self.t("natural_issue_tip") if issue is not None else "")
        self.key_issue.setVisible(issue is not None and not self.overview_button.isChecked())
        self.key_sample.clear()
        if stats is not None:
            self.key_sample.setText(self.t("natural_stats").format(**stats))
        self._refresh_navigation()

    def _natural_sample(self):
        dim = self.dimensions.get(self.key_dimension.currentData())
        keys = self._stage_checks()
        if dim is None or not keys or self.sample is None:
            return None, None
        indices = {column: index for index, column in enumerate(self.columns)}
        members = (*dim.key_columns, *dim.attributes)
        key_indices = [indices[column] for column in members if column in keys]
        attr_indices = [indices[column] for column in members if column not in keys]
        authority = indices.get(dim.authority_column)
        values = {}
        unique = set()
        conflicting = set()
        blank = 0
        issue = None
        for row_index, row in enumerate(self.sample.rows):
            key = tuple(row[index] for index in key_indices)
            empty = next((index for index in key_indices if not row[index].strip()), None)
            if empty is not None:
                blank += 1
                if issue is None:
                    issue = row_index, empty
                continue
            unique.add(key)
            scoped = (key, row[authority] if authority is not None else "")
            attrs = tuple(row[index] for index in attr_indices)
            previous = values.setdefault(scoped, attrs)
            if previous != attrs:
                conflicting.add(key)
                if issue is None:
                    column = next(ci for ci, old, new in zip(attr_indices, previous, attrs) if old != new)
                    issue = row_index, column
        return dict(rows=len(self.sample.rows), keys=len(unique), blank=blank, conflicts=len(conflicting)), issue

    def _show_natural_issue(self):
        _stats, issue = self._natural_sample()
        if issue is None:
            return
        row, column = issue
        self.table.scrollTo(self.table.model().index(row, column), QAbstractItemView.ScrollHint.PositionAtCenter)
        self._message(f"{row + 1} · {self.columns[column]}")

    def _changed_natural_keys(self):
        return {name for name, keys in self._natural_checks.items()
                if name in self.dimensions and keys != set(self.dimensions[name].key_columns)}

    def _confirm_natural_key(self):
        name = self.key_dimension.currentData()
        selected = self._stage_checks()
        if self.step != NATURAL_KEYS or name not in self.dimensions or not selected:
            return
        if self._natural_sample()[1] is not None:
            self._message(self.t("natural_issue_tip"))
            return
        current = self.dimensions[name]
        members = set((*current.key_columns, *current.attributes))
        keys = tuple(column for column in self.columns if column in members and column in selected)
        attributes = tuple(column for column in self.columns if column in members and column not in selected)
        self.dimensions[name] = replace(current, key_columns=keys, attributes=attributes)
        self.confirmed_keys.add(name)
        self._refresh_natural_status()
        self._message()

    def _assignments(self, *, include_grain=True):
        result = {}
        for dim in self.dimensions.values():
            for columns, role in ((dim.key_columns, "dim_key"), (dim.attributes, "dim_attr")):
                for column in columns:
                    result.setdefault(column, []).append(f"{self.t(role)} · {dim.name}")
        for column in self.measures:
            result.setdefault(column, []).append(self.t("subtotal_measure" if column in self.subtotals else "measure"))
        for column in self.excluded:
            result.setdefault(column, []).append(self.t("excluded"))
        if self.period_column:
            result.setdefault(self.period_column, []).append(self.t("period"))
        if include_grain:
            for column in self.row_keys:
                result.setdefault(column, []).append(self.t("grain_key"))
        return result

    def _populate_overview(self):
        roles = self._assignments(include_grain=False)
        scoped = [name for name in self.columns if self._column_in_stage(name)]
        groups = (
            ("overview_assigned", [name for name in scoped if name in roles]),
            ("overview_unassigned", [name for name in scoped if name not in roles]),
        )
        tree = self.overview_tree
        expanded = [tree.topLevelItem(i).isExpanded() for i in range(tree.topLevelItemCount())]
        scroll_position = tree.verticalScrollBar().value()
        tree.clear()
        for index, (label, columns) in enumerate(groups):
            group = QTreeWidgetItem(tree, [self.t(label).format(count=len(columns))])
            for column in columns:
                detail = " / ".join(roles.get(column, ()))
                measure = self.measures.get(column)
                if measure is not None and measure.unit:
                    detail += f" ({measure.unit})"
                text = f"{column}\n{detail}" if detail else column
                item = QTreeWidgetItem(group, [text])
                item.setData(0, Qt.ItemDataRole.UserRole, column)
                item.setToolTip(0, text)
                if not self._column_in_stage(column):
                    item.setDisabled(True)
            group.setExpanded(expanded[index] if expanded else label == "overview_unassigned")
        tree.verticalScrollBar().setValue(scroll_position)

    def _populate_dimension_overview(self):
        tree = self.overview_tree
        tree.clear()
        if self.period_column:
            self._overview_item(tree, self.period_column, self.t("period"))
        confirmed = self.confirmed_keys.difference(self._changed_natural_keys())
        for name, dim in self.dimensions.items():
            status = "key_confirmed" if name in confirmed else "key_pending"
            group = QTreeWidgetItem(tree, [self.t("dimension_status").format(name=name, status=self.t(status))])
            for column in (*dim.key_columns, *dim.attributes):
                role = ("dim_key" if column in dim.key_columns else "dim_attr") if name in confirmed else ""
                self._overview_item(group, column, self.t(role) if role else "", name)
            group.setExpanded(True)
        waiting = self._ungrouped_columns()
        group = QTreeWidgetItem(tree, [self.t("overview_unassigned").format(count=len(waiting))])
        for column in waiting:
            self._overview_item(group, column)
        group.setExpanded(True)
        if self.grain_only:
            group = QTreeWidgetItem(tree, [self.t("fact_identity")])
            for column in self.columns:
                if column in self.grain_only:
                    self._overview_item(group, column)
        count = sum(purpose == "fact_candidate" for purpose in self.purposes.values())
        facts = self.t("unnumbered_facts").format(count=count)
        item = QTreeWidgetItem(tree, [facts])
        item.setToolTip(0, facts)

    @staticmethod
    def _overview_item(parent, column, detail="", dimension=None):
        text = f"{column}\n{detail}" if detail else column
        item = QTreeWidgetItem(parent, [text])
        item.setData(0, Qt.ItemDataRole.UserRole, column)
        item.setData(0, Qt.ItemDataRole.UserRole + 1, dimension)
        item.setToolTip(0, text)

    def _open_overview_column(self, item, _index):
        column = item.data(0, Qt.ItemDataRole.UserRole)
        if self.step == NATURAL_KEYS:
            dimension = item.data(0, Qt.ItemDataRole.UserRole + 1)
            if dimension not in self.dimensions:
                return
            self.key_dimension.setCurrentIndex(self.key_dimension.findData(dimension))
        if column is not None:
            self._jump(column)

    def _refresh_badges(self):
        if self.step == REVIEW:
            return
        assignments = self._assignments()
        groups = {}
        if self.step == DIMENSIONS:
            groups = {column: dim.name for dim in self.dimensions.values() for column in (*dim.key_columns, *dim.attributes)}
        natural_key_label = ""
        if self.step == NATURAL_KEYS:
            name = self.key_dimension.currentData()
            confirmed_key = name in self.confirmed_keys and name not in self._changed_natural_keys()
            natural_key_label = self.t("dim_key" if confirmed_key else "natural_candidate")
        selected = self._stage_checks() if self.step == NATURAL_KEYS else set()
        confirmed = set(self._grain_columns())
        amber = QBrush(QColor("#FFF0CA"))
        amber_text = QBrush(QColor("#714109"))
        default = QBrush()
        recolor = {self._highlighted_period, self.period_column}
        for index, column in enumerate(self.columns):
            header = self.table.horizontalHeaderItem(index)
            badges = assignments.get(column, [])
            is_period = column == self.period_column
            if header is not None:
                label = badges[0].split(" · ")[0] if badges else ""
                if self.step == CLASSIFY:
                    label = self.t(self.purposes.get(column, "unclassified"))
                elif self.step == GRAIN:
                    label = self.t("grain_key") if column in confirmed else ""
                elif self.step == DIMENSIONS:
                    group = groups.get(column)
                    label = " · ".join(filter(None, (self.t("period"), group))) if is_period else (
                        group or (self.t("grain_key") if column in confirmed else "")
                    )
                elif self.step == NATURAL_KEYS and self._column_in_stage(column):
                    label = natural_key_label if column in selected else self.t("dim_attr")
                elif is_period:
                    label = self.t("period")
                title = ("◆ " if self.step != GRAIN and column in confirmed else "") + column
                header.setText(title + (f"\n{label}" if label else ""))
                details = (column, label, *badges, self.t("header_check_help") if self.step in _CHECK_STAGES else "")
                header.setToolTip("\n".join(dict.fromkeys(filter(None, details))))
            if column not in recolor:
                continue
            if header is not None:
                header.setBackground(amber if is_period else default)
                header.setForeground(amber_text if is_period else default)
            for row in range(self.table.rowCount()):
                item = self.table.item(row, index)
                if item is not None:
                    item.setBackground(amber if is_period else default)
                    item.setForeground(amber_text if is_period else default)
        self._highlighted_period = self.period_column

    def _unassigned(self):
        assignments = self._assignments()
        return [column for column in self.columns if column not in assignments]

    def _sample_duplicate_groups(self, *, within_period=False):
        if self.sample is None or not self.row_keys or (within_period and not self.period_column):
            return ()
        indices = tuple(self.columns.index(column) for column in self._grain_columns())
        period_index = self.columns.index(self.period_column) if within_period else None
        groups = {}
        for index, row in enumerate(self.sample.rows):
            grain = tuple(row[index] for index in indices)
            if period_index is not None:
                if any(not value.strip() for value in grain):
                    continue
                period = row[period_index]
                if period != period.strip():
                    continue
                try:
                    _period_kind(period)
                except ValueError:
                    continue
            groups.setdefault(grain, []).append(index)
        return tuple(rows for rows in groups.values() if len(rows) > 1)

    def _refresh_issues(self):
        unassigned = self._pending_columns()
        self.unassigned.setVisible(self.step in (CLASSIFY, DIMENSIONS, FACT))
        self.unassigned.setEnabled(bool(unassigned) and not self.busy)
        self.unassigned.setText(self.t("unassigned").format(count=len(unassigned)))
        self._refresh_navigation()

    def _jump_to_unassigned(self):
        columns = self._pending_columns()
        if columns:
            self._jump(columns[0])

    def _pending_columns(self):
        if self.step == CLASSIFY:
            return [column for column in self.columns if column not in self.purposes]
        if self.step == DIMENSIONS:
            return self._ungrouped_columns()
        return [column for column in self._unassigned() if self.purposes.get(column) == "fact_candidate"]

    def _ungrouped_columns(self):
        assigned = self._assignments(include_grain=False)
        return [column for column in self.columns if self.purposes.get(column) == "dimension_candidate"
                and column not in assigned and column not in self.grain_only]

    def _jump(self, column):
        self._selection_anchor = None
        self.overview_button.setChecked(False)
        index = self.columns.index(column)
        if self.table.isColumnHidden(index) and self._column_in_stage(column):
            self.purpose_filter.setCurrentIndex(self.purpose_filter.findData("all_columns"))
            self.column_search.clear()
        scroll_bar = self.table.verticalScrollBar()
        position = scroll_bar.value()
        row = max(0, self.table.rowAt(0))
        if self.table.isColumnHidden(index):
            return
        if self.step != NATURAL_KEYS:
            self._checked_columns = {column}
            self._refresh_grain_header()
            self._refresh_selection()
        if self.table.rowCount():
            self.table.scrollTo(self.table.model().index(row, index))
            scroll_bar.setValue(position)
        self.table.setFocus()

    def _model(self):
        name = self.name.text().strip()
        return MartModel(
            name, name, tuple(self.dimensions.values()), tuple(self.measures.values()),
            self.period_column, row_key_columns=self.row_keys,
            excluded_columns=tuple(column for column in self.columns if column in self.excluded),
            source_delimiter=self.sample.delimiter, source_encoding=self.sample.encoding,
        )

    def save_draft(self):
        if self.sample is None or self.busy:
            return
        if self.step == GRAIN and self._checked_grain != set(self._grain_columns()):
            self._message(self.t("confirm_grain"))
            return
        if self.step == NATURAL_KEYS and (changed := self._changed_natural_keys()):
            self._message(self.t("confirm_all_natural").format(dimensions=", ".join(sorted(changed))))
            return
        try:
            model = self._model()
            if self.draft_path.is_file():
                saved = json.loads(self.draft_path.read_text(encoding="utf-8"))
                saved_name = saved["model"]["name"]
                if (saved.get("source"), saved_name) != (str(self.path), model.name) and not confirm_dialog(
                    self, self.t("save"), self.t("replace_draft").format(name=saved_name)
                ):
                    return
            atomic_write_json(self.draft_path, {
                "version": 3, "source": str(self.path), "source_hash": self.sample.source_hash, "columns": list(self.columns),
                "model": asdict(model), "step": min(self.step, FACT),
                "purposes": self.purposes, "subtotals": sorted(self.subtotals),
                "grain_only": sorted(self.grain_only), "confirmed_keys": sorted(self.confirmed_keys),
            }, windows_user_owned=True)
        except PermissionError:
            self._message(self.t("draft_access_denied").format(path=self.draft_path))
        except (OSError, ValueError, KeyError, TypeError) as error:
            self._message(error)
        else:
            self._saved_design = self._design_state()
            self._message(self.t("saved"))
            self._refresh()

    def _design_state(self):
        return repr((str(self.path), self.name.text().strip(), self.period_column, self.row_keys, sorted(self.dimensions.items()),
                     sorted(self.measures.items()), sorted(self.purposes.items()), sorted(self.subtotals),
                     sorted(self.excluded), sorted(self.grain_only), sorted(self.confirmed_keys)))

    def has_unsaved_design(self):
        """Opening a CSV alone is not work to lose; choices made after that are."""
        if self.sample is None or self.result is not None:
            return False
        # Ticked columns that were not confirmed yet are choices too.
        return (self._design_state() != self._saved_design
                or self.step == GRAIN and self._checked_grain != set(self._grain_columns())
                or self.step == NATURAL_KEYS and bool(self._changed_natural_keys()))

    def restore_draft(self):
        if self.busy:
            return
        try:
            data = json.loads(self.draft_path.read_text(encoding="utf-8"))
            model = model_from_dict(data["model"])
            columns = set(data["columns"])
            used = {model.period_column, *model.row_key_columns, *model.excluded_columns, *(m.column for m in model.measures)}
            for dim in model.dimensions:
                used.update((*dim.key_columns, *dim.attributes))
            if (data["version"] not in (1, 2, 3) or not isinstance(data.get("step", SOURCE), int)
                    or used.difference(columns, {""})):
                raise ValueError(self.t("schema_changed"))
            if data["version"] >= 2:
                purposes = data["purposes"]
                fact = {measure.column for measure in model.measures}
                excluded = set(model.excluded_columns)
                dimensions = used.difference(fact, excluded, {""})
                if (
                    not isinstance(purposes, dict)
                    or set(purposes).difference(columns)
                    or any(value not in _PURPOSES for value in purposes.values())
                    or set(data.get("subtotals", ())).difference(fact)
                    or any(purposes.get(column) != purpose for purpose, names in (
                        ("dimension_candidate", dimensions), ("fact_candidate", fact), ("excluded", excluded)
                    ) for column in names)
                ):
                    raise ValueError(self.t("schema_changed"))
            if data["version"] == 3 and (
                set(data.get("grain_only", ())).difference(model.row_key_columns)
                or set(data.get("confirmed_keys", ())).difference(dim.name for dim in model.dimensions if dim.key_columns)
            ):
                raise ValueError(self.t("schema_changed"))
            path = Path(data["source"])
        except PermissionError:
            self._message(self.t("draft_access_denied").format(path=self.draft_path))
            return
        except (OSError, ValueError, KeyError, TypeError) as error:
            self._message(error)
            return
        if self.sample is None or confirm_dialog(self, self.t("restore"), self.t("restore_confirm")):
            if self.result is not None:
                self._reset()
                self._refresh()
            elif self.step == REVIEW:
                # Leave the review so that a failed read is not reported as a failed first load.
                self._return_to_step(FACT)
            self.open_source(path, data)

    def _stage_requirements(self):
        if self.step == SOURCE:
            return [
                (self.sample is not None, self.t("need_source")),
                (bool(self.name.text().strip()), self.t("need_name")),
            ]
        if self.step == CLASSIFY:
            total = len(self.columns)
            done = total - len(self._pending_columns())
            purposes = self.purposes.values()
            return [
                (done == total, self.t("purpose_progress").format(done=done, total=total)),
                ("dimension_candidate" in purposes, self.t("need_dim_short")),
                ("fact_candidate" in purposes, self.t("need_fact_short")),
            ]
        if self.step == GRAIN:
            confirmed = bool(self.row_keys) and self._checked_grain == set(self._grain_columns())
            return [(confirmed, self.t("grain_progress"))]
        if self.step == DIMENSIONS:
            pending = len(self._pending_columns())
            requirements = [
                (bool(self.period_column), self.t("period_progress")),
                (bool(self.dimensions), self.t("group_progress").format(count=len(self.dimensions))),
                (pending == 0, self.t("group_remaining").format(count=pending)),
            ]
            if not self.row_keys:
                requirements.append((False, self.t("grain_progress")))
            grouped = [column for dim in self.dimensions.values() for column in (*dim.key_columns, *dim.attributes)]
            if len(grouped) != len(set(grouped)):
                requirements.append((False, self.t("no_overlaps")))
            duplicates = self._sample_duplicate_groups(within_period=True)
            if duplicates:
                requirements.append((False, self.t("period_duplicate_warning").format(count=len(duplicates))))
            return requirements
        if self.step == NATURAL_KEYS:
            pending = set(self.dimensions).difference(self.confirmed_keys) | self._changed_natural_keys()
            return [(not pending, self.t("key_progress").format(
                done=len(self.dimensions) - len(pending), total=len(self.dimensions),
                status=", ".join(name for name in self.dimensions if name in pending) or self.t("key_confirmed"),
            ))]
        if self.step == FACT:
            total = sum(purpose == "fact_candidate" for purpose in self.purposes.values())
            pending = len(self._pending_columns())
            requirements = [(bool(total) and not pending, self.t("fact_progress").format(done=total - pending, total=total))]
            if total and not pending:
                try:
                    self._validated_model()
                except ValueError as error:
                    requirements.append((False, str(error)))
                else:
                    requirements.append((True, self.t("model_valid")))
            else:
                requirements.append((False, self.t("model_valid")))
            return requirements
        return []

    def _refresh_navigation(self):
        self.sql_view.setEnabled(not self.busy)
        if self.step == REVIEW:
            if self.busy:
                state = self._review_phase
            elif self.result is not None:
                state = "review_loaded"
            elif self._review_issue is not None:
                state = "review_load_failed" if self.pending is not None else "review_fix"
            elif self.pending is not None:
                state = "review_can_load"
            else:
                state = "review_waiting"
            text = self.t(state)
            self.progress.setText(text)
            self.progress.setToolTip(text)
            self.next.setToolTip(text)
            self.next.setEnabled(self._preview_model is not None and not self.busy)
            return
        requirements = self._stage_requirements()
        if SOURCE < self.step < REVIEW and not self.name.text().strip():
            requirements.append((False, self.t("need_name")))
        waiting = [label for ready, label in requirements if not ready]
        self.next.setEnabled(not waiting and not self.busy)
        prefix = self.t("stage_progress").format(done=len(requirements) - len(waiting), total=len(requirements))
        if self.busy:
            detail = self.t("busy")
        elif waiting:
            detail = self.t("stage_waiting").format(items=" · ".join(label.splitlines()[0] for label in waiting))
        else:
            detail = self.t("stage_ready")
            if self.step in (DIMENSIONS, NATURAL_KEYS, FACT):
                detail += " · " + requirements[1 if self.step == DIMENSIONS else 0][1]
        text = f"{prefix} · {detail}"
        self.progress.setText(text)
        self.progress.setToolTip("\n".join(f"{'✓' if ready else '○'} {label}" for ready, label in requirements))
        self.next.setToolTip(self.progress.toolTip())

    def _validated_model(self):
        model = self._model()
        missing = validate_mart_model(model).symmetric_difference(self.columns)
        if missing:
            raise ValueError(self.t("missing_model_roles").format(columns=", ".join(sorted(missing))))
        return model

    def _planned_sql(self):
        if self.step == REVIEW and self._preview_model is not None and not self.sql_view.statements:
            return MartEngine.schema_sql(self._preview_model)
        return ()

    def _advance(self):
        self._refresh_navigation()
        if not self.next.isEnabled():
            return
        if self.result is not None:
            self.report_requested.emit(self._published_path)
            return
        self._message()
        if self.pending is not None:
            pending = self.pending
            self._run(lambda _report: pending.publish(), self._published)
        elif self.step == REVIEW:
            model, path, digest = self._preview_model, self.path, self.sample.source_hash
            mappings = tuple(AccountMappingEntry(column, measure_type="subtotal_excluded")
                             for column in self._preview_subtotals)
            self._run(
                lambda report: prepare_new_database(
                    self.root, model.name, model, path, expected_source_hash=digest, account_mappings=mappings,
                    on_phase=lambda phase: report(0, phase),
                ),
                self._verified,
            )
        elif self.step == FACT:
            self._preview_model = self._validated_model()
            self._preview_subtotals = tuple(sorted(self.subtotals))
            self.step = REVIEW
            self._refresh_preview_choices()
        else:
            self.step += 1
        self._refresh_badges()
        self._refresh()

    def _back(self):
        self._return_to_step(max(SOURCE, self.step - 1))

    def _return_to_step(self, step):
        if self.busy or self.result is not None:
            return
        self._message()
        self._precision_issue = None
        self._suggested_scales.clear()
        self._review_issue = None
        self._show_duplicate_rows = False
        self.discard_check()
        self.sql_view.clear()
        self.step = step
        self._show_source()
        self._refresh()

    def discard_check(self):
        pending, self.pending = self.pending, None
        if pending is not None:
            try:
                pending.cleanup()
            except OSError as error:
                self._message(f"{self.t('cleanup_error')} {error}")

    def _reset(self):
        self.sql_view.clear()
        self.step = SOURCE
        self.path = None
        self.sample = None
        self._sample_digits.clear()
        self._review_issue = None
        self._show_duplicate_rows = False
        self.result = None
        self._preview_model = None
        self.dimensions.clear()
        self.grain_only.clear()
        self.confirmed_keys.clear()
        self._natural_checks.clear()
        self.measures.clear()
        self.purposes.clear()
        self.subtotals.clear()
        self.excluded.clear()
        self.row_keys = ()
        self.period_column = ""
        self.name.clear()
        self._refresh_target()
        self._show_source()

    def _run(self, operation, completed):
        if self.busy:
            return
        self.busy = True
        self._precision_issue = None
        self._suggested_scales.clear()
        self._review_issue = None
        self._review_phase = "review_publishing" if self.step == REVIEW and self.pending is not None else "review_checking"
        self._message()
        self._refresh()
        started = self.runner.start(
            "new-mart-database", self.sql_view.job(operation, stage='first_check'),
            JobCallbacks(
                on_progress=self._job_progress,
                on_success=completed,
                on_error=self._job_error,
                on_finished=self._finish_job,
            ),
        )
        if not started:
            self._finish_job()

    def _job_error(self, error):
        if self.step != REVIEW:
            self._message(error)
            return
        self._review_issue = error
        if isinstance(error, MeasurePrecisionError):
            self._precision_issue = error
            self._suggested_scales = self._suggest_decimal_scales(error)
            self._message(self.t("precision_status"))

    def _job_progress(self, _percent, phase):
        states = {"source": "review_checking", "staging": "review_staging", "totals": "review_totals"}
        if self.step == REVIEW and self.busy and phase in states:
            self._review_phase = states[phase]
            self._refresh_navigation()

    def _edit_review_issue(self):
        issue = self._review_issue
        if issue is None or self.step != REVIEW or self.busy:
            return
        if isinstance(issue, DuplicateFactRowError):
            self._return_to_step(GRAIN)
            if self._sample_duplicate_groups():
                self._toggle_duplicate_rows()
            self._message(self.t("review_duplicate").format(
                period=issue.period, lines=", ".join(map(str, issue.source_lines)),
            ))
        elif isinstance(issue, MissingModelKeyError):
            self._return_to_step(NATURAL_KEYS if issue.dimension else GRAIN)
            if issue.dimension:
                self.key_dimension.setCurrentIndex(self.key_dimension.findData(issue.dimension))
            self._jump(issue.column)
            self._message(self.t("review_missing_key").format(line=issue.source_line, column=issue.column))
        else:
            dialog = QMessageBox(self)
            dialog.setIcon(QMessageBox.Icon.Warning)
            dialog.setWindowTitle(self.t("review_error_details"))
            dialog.setText(self.t("review_generic_error"))
            dialog.setDetailedText(str(issue))
            dialog.exec()

    def _suggest_decimal_scales(self, error):
        suggestions = {}
        for column in self.columns:
            measure = self.measures.get(column)
            if measure is None or measure.kind == "quantity":
                continue
            integer, scale = self._sample_column_digits(column) or (0, 0)
            if column == error.measure.column:
                integer = max(integer, error.integer_digits)
                scale = max(scale, error.fraction_digits)
            if measure.scale < scale < self.scale.count() and integer + scale <= measure.precision:
                suggestions[column] = scale
        return suggestions

    def _edit_failed_measure(self):
        issue = self._precision_issue
        if issue is None or self.step != REVIEW or self.busy:
            return
        measure = issue.measure
        suggested = self._suggested_scales.get(measure.column, measure.scale)
        self._back()
        self.role.setCurrentIndex(self.role.findData("measure"))
        unit_type = self._measure_unit_type(measure)
        self.unit.setCurrentIndex(self.unit.findData(unit_type))
        self.currency.setText(measure.unit if measure.kind != "quantity" else "")
        self.scale.setCurrentIndex(min(suggested, self.scale.count() - 1))
        self._jump(measure.column)

    def _apply_suggested_scales(self):
        changes = self._suggested_scales.copy()
        if not changes or self.step != REVIEW or self.busy:
            return
        details = [f"{column} · {self.measures[column].scale} → {scale}" for column, scale in list(changes.items())[:8]]
        if len(changes) > len(details):
            details.append(self.t("more_scale_changes").format(count=len(changes) - len(details)))
        title = self.t("scale_suggestions").format(count=len(changes))
        if not confirm_dialog(self, title, self.t("scale_confirm").format(changes="\n".join(details))):
            return
        self._back()
        for column, scale in changes.items():
            self.measures[column] = replace(self.measures[column], scale=scale)
        self._refresh_badges()
        self._message(self.t("scale_adjusted").format(count=len(changes)))

    def _finish_job(self):
        self.sql_view.finish()
        self.busy = False
        self._refresh()

    def _verified(self, pending):
        self.pending = pending
        self._refresh_preview_choices()

    def _published(self, path):
        self.result = self.pending
        self._published_path = path
        self.pending = None
        self._message(str(path))
        self._refresh_preview_choices()
        self.created.emit()

    def _summary_text(self, key, pending):
        return self.t(key).format(scopes=len(pending.catalog["scopes"]),
                                  rows=sum(scope["rows"] for scope in pending.catalog["scopes"]))

    def _refresh_preview_choices(self):
        model = self._preview_model
        if model is None:
            return
        options = [(self.t("design_overview"), "design")]
        options.append((self.t("review_measures"), "measure_list"))
        options += [(dim.name, "dimension:" + dim.name) for dim in model.dimensions]
        options += [(self.t("fact") + " · " + model.fact_table, "fact:" + model.fact_table)]
        if self.pending is not None or self.result is not None:
            options += [(self.t("relations"), "relations"), (self.t("totals"), "totals")]
        self._set_options(self.table_choice, options)
        self._show_preview_table()

    def _show_preview_table(self):
        if self.step != REVIEW or self.table_choice.currentData() is None:
            return
        kind, _, name = self.table_choice.currentData().partition(":")
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        database = self.pending or self.result
        if kind == "measure_list":
            labels = {"value": "measure", "cost": "cost_measure", "quantity": "quantity_measure"}
            rows = [
                (m.column, self.t("subtotal_measure" if m.column in self._preview_subtotals else labels[m.kind]), m.unit, m.scale, m.precision)
                for m in self._preview_model.measures
            ]
            self._table_rows([
                self.t("review_column"), self.t("role"), self.t("unit"), self.t("scale"), self.t("fact_precision"),
            ], rows)
            return
        if kind == "design":
            model = self._preview_model
            rows = [
                (self.t("period"), "", model.period_column),
                (self.t("grain_key"), "", " × ".join(dict.fromkeys((model.period_column, *model.row_key_columns)))),
                (self.t("fact"), model.fact_table, self.t("wide_count").format(count=len(model.measures))),
            ]
            if self._preview_subtotals:
                rows.append((self.t("subtotal_measure"), model.fact_table, str(len(self._preview_subtotals))))
            for dim in model.dimensions:
                rows.append((self.t("dim_key"), dim.name, " × ".join(dim.key_columns)))
                if dim.attributes:
                    rows.append((self.t("dim_attr"), dim.name, ", ".join(dim.attributes)))
            if model.excluded_columns:
                rows.append((self.t("excluded"), "", ", ".join(model.excluded_columns)))
            self._table_rows([self.t("role"), self.t("target"), self.t("design_setting")], rows)
            self.source_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
            return
        if kind == "totals":
            rows = []
            for scope in database.reconcile["scopes"]:
                label = " / ".join(str(v) for v in scope["scope"].values())
                expected, actual = scope["expected"], scope["actual"]
                values = [(self.t("row_count"), expected["rows"], actual["rows"])]
                for measure in self._preview_model.measures:
                    metric = f"{measure.name} ({measure.unit})" if measure.unit else measure.name
                    values.append((metric, expected["sums"][measure.name], actual["sums"][measure.name]))
                rows.extend((label, metric, old, new, self.t("match" if old == new else "mismatch"))
                            for metric, old, new in values)
            self._table_rows([self.t("scope"), self.t("measure"), self.t("source_total"), self.t("actual_total"), self.t("check")], rows)
            return
        if kind == "relations":
            tables = set(database.tables)
            rows = [(table, kind, ", ".join(cols), ref or "", ", ".join(ref_cols or ()))
                    for table, kind, cols, ref, ref_cols in database.catalog["constraints"] if table in tables]
            self._table_rows(["DuckDB", "PK / FK", self.t("role"), "→ DuckDB", "→ PK"], rows)
            return
        if database is not None:
            table = ("dim_" if kind == "dimension" else "fact_") + name
            headers, rows = database.tables[table]
            self._table_rows(headers, rows)
            return
        if kind == "dimension":
            dim = self.dimensions[name]
            headers = (*dim.key_columns, *dim.attributes)
        else:
            keys = tuple(key for dim in self.dimensions.values() for key in dim.key_columns)
            headers = tuple(dict.fromkeys((self.period_column, *keys, *self.row_keys, *self.measures)))
        indices = tuple(self.columns.index(column) for column in headers)
        rows = [tuple(row[index] for index in indices) for row in self.sample.rows]
        self._table_rows(headers, list(dict.fromkeys(rows)) if kind == "dimension" else rows)
