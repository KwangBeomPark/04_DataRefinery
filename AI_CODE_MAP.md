# AI 코드맵 — Data Refinery

현재 구현의 진입점, 책임과 변경 계약을 설명합니다. 과거 검증 기록은 품질 계획·릴리스 노트를 참고합니다.

## 1. 앱 실행과 버전

- 기본 UI: PySide6(Qt). 상단 업무 메뉴에서 새 DB 만들기를 기본으로 열고, 기존 DWH 및 데이터셋 배포도 같은 메뉴에서 엽니다. 오른쪽 보조 도구는 CSV 복구·집계·프로모션을 엽니다. 레거시 Tkinter 경로를 보존합니다.
- 정제 탭 등 후속 제품 제안은 `docs/DATA_PREPARATION_ROADMAP.md`에서 관리합니다. 제안 기능과 현재 구현을 구분합니다.
- A단계 첫 구현은 `data_aggregator.py`의 원본 경로 보호·엄격 수치 검사, Qt 숫자 표기 선택과 `preset_manager.py`의 표기 저장입니다. 동작·검증 경계는 `docs/PHASE_A_SAFETY_REVIEW.md`를 따릅니다.
- 개발 실행: `python -m src.data_refinery` 또는 `run_app.bat`.
- 버전 표시: `python -m src.data_refinery --version`.
- 레거시 UI: `python -m src.data_refinery --legacy-tk`. Tkinter 호환 소스·테스트는 유지합니다.
- 앱 버전의 유일한 정의: `src/version.py`의 `__version__`.
- CLI·Qt·Tkinter는 같은 버전을 import하고, spec·빌드·설치 검증은 `version.py`를 읽습니다.
- 고정 의존성: `requirements.txt` (Python 3.13, PySide6 Essentials, pandas, DuckDB, openpyxl, Windows Excel COM, PyInstaller).

## 2. 설치와 저장 경로

| 용도 | 경로 | 소유 코드 |
| --- | --- | --- |
| 앱 설치·번들 라이브러리 | **`%LOCALAPPDATA%\Programs\Data Refinery`** | `installer/setup.iss` |
| 설정·최근 작업·진단 로그 | `%LOCALAPPDATA%\Programs\Data Refinery\UserSetting` | `src/app_paths.py` (`update_checker.application_data_directory()` 호환 wrapper) |
| 데이터셋 설정·로컬 DuckDB 작업 DB | `%LOCALAPPDATA%\Programs\Data Refinery\UserSetting\datasets` | `src/dataset_config.py`의 `get_default_storage_dir()` |
| 공개 CSV·Excel 템플릿 | 데이터셋에 지정한 공유 배포 폴더 | `src/dataset_engine.py`, `src/dataset_excel.py` |

설정·로그·데이터셋은 설치 폴더 안의 `UserSetting`에 통일합니다. `src/app_paths.py`가
경로를 관리하며 기존 로컬 자료를 최초 실행 시 복사·검증합니다. 원본은 보존하고
기존 새 자료를 우선하며 완료 표식으로 재이관을 막습니다. 설치 AppId·Excel 연결은 유지합니다.
이름·저장소 구조와 정리 범위는 [프로젝트 구조 규칙](docs/project-structure.md)을 따릅니다.

## 3. 실행 흐름

```mermaid
flowchart TD
    Entry[src/data_refinery.py main] --> QtApp[src/qt/app.py]
    QtApp --> Window[src/qt/main_window.py MainWindow]
    Window --> DWH[src/qt/tabs/dwh_tab.py]
    DWH --> Mart[src/qt/widgets/mart_workspace.py]
    Mart --> MartWizard[src/qt/widgets/mart_model_wizard.py]
    MartWizard --> MartAutoGuess[src/mart/auto_guess.py]
    MartAutoGuess --> Profiler[src/dataset_profiler.py]
    Mart --> MartEngine[src/mart/engine.py]
    Window --> Tools[src/qt/tabs/data_tools_tab.py]
    Tools --> Csv[src/qt/tabs/csv_tab.py]
    Tools --> Promo[src/qt/tabs/promotion_tab.py]
    Window --> Agg[src/qt/tabs/aggregator/tab.py]
    Window --> Publisher[src/qt/tabs/dataset/tab.py]
    Csv --> CsvEngine[src/csv_processing.py]
    Promo --> PromoEngine[src/promotion_normalizer.py]
    Agg --> AggEngine[src/data_aggregator.py]
    Publisher --> Wizard[src/qt/tabs/dataset/wizard.py]
    Wizard --> Profiler[src/dataset_profiler.py]
    Publisher --> DatasetEngine[src/dataset_engine.py]
    DatasetEngine --> WorkingDB[로컬 DuckDB 작업 DB]
    DatasetEngine --> SharedCSV[공유 폴더 CSV]
    Publisher --> Excel[src/dataset_excel.py]
    Excel --> Workbook[Power Query · 데이터 모델 · 피벗 XLSX]
```

