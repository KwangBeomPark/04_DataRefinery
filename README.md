*Read this in other languages: [English](README.md), [한국어](README.ko.md), [Polski](README.pl.md)*

# 💎 Data Refinery: Business Data Cleansing & Report-Ready Dataset Preparation

<p align="center">
  <img src="assets/images/data_refinery_infographic.svg" width="950" alt="Data Refinery High-Throughput Desktop ETL and In-Process OLAP Engine">
</p>

![Data Refinery workflow: source files are repaired and normalized into analysis-ready data](assets/images/manual-data-refinery.png)

> **Raw Data Cleansing · European Format Handling · Ready-to-Use Report Datasets**

**Data Refinery** is a Windows desktop application created to clean and normalize difficult raw business data into structured, reliable datasets ready for reporting and analysis.

In everyday operations, finance and sales administrative teams frequently receive messy CSV files, broken encodings, and complex promotion tables. The primary purpose of Data Refinery is to automate the repair of malformed rows, correctly parse regional number formats (such as European comma decimals), and produce consistent daily time-series or summary tables that feed directly into management reports.

## DuckDB workflows

The app opens on a **start screen**. Without a saved database it offers **View an example report** and **Start with my CSV**; otherwise it first offers **Add a monthly CSV** and **View a report** for the database you choose. The example shows a small CSV of invented numbers beside its report. It uses a temporary folder separate from your databases and deletes it when you close the window.

In **1. Create database**, choose a CSV, sort columns by purpose, confirm the columns that identify a row, group the columns that describe the same item, choose what identifies an item, set up the number columns, and review the design. Use the checkboxes above column names. Click or Ctrl+click to toggle one column, or Shift+click to check a range of visible columns. Inside the table, the ←→ keys move between columns and Space checks one. You can also drop a CSV on the first step. See the remaining requirements at the bottom and clear bulk column checks with one click. Set the period column while grouping columns. Then confirm what identifies an item in each group. The other columns in the group describe the item, and DuckDB assigns the internal ID. Review selected column types and units before applying them to number columns. Fill decimal places from a sample suggestion, then confirm. New database monetary columns use a 38-digit storage limit. Opening an earlier draft widens its monetary columns while preserving their configured decimal places. Quantity candidates require confirmation before assigning a currency. Mark source subtotals for comparing totals to keep their values available and exclude them from detailed cost aggregation. Review the design, check the entire source, and add the first data. Compare sample rows that have the same identifying values. Once the period column is set, duplicates within one period block the design. The full check shows its current stage and points back to the applicable setting for verified key or decimal errors. Review scale suggestions before applying them and rerun the full check. The same page shows actual tables and keys and compares source and database totals. The workspace's `model.json` and DuckDB store the rules for later months. **3. Manage classifications** exports an editable Excel workbook and previews changes and their impact before a verified backup and apply. **View all rows in the group** opens the selected group with its classifications and empty cells together. The first-data result and the Add a month page also open **View database structure**, which shows the data, groups, keys, relationships, added files and comparisons to recorded counts and totals. **View a report from this data** on the first-data result opens a preview of the new database right away. **2. Add a month** checks one complete CSV against the saved model and appends a new month after a verified backup. If incoming items have no classification, confirm before adding the data. From the result or a group table in **View database structure**, use the amber notice and **Fill in classifications** to export only the items without one. It identifies duplicate files and existing months. **4. Create reports** lets you duplicate the 26-column profitability preset, edit the group, period and number columns and an optional filter, then save the report for the selected database. Select a saved report and period for the next run. **Run multiple** checks the selected reports in list order and saves separate new CSVs in one folder, preserving existing files and reporting each outcome. Month correction remains planned. The existing dataset publisher and Tools remain available.

Under **4. Create reports → Excel settings**, export report definitions to an Excel workbook. Use the **Datasets** sheet to edit names, filters and run order, and the **Output columns** sheet to include, exclude or order columns. Use the existing blank row or a new row for an additional column. Import the edited copy, review the changes and apply them to the selected database's catalog. Report IDs and CSV filenames are kept. **Run multiple** follows the saved order.

