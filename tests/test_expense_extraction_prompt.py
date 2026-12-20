from app.prompts.expense_extraction import (
    SYSTEM_PROMPT,
    build_expense_extraction_user_prompt,
)
from app.schemas.ai import CYCLEPAY_CATEGORIES


def test_system_prompt_lists_contract_categories():
    for category in CYCLEPAY_CATEGORIES:
        assert f'"{category}"' in SYSTEM_PROMPT


def test_user_prompt_uses_trimmed_ocr_and_supplied_context():
    prompt = build_expense_extraction_user_prompt(
        raw_text="  OCR receipt text \n",
        default_period="2026-12",
        reference_date="2026-12-20",
    )

    assert "---\nOCR receipt text\n---" in prompt
    assert "Período sugerido: 2026-12" in prompt
    assert "Fecha actual de referencia: 2026-12-20" in prompt