## 4. 주요 모듈 책임과 변경 계약

범용 마트는 `src/mart/model.py` 모델, `storage.py` 공간 표식·잠금·설계도 복제 목록(`BLUEPRINT_FILES`), `mapping.py` 계정·지표 분류 매핑(`AccountMappingEntry`, 대/중/소분류·부호·소계/비금액 제외·XLSX/CSV 왕복), `recipes.py` 마트 레시피(`MartRecipe`: `wide_rollup`, `long_detail`, `wide_raw`), `engine.py` 범위 적재·실제 카탈로그·대사·후보 승인·`clone_blueprint`·`create_recipe_export`·`reconcile_recipe_export`, `capacity.py` 자원 사전 점검(최대 512열·512지표·16차원·100만 행·정밀도 38, `ExportDefinition`/`MartRecipe` 지원), `publication.py` 조건부 SharePoint 게시, `excel.py` SharePoint M 안내로 구성됩니다. UI는 `src/qt/widgets/mart_workspace.py`이며 3단계 워크플로(1단계 DB 구축·적재 `db_tabs`, 2단계 계정·지표 매핑, 3단계 레시피·정합성 대사·`deploy_tabs` 배포)와 상단 `설계도 복제`/`workflow_guide_banner`를 제공하고 DWH의 기존 화면(`dwh_legacy`)은 전환 시에만 지연 검사해 보존합니다. 작업 DB·원본 보관·후보·토큰이 없는 로컬 배포 설정은 `UserSetting/datasets/mart_workspaces/<작업>/`에 두며, 레거시 DWH 설정(`settings.yaml`, `account_mapping.yaml`)은 `src/config_loader.py`가 번들/소스에서 `UserSetting/datasets/dwh_legacy/config/`로 원자 시딩해 임의 실행 경로에서도 설정 누락 없이 동작합니다. Excel M 안내는 연결된 XLSX를 생성하지 않습니다. 회사 권한과 다른 사용자 Excel 새로고침은 별도 검증 대상입니다.

기간은 유효한 ISO 월(`YYYY-MM`), 일(`YYYY-MM-DD`) 또는 6자리 월(`YYYYMM`)로 작업 공간 내 입도를 고정하고 출력 경계도 일치시킵니다. 수치 열은 지수 표기(`5.95E-11`)를 포함한 표본에서 열별 무손실 `(precision, scale)`을 자동 산정하고 Python `Decimal` 정규화 후 고정소수점 문자열로 스테이징합니다. `duplicate_grain_policy="sum"`일 때는 적재 전 동일 행 기준을 DuckDB `Group & Sum`으로 압축·대사하며, 다기간/다중 분할 파일은 `inspect_source_scopes()`·`load_all_scopes()`로 순차 적재합니다. 범위·입력·모델 변경과 적재 시도 후 UI 완성/빈 범위 선언을 지웁니다. Excel 안내 생성은 작업 공간 잠금 아래 승인·후보 무결성·리비전·모델·세대를 검증한 매니페스트 열과 저장된 대상에 결속됩니다. 모델 및 UI 설정은 공통 원자 저장을 사용하며 적재 완료 후 편의 설정 저장 실패는 별도 경고합니다.

표본·출력에서는 팩트의 기간·분할·행 기준이 동명 Type1 차원 속성보다 우선합니다. 후보 매니페스트의 출력 의미 버전과 현재 모델 해시·기간 경계는 승인·안내·로컬/원격 게시 전에 검증합니다. 의미 버전이 없거나 이전인 후보는 보존하고 새 후보 생성과 재승인을 요구합니다.