On the **Datasets** sheet, give the workspace a database number once and assign unused file numbers to the reports you want to number. **Prepare CSVs for sharing** saves verified output locally and then shows a **Share with team** button. In **5. Share with team**, choose the shared folder and files, then publish. The app verifies the file copy, backs up the old shared file and updates the same filename. **Open email draft** lists the files verified in that run.

In a new database, **Monthly summary** shows every numeric column that can be summed. Columns with blanks in the first data and columns marked as subtotals are left out. If that leaves nothing, one column that can be summed is shown. Databases created earlier keep their single-column summary. A database whose period holds dates such as 2026-02-15 cannot use **Add a month**, and the app says so before you build it.

Use **More → View SQL** in work screens 1–4 to see the key DuckDB statements and a short explanation. The design review and the classification preview show planned statements. Once a job runs, the viewer shows statements sent to DuckDB, and the work screen shows their outcome. Report batches identify each report's query separately. You can copy SQL with `?` placeholders for parameter values.

The workspace model editor separates source, dimensions and measures and keeps Save below them. Initial suggestions can pair customer and ship-to as a composite key. Detail presets retain every key column. Remove ship-to explicitly from the grouping to produce a customer-level summary.

After loading data, export dimension members from the inspection page. Keep the lookup key and source columns intact, then add classification columns to their right. Recalculate and save any Excel formulas before importing the workbook and reviewing the changes. In later periods you can export only new or incomplete classifications. Reports can filter or group by these fields, and the current classification applies to historical facts.

Use **Compare customer summary and cost detail** to review groups and measure roles. The two results become eligible for approval after the selected source costs reconcile with detail. A selected source cost subtotal appears as an additional comparison.

The current source adds a flexible single-fact mart workspace inside the DWH tab along with a spacious 1200x820 **Star Schema Modeling Wizard (`MartModelWizardDialog`)**. Featuring a dual-pane layout, users can inspect up to 1,000 raw sample rows (with standalone full-screen viewer popup support) while configuring fact, measures, dimensions, and star schema relationships through a guided 4-step wizard with intelligent auto-guessing and one-click presets. Select UTF-8 CSV files, assign period, row grain, dimensions and additive measures, declare a complete scope, then load new or corrected periods. Inspect actual keys and relationships, samples and exact reconciliation before creating, reviewing and approving a purpose-specific CSV. An approved candidate can be published locally or to an approved SharePoint destination; remote readback, unverified uploads and consumer refresh are separate states.

Periods must use valid ISO months or dates consistently within a workspace; output bounds must use the same granularity. Completeness and intentionally empty-scope declarations apply to the current inputs and scope only and must be renewed after changes or an attempt. Excel connection guidance uses the selected, still-current approved candidate and its saved destination.

Fact period, partition and row-grain values remain tied to their original rows even when a dimension attribute changes. Earlier CSV candidates created before this output-semantics correction must be recreated and approved again; they are retained but cannot be republished under the current contract.

When source columns are shared by dimensions, fact values take precedence, followed by dimension natural keys and then attributes. If multiple attributes use the same source column, the first declared dimension supplies it. This contract is recorded in output semantics version 2; older candidates require recreation and approval. Excel connection guidance currently supports wide CSV candidates only.

The tested resource profile and free-space checks limit operations; they are estimates, not maximum DuckDB capacity or space guarantees. Only additive SUM measures are supported. Inventory balances and ratios need a separate period/measure design; multi-period inventory analysis is not claimed. SharePoint requires an approved tenant/client and a signed-in user. The author can copy the generated SharePoint Power Query guide, create and save a connected Excel workbook, then share it for recipients to refresh with their own accounts. The guide itself is not a connected workbook. Company authorization and recipient-PC refresh remain field verification. No release, signature or installed-app update is implied by these development changes.

## Existing capabilities

- **Modern PySide6 (Qt) Desktop UI** — Completely transitioned from legacy Tkinter to a
  modern, DPI-aware design system (Primary Blue theme, dark header, modern cards, badges, steppers)
  supporting crisp rendering on high-DPI Windows displays. Retains `--legacy-tk` fallback.
