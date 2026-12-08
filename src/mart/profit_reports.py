"""Explicit role-based definitions for paired profit reports.

These helpers do not change legacy mappings or recipes. Callers must present and
confirm the proposed roles and grouping before creating candidates.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import csv
from decimal import Decimal, InvalidOperation, localcontext
from itertools import islice

from .recipes import MartRecipe

ROLES = ("kpi", "quantity", "cost", "cost_control", "exclude", "unassigned")


def suggest_report_role(name: str, measure_type: str = "amount") -> str:
    """Conservative suggestions: ambiguous fields require explicit review."""
    import re

    from .mapping import (
        _FIXED_COST_RE,
        _GENERIC_COST_RE,
        _NON_MONETARY_RE,
        _REVENUE_RE,
        _SGA_RE,
        _SUBTOTAL_RE,
        _VARIABLE_COST_RE,
    )

    text = str(name).strip()
    if re.search(r"(수량|\bqty\b|quantity)", text, re.IGNORECASE):
        return "quantity"
    if _NON_MONETARY_RE.search(text) or measure_type == "non_monetary":
        return "exclude"
    if re.search(r"(영업이익|영업손익|operating\s*profit)", text, re.IGNORECASE):
        return "kpi"
    if (_SUBTOTAL_RE.search(text) or re.search(r"(원가|비용)계$", text) or
            measure_type == "subtotal_excluded"):
        return "cost_control" if re.search(r"(원가|비용|cost|expense)", text, re.IGNORECASE) else "exclude"
    if any(pattern.search(text) for pattern in (_GENERIC_COST_RE, _VARIABLE_COST_RE, _FIXED_COST_RE, _SGA_RE)):
        return "cost"
    if _REVENUE_RE.search(text):
        return "kpi"
    return "unassigned"


def build_profit_report_recipes(model, roles: Mapping[str, str], group_by: Iterable[str]):
    """Return summary, cost detail, and control definitions for the same scope.

    Every model measure needs an explicit role; missing and invalid choices fail
    instead of silently dropping columns. Groups are selected by the caller.
    """
    def get(obj, key):
        return obj[key] if isinstance(obj, dict) else getattr(obj, key)

    measures = tuple(str(get(m, "column")) for m in get(model, "measures"))
    period = str(get(model, "period_column"))
    groups = tuple(group_by)
    if len(set(groups)) != len(groups) or period not in groups or len(groups) < 2:
        raise ValueError("월과 선택한 거래선 키를 포함해 중복 없이 집계 기준을 지정하세요")
    unknown = set(roles) - set(measures)
    missing = set(measures) - set(roles)
    invalid = {key for key, value in roles.items() if value not in ROLES or value == "unassigned"}
    if unknown or missing or invalid:
        raise ValueError(f"지표 역할 확인 필요: 알 수 없는 열={sorted(unknown)}, 누락={sorted(missing)}, 미확정/무효={sorted(invalid)}")
    kpis = tuple(col for col in measures if roles[col] in ("kpi", "quantity"))
    costs = tuple(col for col in measures if roles[col] == "cost")
    controls = tuple(col for col in measures if roles[col] == "cost_control")
    if not any(roles[col] == "kpi" for col in measures) or not costs:
        raise ValueError("보고 지표와 개별 비용이 각각 하나 이상 필요합니다")
    units = {
        str(m.get('unit', '') if isinstance(m, dict) else m.unit).strip().casefold()
        for m in get(model, "measures") if get(m, "column") in (*costs, *controls)
    }
    if len(units) > 1:
        raise ValueError("개별 비용과 원본 비용 합계의 단위를 일치시키세요")
    return (
        MartRecipe(name="거래선별 월간 요약", mode="wide_raw", group_by=groups,
                   columns=tuple(dict.fromkeys((*groups, *kpis))), exclude_zero=False),
        MartRecipe(name="비용 항목 상세", mode="long_detail", group_by=groups,
                   measures=costs, exclude_zero=True),
        MartRecipe(name="원본 비용 검산", mode="wide_raw", group_by=groups,
                   columns=tuple(dict.fromkeys((*groups, *costs, *controls))), exclude_zero=False),
    )


def reconcile_cost_rows(summary_rows, detail_rows, group_by, cost_columns):
    """Compare an explicitly chosen source control with detail by group.

    Input rows are mappings parsed from the two candidate CSVs. Duplicate
    control groups and invalid amounts are errors, not implicit zeroes.
    """
    groups = tuple(group_by)
    cost_columns = tuple(cost_columns)
    if not groups or not cost_columns:
        raise ValueError("집계 기준과 원본 개별 비용을 지정하세요")

    def number(value):
        try:
            result = Decimal(str(value))
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"금액이 유효하지 않습니다: {value!r}") from exc
        if not result.is_finite():
            raise ValueError(f"금액이 유효하지 않습니다: {value!r}")
        return result

    source = {}
    detail = {}
    with localcontext() as context:
        context.prec = 60
        for row in summary_rows:
            key = tuple(row[col] for col in groups)
            if key in source:
                raise ValueError(f"원본 비용 집계 기준이 중복됩니다: {key}")
            raw = [row[col] for col in cost_columns]
            source[key] = None if "" in raw else sum(map(number, raw), Decimal(0))
        for row in detail_rows:
            key = tuple(row[col] for col in groups)
            detail[key] = detail.get(key, Decimal(0)) + number(row["amount"])
        return [(*key, source.get(key), detail.get(key, Decimal(0)),
                 None if source.get(key) is None else source[key] - detail.get(key, Decimal(0)))
                for key in sorted(source.keys() | detail.keys())]


def compare_profit_outputs(engine, recipes, control_columns):
    """Prepare comparison results and allow approval only after costs reconcile."""
    from src.atomic_write import atomic_write_json

    root = engine.workspace.root
    costs = recipes[1].measures
    saved = {entry.source_column: entry for entry in engine.load_account_mapping()}
    bad = [col for col in costs if col not in saved or saved[col].measure_type != "amount"
           or not saved[col].major_category.strip()]
    if bad:
        raise ValueError("개별 비용을 계정 매핑에서 금액으로 분류하고 저장하세요: " + ", ".join(bad))

    manifests = [engine.create_recipe_export(recipe, comparison_only=True) for recipe in recipes]
    fingerprints = {(m["revision"], m["model_sha256"]) for m in manifests}
    if len(fingerprints) != 1 or saved != {e.source_column: e for e in engine.load_account_mapping()}:
        raise ValueError("보고서 생성 중 데이터 또는 계정 매핑이 바뀌었습니다. 다시 생성하세요.")

    def rows(manifest):
        path = root / "exports" / manifest["candidate"] / "data.csv"
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield from csv.DictReader(stream)

    summary = list(islice(rows(manifests[0]), 100))
    detail = list(islice(rows(manifests[1]), 100))
    groups = recipes[0].group_by
    reconciliation = reconcile_cost_rows(rows(manifests[2]), rows(manifests[1]), groups, costs)
    controls = {col: reconcile_cost_rows(rows(manifests[2]), rows(manifests[1]), groups, (col,))
                for col in control_columns}
    matches = bool(reconciliation) and all(row[-1] == 0 for row in reconciliation)
    if matches:
        with engine.workspace.lock():
            db = engine._connect()
            try:
                revision = int(db.execute("SELECT value FROM mart_meta WHERE key='revision'").fetchone()[0])
                if revision != manifests[0]["revision"] or saved != {e.source_column: e for e in engine._read_mappings_unlocked(db)}:
                    raise ValueError("대사 중 데이터 또는 계정 매핑이 바뀌었습니다. 다시 생성하세요.")
                for manifest in manifests[:2]:
                    manifest.pop("comparison_only")
                    atomic_write_json(root / "exports" / manifest["candidate"] / "manifest.json", manifest)
            finally:
                db.close()
    return manifests, summary, detail, reconciliation, controls, matches