차원 Excel 왕복은 `dimension_excel.py`와 `mart_dimension_excel.py`에서 처리합니다. DuckDB에 복합 자연키별 사용자 속성을 저장하고, 미리보기 승인과 적용 사이에 작업공간·리비전·파일 해시를 확인합니다. 기존 팩트와 모델 계약을 유지하며, 표본과 출력 쿼리에서 현재 사용자 분류를 읽습니다. `profit_reports.py`와 `profit_preview.py`는 거래선별 요약과 비용 상세 후보를 비교합니다. 두 결과의 대사 전과 별도 검산 결과는 게시용 후보에서 제외합니다.

공유 열의 표본·출력 우선순위는 팩트 → 모든 차원의 자연키 → 차원 속성입니다. 같은 역할의 중복은 선언 순서상 첫 차원이 담당합니다. 출력 의미 버전 2 미만은 재생성해야 하며, Excel M 안내는 가로형 후보로 제한합니다. `ui.json`의 인식된 필드가 잘못된 구조나 값이면 원본을 보존하고 편의 설정만 기본값으로 열어 별도 경고합니다.

| 모듈 | 책임 | 변경 시 주의 |
| --- | --- | --- |
| `src/data_refinery.py` | CLI 진입점·Qt/레거시 선택·`mart-run` DWH CLI, 기존 Tkinter 화면 | 기본은 Qt, 버전은 `src.version`에서 import |
| `src/dwh/` (`mart_config.py`, `extractor.py`, `dimension_builder.py`, `fact_builder.py`, `serving_loader.py`) | 법인·기간 격리 추출, 영속 대리키(`dim_key_registry`)·공통 차원(`Dim_*`), P&L Wide-to-Long·워터폴·미매핑(`-1`, `unmapped_codes.csv`) 팩트(`Fact_*`), Fan-out 방지 Drill-Across AI 마트 뷰(`v_ai_mart_pnl_inventory_price`) 및 LLM 스키마 사전 생성 | `UserSetting/datasets/dwh_<entity>` 격리, 대리키 재할당 금지, 통화 단순 합산 금지 |
| `src/qt/app.py` | QApplication·폰트·테마·자산 경로 초기화 | 개발/번들 자산 탐색을 함께 유지 |
| `src/qt/ui_state.py` | "Explain, don't block" 마이크로 넛지 헬퍼·비활성 사유 바인딩 (`set_button_enabled_with_nudge`) | 툴팁과 활성화 상태 동기화, 비활성 시 사유와 해결 행동을 함께 노출 |
| `src/sample_data.py` | 테스트 및 시연용 DWH 샘플 원천 데이터(마스터 2종, P&L, 재고, 가격) 합성 생성 | 실데이터 보존 가드 준수, 기본 경로는 `UserSetting` DWH 설정 경로 |
| `src/qt/main_window.py` | 업무 메뉴·보조 도구·언어·시작 시 백그라운드 업데이트 확인 | 업무 엔진과 화면 책임 분리, 24시간 주기 확인·원클릭 업데이트 배지·자동 확인 토글 제공 |
| `src/qt/widgets/start_page.py`, `src/qt/widgets/empty_state.py` | 앱 시작 화면(예제·내 CSV·기존 DB 이어서)과 DB 없는 화면의 `첫 CSV로 시작` 안내 | 화면 이동은 신호로 `main_window.py`에 맡긴다. 폴더 읽기 실패를 빈 목록으로 표시하지 않는다 |
| `src/qt/widgets/page_helpers.py` | 업무 화면이 함께 쓰는 진행 막대, 강조 버튼 하나 고르기, 선택 상자 폭, 긴 열 이름 줄바꿈, 끌어다 놓은 파일 확인 | 화면마다 따로 만들지 않는다. 강조 버튼은 한 화면에 하나만 둔다 |
| `src/qt/error_text.py` | 엔진 오류 중 자주 나오는 것을 화면 언어의 해결 안내로 바꾼다 | 오류 문구를 열쇠로 쓰므로 `src/mart`의 문구를 바꾸면 함께 바꾼다(시험이 확인). 모르는 오류는 원문을 그대로 보여준다 |
| `src/mart/practice.py`, `src/qt/widgets/practice_dialog.py` | 지어낸 자료로 만드는 연습용 DB와 예제 창 | 실제 DB 폴더를 쓰지 않는다. 창이 만든 임시 폴더만 작업이 끝난 뒤 삭제하고, 공유 기능은 숨긴다 |
| `src/qt/widgets/new_database_page.py`, `src/mart/new_database.py` | 새 작업공간의 CSV 용도 분류, 한 행을 구분하는 열, 대상별 묶음(차원), 대상을 구분하는 열(Natural Key), 숫자 열(가로형 지표), 초안, 전체 검증 및 첫 자료 넣기. 화면에는 쉬운 말을 쓰고 코드의 이름은 `dimension`·`fact`·`measure` 그대로 둔다 | 임시 DuckDB에서 전체 대사한 후 새 공간으로 이동. 기존 `MartModel`·`model.json`·DuckDB 메타데이터를 공유하므로 다음 적재와 호환 |
| `src/qt/widgets/database_view_page.py`, `src/mart/database_view.py` | 첫 자료 넣기 완료 및 월 자료에서 여는 `DB 구조 보기`, 3번 화면에서 선택한 묶음의 전체 행을 여는 `묶음 전체 자료 보기` | 기존 작업공간을 읽기 전용으로 조회. 기간·키·지표 열 조건과 페이지, 기록된 행 수·지표 합계 및 미기록 범위 행 검사. 차원 조회에 빈 관리 분류가 있으면 해당 작업공간·차원 매핑으로 연결 |
| `src/qt/widgets/dimension_mapping_page.py`, `src/mart/dimension_excel.py` | 번호가 붙은 `3. 대상별 분류 관리`의 Excel 내보내기·미리보기·백업 후 반영 | 작업공간 잠금 안에서 영향·리비전·파일 해시를 확인하고, DB 사본과 로그를 보존한 뒤 관리 열과 값을 반영 |
| `src/qt/widgets/monthly_load_page.py`, `src/mart/monthly_load.py`, `src/mart/update_backup.py` | `2. 월 자료 추가`의 신규 월 CSV 검사와 누적 적재 | 저장 모델 기준으로 한 달치 파일을 검사하고, 이미 적재한 월은 변경하지 않는다. 작업공간 잠금 안에서 백업 검증 후 적재하며 변경 전후 기록을 남긴다. 입력에 미분류가 있으면 백업 전에 확인하고 적재 후 해당 차원 매핑으로 연결 |
| `src/qt/widgets/customer_report_page.py`, `src/mart/customer_report.py` | `4. 보고서 뽑기`의 26열 템플릿, 차원·팩트 열과 선택 필터 편집, 저장한 데이터셋의 순차 실행 | 정의는 작업공간 `report_catalog.json`에서 관리. DuckDB를 읽기 전용으로 조회하고 검산 후 로컬 새 CSV에 저장. 백업에 카탈로그 포함. 기본 월별 집계의 열은 새 DB를 만들 때 `mart_meta`의 `monthly_measures`에 한 번 기록하며, 기록이 없는 DB는 첫 지표 하나만 유지 |
| `src/qt/jobs.py`, `src/background_jobs.py` | Qt 타이머 연동·백그라운드 실행·콜백 | UI 갱신은 UI 스레드에서 수행 |
| `src/qt/widgets/sql_view.py`, `src/mart/sql_activity.py` | 1~4번 화면의 주요 SQL 설명·보기·복사 | 호출 지점에서 선택한 문장만 현재 작업 범위에서 수집. 바인딩 값을 저장하지 않으며 예정 SQL은 실사용 템플릿에서 생성 |
| `src/qt/widgets/team_share_page.py`, `src/mart/team_share.py` | 4번의 검산 CSV 준비와 5번 공유 폴더 배포·메일 초안 | DB별 로컬 준비 목록, 대상 폴더 잠금, 기존 공유본 백업, 교체 전후 파일 해시 확인 |
| `src/mart/report_excel.py`, `src/qt/widgets/report_excel_dialog.py` | 4번의 데이터셋 설정 Excel 내보내기·가져오기, 변경 검토 | DB와 내보낸 설정을 식별하고 동일한 변경을 잠금 안에서 확인한 뒤 카탈로그를 일괄 저장 |
| `src/csv_processing.py` | CSV/TXT/Excel 파싱·숫자·인코딩·안전한 출력 | 원본 덮어쓰기·불완전한 결과 파일 방지 |
| `src/promotion_normalizer.py` | 프로모션 입력 검증·정규화·일별 출력 | 압축 기준 규칙과 일별 분석 결과를 구분 |
| `src/data_aggregator.py`, `src/aggregator_fields.py` | 대용량 집계·수식·필터·필드 상태 | 업무 로직을 UI로 이동하지 않음 |
| `src/preset_manager.py`, `src/session_memory.py` | 프리셋·파일별 최근 집계 설정 | 손상된 편의 설정은 주 작업을 막지 않음 |
| `src/qt/tabs/dataset/tab.py` | 배포 탭·누적·검수 승인·공개·Excel 생성 | 긴 작업의 중복 실행·설정 변경 차단 |
| `src/qt/tabs/dataset/wizard.py` | 파일 선별·역할 추천·복합키 진단 | 단계 이동 전 필수값 검증, 표본 진단을 전체 검증과 구분 |
| `src/mart/auto_guess.py` | 표본 기반 스타 스키마 자동 추정 및 역할(기간, 키, 지표, 차원) 매핑, `infer_decimal_precision_scale` 무손실 정밀도 산정 | 프로파일러와 Kimball 계약 연동, 코드·명칭 쌍 키 우선, Wide 수치 구간 빈 열 포섭 |
| `src/mart/mapping.py`, `src/mart/recipes.py` | `AccountMappingEntry` 분류·키워드 자동 추천·XLSX/CSV 왕복(`mapping.py`), `MartRecipe` 3모드(`wide_rollup`, `long_detail`, `wide_raw`)·프리셋(`recipes.py`) | `mart_account_mapping` 테이블 + `mappings.json` / `recipes.json` 동기화, 소계·비금액 이중집계 차단, `Decimal` 오차 0 대사 |
| `src/qt/widgets/mart_workspace.py`, `src/qt/widgets/mart_model_wizard.py` | 3단계 마트 작업공간(`db_tabs`, 계정 매핑 스튜디오, 레시피·대사·`deploy_tabs`, `설계도 복제`), 대형 스타 스키마 마법사(1200x820) | 기존 위젯 속성·하위 탭 계약 유지, `apply_language` 번역 동기화, 중복 행 Group & Sum 원클릭 전환 |
| `src/dataset_profiler.py` | 표본 기반 타입·역할 추천(과학적 지수 표기·엄격 기간 매칭 포함) | 대용량 전체 로드 없이 분석 |
| `src/dataset_config.py` | DatasetDefinition·DatasetRegistry·배포 경로 | 같은 배포 폴더 중복 등록 차단, 스키마 변경 시 승인 무효화 |
| `src/dataset_engine.py` | 기간 누적·교체·검수·승인·CSV 공개 | 아카이브된 이전 기간 보존, 반쪽 기간 교체 차단 |
| `src/dataset_excel.py` | Excel COM으로 연결·데이터 모델·피벗 XLSX 생성 | 제작자 Excel 필요, 소비자는 추가 설치 불필요 |
| `src/data_mapper.py`, `src/mapper_ui.py` | 규칙 매핑 엔진·별도 Tkinter 화면 | 기능 소스 보존, 현재 기본 네 탭에는 매핑 화면이 연결되지 않음 |
| `src/app_paths.py`, `src/config_loader.py` | 설치·UserSetting 경로·기존 자료 이관·레거시 DWH 설정(`dwh_legacy`) 원자 시딩 | 원본 보존·사본 해시 검증·DB 사용 중 차단·반복 이관 방지·임의 CWD/번들 실행 시 자동 시딩 |
| `src/update_checker.py`, `src/qt/widgets/update_dialog.py` | GitHub 릴리스 조회·업데이트 설정·인앱 설치 파일 다운로드·서명 검증 후 무음 업그레이드(`/SILENT` · `/AUTORELAUNCH=1`) | 네트워크·서명 실패가 주 앱/사용자 데이터를 손상하지 않게 함 |
| `src/data_refinery_launcher.py` | 설치 앱 탐색·공식 설치 파일 다운로드·서명 확인 | 공식 URL·파일명·서명자 검증 유지 |
| `src/diagnostics.py`, `src/file_reveal.py` | 진단 ID·로그·결과 파일 찾기 | 원본 내용·민감한 경로를 로그에 노출하지 않음 |