- **Dataset Publisher UI/UX Revolution (3-Step Wizard)**:
  - **Step 1: Smart File Selection & Keyword Chip Filters**: Instantly scans CSV files in the input folder;
    tag-based `+ Include (e.g. PL, sales)` and `- Exclude (e.g. backup)` chip filters with checkbox multi-selection.
    Real-time pre-flight verification of column order and required presence against dataset baseline.
  - **Step 2: 1,000-Row Sample Profiler & Auto-Guess**: Analyzes the first 1,000 rows in the background
    to auto-detect encoding, delimiters, and data types, auto-suggesting roles (Period, Key, Numeric, General)
    without tedious manual typing.
  - **Step 3: Compound Key Collision Detection**: Validates compound key uniqueness against the sample
    in real time, alerting users to duplicate groups before loading.
- **European Number (Polish Comma Decimal) Scale Distortion Fix** — Fully patched the critical bug
  where European decimal values like `1 234,56` or `12,34` were multiplied by 100x during naive comma stripping,
  using robust `make_numeric_sql_expr` regex-based casting.
- **CSV structure repair & malformed row safety** — Restores records split by
  unquoted line breaks, detects delimiters and encodings, removes invalid leading
  rows, rejects overwide rows exceeding the expected column count with clear row-number
  diagnostics without creating partial output files, and exports clean CSV/Excel files.
- **English and Polish numbers** — Recognizes `1,234.56`, `1 234,56`, and
  `1.234,56` safely while preserving decimal precision and Excel-safe large values.
- **Multilingual / Central European encoding & Self-Healing recovery** — Detects
  Central/Eastern European encodings (Windows-1250, ISO-8859-2, CP852) via multi-region
  sampling (e.g. Polish and Czech special characters). Provides manual encoding selection
  in the aggregator UI, and offers a one-click interactive recovery prompt when encoding
  mismatches occur without losing configured rules.
- **Promotion time-series normalization** — Validates Excel templates with `Promotion_Master`
  and `Support_Rules`, preserves results across tab navigation, and generates daily time series.
- **Data aggregation with rich controls** — Groups CSV rows, applies filters and
  per-column aggregation functions, calculates derived measures, and saves reusable presets.
- **Dataset accumulation, review, and publishing** — DuckDB accumulates monthly CSV data,
  replaces revised periods, and inspects period, row-count, and numeric totals before approval.
  Approved snapshots publish to CSV and generate Excel analysis templates with Power Query.
- **Real-time multilingual support** — Instant interface language switching between English, Korean, and Polish.
- **Fast per-user installation** — Runs from `%LOCALAPPDATA%\Programs\Data Refinery` in an `onedir` layout for zero unpack delay.
- **Update notification** — Checks GitHub for new stable releases in the background.

## Quality and verification status

- **v2.0.3 local regression check (2026-10-16)**: 555 tests run; 554 passed and one optional Excel COM test skipped.
  Checks cover Qt tab identity/order, three languages, retained task state and the legacy Tk order.
  Claude Opus 5.5 was consulted on the preparation/mart roadmap. These checks do not establish
  live Excel, shared-drive or newly signed release acceptance.

Aggregation now provides explicit numeric notation (`1,234.56` or `1.234,56 / 1 234,56`),
saved with presets. Invalid selected numeric values block preview/save by default; blank/`-`
counts are reported separately. Source-file aliases are rejected as output destinations and
existing results require confirmation. See the [phase A safety review](docs/PHASE_A_SAFETY_REVIEW.md).

## Data model direction

Promotion rules remain the source of truth in a compact period-based table.
The daily support file is an analytical output, not a replacement for the
source rules. Future normalizers, such as a price-history template, should use
the same pattern: preserve compact source facts and generate time-series data
only when it is needed for analysis.

## Download and run

Download the single setup file from the latest release. It installs the app
only for the current Windows user at `%LOCALAPPDATA%\Programs\Data Refinery`;
Python and extra libraries are not required.

