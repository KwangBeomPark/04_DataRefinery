"""Detect when the bundled DuckDB engine cannot be loaded."""

from __future__ import annotations


def duckdb_import_error() -> ImportError | OSError | None:
    # Do not touch a database while checking whether the native module loads.
    try:
        import duckdb  # noqa: F401
    except (ImportError, OSError) as exc:
        return exc
    return None


def duckdb_unavailable_message(error: Exception, language: str = "ko") -> str:
    blocked = (
        getattr(error, "winerror", None) in (4551, 577)
        or "application control policy has blocked" in str(error).lower()
    )
    if blocked:
        return {
            "ko": "Windows 보안 정책이 DuckDB 모듈(_duckdb.pyd)의 실행을 차단했습니다. "
                  "DWH와 데이터셋 배포를 사용하려면 사내 IT에 이 모듈의 허용 여부를 확인해 주세요.",
            "en": "Windows security policy blocked the DuckDB module (_duckdb.pyd). "
                  "Contact your IT team about allowing it to use DWH and Dataset Publisher.",
            "pl": "Zasady zabezpieczeń Windows zablokowały moduł DuckDB (_duckdb.pyd). "
                  "Skontaktuj się z działem IT, aby uzyskać dostęp do DWH i publikowania zbiorów.",
        }.get(language, duckdb_unavailable_message(error, "en") if language != "en" else "")
    return {
        "ko": "DuckDB 모듈을 불러올 수 없어 DWH와 데이터셋 배포를 사용할 수 없습니다. "
              "설치 상태를 확인하거나 관리자에게 문의해 주세요.",
        "en": "The DuckDB module could not be loaded. DWH and Dataset Publisher are unavailable. "
              "Check the installation or contact your administrator.",
        "pl": "Nie można załadować modułu DuckDB. DWH i publikowanie zbiorów są niedostępne. "
              "Sprawdź instalację lub skontaktuj się z administratorem.",
    }.get(language, "The DuckDB module could not be loaded.")