레거시 화면은 `aggregator_ui.py`, `aggregator_dialogs.py`, `dataset_ui.py`, `ui_components.py`,
`ui_field_list.py`, `ui_dnd.py`를 사용합니다. 기본 Qt 화면과 별도로 유지하며, 앱의 언어 문자열은 `src/i18n.py`를 공유합니다.

## 5. 데이터셋 배포 계약

1. 파일·열·기준년월·키·수치·숫자 형식을 설정합니다. 프로파일러는 추천을 제공하며 실제 적재는 엔진이 검증합니다.
2. 새 월은 추가, 수정 월은 교체합니다. 같은 자료 재실행 시 중복 누적하지 않습니다.
3. 이전 입력을 아카이브해도 누적 과거 기간은 보존합니다. 수정 월 기여 파일 일부가 빠지면 교체를 차단합니다.
4. 검수 승인 후에만 공개합니다. 설정·입력이 바뀌면 기존 승인으로 배포하지 않습니다.
5. CSV 공개 실패 시 이전 공개본 복원을 시도합니다. 여러 파일을 갱신하므로 정전·네트워크 단절에서의 단일 트랜잭션을 보장하지 않습니다.
6. 표시 이름 변경 시 고정 CSV 이름은 유지합니다. 공유 폴더 경로 변경은 소비자 Excel 연결 변경을 요구합니다.
7. 소비자 Excel은 공유 CSV를 Power Query로 읽고 데이터 모델·피벗을 새로고침합니다. 로컬 작업 DuckDB를 공유 DB로 열지 않습니다.
8. 실환경 공유 드라이브의 파일 잠금·동시 접근은 별도의 수동 검증 항목입니다.