👉 **[Download the latest installer](https://github.com/KwangBeomPark/04_DataRefinery/releases/latest)**

1. Download `App04_DataRefinery_Setup_v<version>.exe` from the latest release.
2. Run the installer. It creates **Data Refinery** shortcuts in the Start menu
   and on the desktop.
3. Use **CSV repair** for malformed delimited files, **Promotion template**
   for promotion rules and daily support data, **Data aggregator** to group and summarize a CSV file,
   or **Dataset publisher** to accumulate, review, and publish period data for Excel.
4. Results are saved beside the source data with a `YYYYMMDD_HHMM` timestamp.

Source v2.0.4 opens **Data aggregator → Dataset publisher → Promotion template →
CSV repair** in that order. Language changes retain the selected task and its inputs.
See the [data preparation and mart roadmap](docs/DATA_PREPARATION_ROADMAP.md) for
the proposed preparation workspace and phased app improvements.

The installation folder contains application binaries and bundled libraries.
Settings, logs, and working databases are stored separately:

| Purpose | Location |
| --- | --- |
| Application installation | `%LOCALAPPDATA%\Programs\Data Refinery` |
| Settings, recent configurations, diagnostic logs | `%LOCALAPPDATA%\Programs\Data Refinery\UserSetting` |
| Dataset definitions and local DuckDB working databases | `%LOCALAPPDATA%\Programs\Data Refinery\UserSetting\datasets` |
| Published CSV and connected Excel templates | The shared folder selected by the publisher |

`UserSetting` is the **user configuration and working-data subfolder inside the installation directory**. On first use, legacy settings, logs, presets, and dataset workspaces are copied into
`UserSetting` and verified. Original folders are retained as backups; existing new
settings take precedence. Shared CSV paths and Excel connections are unchanged.
The promotion template can be exported from its tab; its source copy is
`assets/templates/promotion_template.xlsx`.

To try aggregation without your own data, open `sample_data/monthly_ledger_sample.csv`
in the **Data aggregator** tab. Add `디비전` as a row group and `매출` as a value,
preview the result, then save it as CSV or Excel.

## Development

The repository keeps application code in `src`, bundled files in `assets`,
build scripts in `scripts`, installer sources in `installer`, and signed output
in `release`. See [project layout and naming rules](docs/project-structure.md)
and the [public code map](docs/CODE_MAP.md). The sole application version definition
is `src/version.py`; Python modules retain their existing snake_case names.

Run the desktop app during development with:

```powershell
python -m src.data_refinery
python -m src.data_refinery mart-run --entity PL --period 2026-Q1
```

Install the development dependencies, enable the repository-local push guard
(after checking for existing custom hooks), and run the same quality gate as CI:

```powershell
python -m pip install -r requirements-dev.txt
git config --local core.hooksPath .githooks
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
```

The gate checks dependency consistency, lint, the full application suite, signing
fault scenarios and backup safety with isolated AppData/TEMP. A failed check
blocks the push. CI also builds the installer and checks install/reinstall/removal.
See [CI failure prevention](docs/CI_RELIABILITY.md) for the investigation and limits.

Build the Windows installer with:

```powershell
.\scripts\build.ps1
```

Unsigned previews are written to `dist/staging`; `release` contains only the latest
signed official files. In the interactive Administrator PowerShell where
SimplySign is logged in, run `scripts/sign.ps1` to sign and verify, or add
`-Publish` to upload a new version. See [release instructions](docs/releasing.md).

If a processing error appears, include its error ID in a [bug report](SUPPORT.md). Diagnostic logs remain on the local PC and do not include source file contents.


Shared installation, settings, release goals, and current exceptions are documented in [Suite standardization](docs/SUITE_STANDARDIZATION.md).

Installer upgrade safeguards and the remaining signed/runtime checks are recorded in [Phase 2 review](docs/STANDARDIZATION_PHASE2_REVIEW.md).

See the [public code map](docs/CODE_MAP.md), [user-data backup and restore guide](docs/USER_DATA.md), and [phases 3–5 review](docs/STANDARDIZATION_PHASE3_5_REVIEW.md). The default backup includes all UserSetting files, including workspace databases; user-selected external inputs and published files require separate backup. The desktop menu is labelled Updates / About to match its actions.


2026-10-16 release preparation version: 2.0.4 includes reordered tabs, aggregation source/numeric protection and shared Windows quality checks. Signing and publication remain separate release steps. New public releases contain only `App04_DataRefinery_Setup_v<version>.exe` plus manifest/checksums. Existing published versions stay unchanged. See the [v2.0.4 notes](docs/release-notes/RELEASE_NOTES_v2.0.4.md) and [current release checklist](RELEASE_CHECKLIST.md).
