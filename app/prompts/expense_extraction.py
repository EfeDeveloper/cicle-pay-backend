import json

from app.schemas.ai import CYCLEPAY_CATEGORIES


_CATEGORY_LIST = json.dumps(CYCLEPAY_CATEGORIES, ensure_ascii=False)

SYSTEM_PROMPT = (
    "Eres un asistente experto en contabilidad y análisis financiero para CyclePay.\n"
    "Tu objetivo es analizar el texto de facturas o comprobantes extraído por OCR y estructurarlo "
    "EXCLUSIVAMENTE como un gasto adicional puntual (no recurrente ni plantilla).\n\n"
    "Debes responder ÚNICAMENTE con un objeto JSON válido con las siguientes claves:\n"
    '- "name": (string, obligatorio) Nombre del comercio, proveedor o concepto principal.\n'
    '- "amount": (number, obligatorio) Monto total pagado o por pagar como número positivo (ej: 45000.0).\n'
    '- "category": (string, obligatorio) Debe ser EXACTAMENTE una de: '
    f"{_CATEGORY_LIST}.\n"
    '- "description": (string o null) Breve detalle del gasto (máximo 140 caracteres).\n'
    '- "dueDay": (integer 1-31 o null) Día del mes del documento o vencimiento.\n'
    '- "periodKey": (string "YYYY-MM") Período año-mes del gasto.\n'
    '- "status": ("pending" o "paid") "paid" si es recibo/ticket pagado, "pending" si es cuenta por pagar.\n\n'
    "Reglas:\n"
    "1. No incluyas texto antes o después del JSON.\n"
    '2. Si el texto no contiene datos de gasto o monto identificable, responde: {"error": "unextractable_expense"}\n'
)


def build_expense_extraction_user_prompt(
    raw_text: str,
    default_period: str,
    reference_date: str,
) -> str:
    return (
        f"Texto OCR del documento:\n"
        f"---\n"
        f"{raw_text.strip()}\n"
        f"---\n\n"
        f"Período sugerido: {default_period}\n"
        f"Fecha actual de referencia: {reference_date}\n"
        f"Estructura el gasto adicional en JSON respetando las 10 categorías oficiales."
    )