## 6. 자산·샘플·패키징

- 사용 중 아이콘: `assets/icons/icon.ico`.
- 문서 이미지: `assets/images/manual-data-refinery.png`, `manual-data-aggregator.png`, `manual-promo-normalizer.png`.
- 프로모션 템플릿: `assets/templates/promotion_template.xlsx`가 유일한 원본이며 UI에서 내보냅니다.
- 집계 예제: `sample_data/monthly_ledger_sample.csv`, `sample_data/sample_preset.json`.
- 자산은 개발 시 저장소 `assets/`, PyInstaller onedir에서는 `_internal/assets/`에서 찾습니다.
- 앱 spec: `installer/data_refinery.spec` (DuckDB·COM·필요 Qt 모듈 포함).
- 런처 spec: `installer/data_refinery_launcher.spec`.
- 설치 설계도: `installer/setup.iss`, 앱 식별자는 기존 값을 유지합니다. 번들·출력 폴더는 컴파일러 매개변수로 주입합니다.
- 빌드: `scripts/build.ps1` (앱·런처·미서명 설치 검증본), 서명·공식 스테이징·선택 게시: `scripts/sign.ps1`.
- 설치 파일: `App04_DataRefinery_Setup_v<version>.exe` 한 개 (과거 이름은 읽기 호환), 앱: `App04_DataRefinery_v<version>.exe`.
- 런처: `App04_DataRefinery_Launcher.exe` (과거 `Luncher` 오타 수정).
- `build/`, `dist/`, `release/`, `tools/`는 Git 제외입니다. 최신 공식 파일만 `release/`에, 서명 기록과 보호 파일은 `tools/release-history/`에 보관합니다.
- 릴리즈 노트 원본은 `docs/release-notes/`, 배포 절차는 `docs/releasing.md`에 있습니다. `SHA256SUMS.txt`는 자기 자신을 제외한 공식 폴더의 모든 파일을 포함합니다.

