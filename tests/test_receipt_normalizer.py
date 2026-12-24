from datetime import date

import pytest

from app.services.receipt_normalizer import normalize_status, parse_amount, parse_date


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$6.870", 6870), ("$ 26,316.00 COP", 26316), ("$792.000,00", 792000),
        ("$ 6.800 COP", 6800), ("1.234.567", 1234567), ("1,234,567.89", 1234567.89),
        ("1.234.567,89", 1234567.89), ("45,50", 45.5), ("45.5", 45.5), ("145000", 145000),
        ("26 316", 26316), ("1'234'567", 1234567), (145000, 145000), ("Total: $12.500.", 12500),
    ],
)
def test_parse_amount(text, expected):
    assert parse_amount(text) == pytest.approx(expected)


@pytest.mark.parametrize("text", [None, "", "ilegible", "-$5.000", "$ -5", True])
def test_parse_amount_rejects_unreadable(text):
    with pytest.raises(ValueError):
        parse_amount(text)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2026-08-17 12:51:14.803", date(2026, 8, 17)),
        ("2026-08-17T13:19:42", date(2026, 8, 17)),
        ("09/10/2026 13:27:23", date(2026, 10, 9)),
        ("10-12-2026 10:54 AM", date(2026, 12, 10)),
        ("8/17/2026, 1:19:49 PM", date(2026, 8, 17)),
        ("15/10/26", date(2026, 10, 15)),
        ("1 de agosto de 2026 - 12:06 hrs.", date(2026, 8, 1)),
        ("10 de dic. de 2026, 10:55 a.m.", date(2026, 12, 10)),
        ("17 Sep 2026 12:51", date(2026, 9, 17)),
        ("Dec 10, 2026", date(2026, 12, 10)),
        ("31/02/2026", None), ("sin fecha", None), ("", None), (None, None), (20261210, None),
    ],
)
def test_parse_date(text, expected):
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    "value, expected",
    [
        ("paid", "paid"), ("pago", "paid"), ("Pagado", "paid"), ("APROBADA", "paid"),
        ("Éxitoso", "paid"), ("pending", "pending"), ("pendiente", "pending"),
        ("por pagar", "pending"), ("", "pending"), (None, "pending"),
    ],
)
def test_normalize_status(value, expected):
    assert normalize_status(value) == expected
