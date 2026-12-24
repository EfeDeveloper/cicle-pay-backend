"""
Convierte el texto que el modelo de visión copia del comprobante en valores del contrato.

Los modelos pequeños leen bien el texto, pero se equivocan al convertirlo: devuelven
6.87 para "$6.870" o copian el período sugerido. Por eso el modelo solo transcribe y
la interpretación de importes y fechas se hace aquí.
"""

import re
import unicodedata
from datetime import date
from typing import Any, Dict, Optional

_NUMBER = re.compile(r"\d+(?:[.,']\d+|[ \u00a0]\d{3}(?!\d))*")
_ISO_DATE = re.compile(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)")
_NUMERIC_DATE = re.compile(r"(?<!\d)(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})(?!\d)")
_DAY_MONTH_NAME = re.compile(
    r"(?<!\d)(\d{1,2})[\s\-/]*(?:de\s+)?([a-z]{3,})\.?[\s,\-/]*(?:de[l]?\s+)?(\d{4})(?!\d)"
)
_MONTH_NAME_DAY = re.compile(r"([a-z]{3,})\.?\s+(\d{1,2})(?:\s*,\s*|\s+)(?:de[l]?\s+)?(\d{4})(?!\d)")

_MONTHS = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "aug": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11,
    "dic": 12, "dec": 12,
}
_PAID_PREFIXES = ("paid", "pag", "aprob", "approv", "exit", "complet", "cancelad")


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn").strip()


def parse_amount(text: Any) -> float:
    """
    Interpreta un importe impreso: "$6.870", "26,316.00 COP", "$792.000,00".

    Un separador seguido de tres dígitos es de miles; en dinero no hay tres decimales.
    """
    raw = str(text) if text is not None and not isinstance(text, bool) else ""
    match = _NUMBER.search(raw)
    if not match or "-" in raw[: match.start()]:
        raise ValueError("El importe no es legible.")

    number = re.sub(r"[ \u00a0']", "", match.group())
    decimal_separator = max(number.rfind("."), number.rfind(","))
    if decimal_separator == -1:
        return float(number)

    integer, decimals = number[:decimal_separator], number[decimal_separator + 1 :]
    if len(decimals) == 3:
        integer, decimals = integer + decimals, ""
    return float(re.sub(r"[.,]", "", integer) + "." + (decimals or "0"))


def _safe_date(year: int, month: int, day: int) -> Optional[date]:
    try:
        return date(year + 2000 if year < 100 else year, month, day)
    except ValueError:
        return None


def parse_date(text: Any) -> Optional[date]:
    """
    Interpreta una fecha impresa. Las numéricas ambiguas se leen como día/mes;
    solo se usa mes/día cuando es la única lectura posible (8/17/2026).
    """
    if not isinstance(text, str):
        return None
    value = _plain(text)

    if match := _ISO_DATE.search(value):
        return _safe_date(*map(int, match.groups()))
    if match := _NUMERIC_DATE.search(value):
        first, second, year = map(int, match.groups())
        return _safe_date(year, second, first) or _safe_date(year, first, second)
    if match := _DAY_MONTH_NAME.search(value):
        day, name, year = match.groups()
    elif match := _MONTH_NAME_DAY.search(value):
        name, day, year = match.groups()
    else:
        return None
    month = _MONTHS.get(name[:3])
    return _safe_date(int(year), month, int(day)) if month else None


def normalize_status(value: Any) -> str:
    """Ante un estado desconocido devuelve "pending", que el usuario puede corregir."""
    if isinstance(value, str) and _plain(value).startswith(_PAID_PREFIXES):
        return "paid"
    return "pending"


def normalize_receipt_fields(fields: Dict[str, Any], default_period: str) -> Dict[str, Any]:
    """Pasa de los campos transcritos por el modelo a los de AdditionalExpensePayload."""
    receipt_date = parse_date(fields.get("date_text"))
    return {
        "name": fields.get("name"),
        "amount": parse_amount(fields.get("total_text")),
        "category": fields.get("category"),
        "description": fields.get("description"),
        "dueDay": receipt_date.day if receipt_date else None,
        "periodKey": receipt_date.strftime("%Y-%m") if receipt_date else default_period,
        "status": normalize_status(fields.get("status")),
    }