## 7. 검증 진입점

```powershell
python -m pip install -r requirements-dev.txt
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
python -m src.data_refinery --version
```

`scripts/check.ps1`은 로컬·일반 빌드·CI 공통 검사입니다. 의존성 일관성, src/tests/scripts 린트,
전체 Python 테스트, 별도 Windows PowerShell의 서명 실패 주입·백업 검사를 순서대로 실행합니다.
AppData/TEMP는 매번 `build/checks-<id>`에 격리하고 종료 시 환경·작업 폴더를 복원합니다.
`.githooks/pre-push`는 같은 검사를 실행하며 `git config --local core.hooksPath .githooks`로 활성화합니다.
`tests/test_windows_quality_gate.py`는 임시 SUBST 드라이브에서 집계 보호 테스트를 실행하고,
네 가지 외부 명령 실패가 검사 중단·실패 종료로 전달되는지 확인합니다.
조사 근거와 범위는 `docs/CI_RELIABILITY.md`에 기록합니다.

Qt 테스트는 offscreen 실행을 포함합니다. Windows CI는 린트·테스트·미서명 빌드·설치/제거를 점검합니다.
`scripts/smoke_installer.ps1`은 임시 CI 러너 전용이며 설치된 GUI의 수동 사용성까지 검증하지 않습니다.
실제 Excel COM 테스트는 `DATAREFINERY_EXCEL_TESTS=1`로 활성화합니다. 최종 배포에는 별도의 서명·타임스탬프·체크섬 검증이 필요합니다.


## 2026-10-07 공통 정비 1단계

- 공통 기준·현재 예외: [SUITE_STANDARDIZATION.md](docs/SUITE_STANDARDIZATION.md).
- 수정·자동 검사·설치 흐름 소스 점검·후속 과제: [STANDARDIZATION_PHASE1_REVIEW.md](docs/STANDARDIZATION_PHASE1_REVIEW.md).
- `UserSetting/`, 로컬 환경 파일, 개인 키는 Git 제외 대상이며 실제 사용자 자료·기존 배포물은 유지합니다.

## 2026-10-07 공통 정비 2단계

- `installer/setup.iss`: `PrepareToInstall`에서 등록·경로·구형 EXE 해시를 기록하고, 추가 Restart Manager 리소스를 등록합니다. 첫 `BeforeInstall`에서 잠금 차단, `CurStepChanged(ssDone)`에서 새 EXE 해시 확인 후 사전 확인된 구형 leaf만 정리합니다. 현재·더 높은 버전 및 UserSetting은 보존합니다.
- `tests/test_installer_upgrade.py`: 설치를 진행하지 않는 Pascal 정책 시험. Application Control 차단은 실행 통과 대신 skip으로 구분합니다.
- 결과·한계: [STANDARDIZATION_PHASE2_REVIEW.md](docs/STANDARDIZATION_PHASE2_REVIEW.md).

## 2026-10-08 공통 정비 3–5단계

- 공개 역할 안내: docs/CODE_MAP.md, 백업·복원 계약: docs/USER_DATA.md.
- src/atomic_write.py: 고유 sibling 임시 파일 쓰기·flush/fsync·닫기·os.replace. 업데이트 설정, DatasetRegistry, 최근 작업과 프리셋에서 공유합니다. 실패 시 원본 직접쓰기 fallback이 없습니다.
- src/qt/main_window.py 메뉴는 실제 업데이트/저장소/About 항목에 맞춰 이름을 수정했습니다. src/i18n.py의 update_info_menu는 세 언어로 제공하고 상태줄 버전에서 구현 라이브러리 이름을 제거했습니다.
- scripts/build.ps1의 테스트 게이트에 공통 scripts/test_user_data_backup.ps1을 연결했습니다. LOCALAPPDATA/APPDATA는 검사 폴더로 격리합니다.
- tests/test_atomic_settings.py: flush·replace 실패, 다른 임시 파일 보존, 사용자 명시값 및 DB 정의 삭제 실패 시 DB 보존 검수.
- docs/project-structure.md의 사전 사용자 수정은 보존하고 설치 설계 참조 한 줄만 installer/setup.iss로 정정했습니다. 현재 역할은 공개 CODE_MAP에서 안내합니다.
- 자동 검증·미실행 실제 게이트: docs/STANDARDIZATION_PHASE3_5_REVIEW.md.
- 교차 검수 반영: DatasetRegistry._read_datasets_for_update는 저장/삭제 전에 기존 JSON·읽기 오류를 전파하여 빈 목록으로 원본을 덮어쓰지 않습니다. UI list_datasets의 조회 fallback은 유지합니다. 최종 전체 회귀 534개 실행, OK(2 skipped).
- 구조 문서의 이전 release 트리는 원문을 보존한 이전 메모로 표시하고 현재 installer/build/dist/release 역할 표를 별도로 추가했습니다.
- 최종 총괄 검수 반영: update_checker.save_settings는 기존 settings.json을 UTF-8 JSON object로 확인한 후 저장합니다. 읽기/형식 실패는 OSError로 차단하여 표시용 기본값으로 손상 원본을 덮어쓰지 않습니다. 테스트는 원본 JSON/UTF-8/권한 오류별 바이트 보존을 확인합니다.
최종 일반 settings.json 보호 반영 후 전체 격리 회귀 535개 실행, OK(2 skipped).
- 마지막 교차 검수 반영: session_memory는 손상·잘못된 entry를 고유 .bak에 flush/fsync하고 원본 bytes와 비교한 후 편의 복구합니다. 사본/읽기 실패는 본 업무를 실패시키지 않고 저장을 건너뜁니다. 일반 JSON writer 전체에 형식 guard를 넣지 않아 preset 명시 overwrite·legacy list는 유지합니다. 최종 전체 격리 회귀 536개 실행 OK(2 skipped).
