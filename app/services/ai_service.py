import json
import re
import time
from datetime import datetime
from typing import Any, Dict, Optional
import httpx
from pydantic import ValidationError

from app.core.config import settings
from app.prompts.expense_extraction import (
    SYSTEM_PROMPT,
    build_expense_extraction_user_prompt,
)
from app.schemas.ai import (
    AdditionalExpensePayload,
    AiExpenseExtractResponse,
    OcrExpenseExtractRequest,
)


class AiServiceError(Exception):
    """Excepción base para errores del servicio de IA."""
    pass


class AiConnectionError(AiServiceError):
    """Excepción cuando no es posible conectar con la AI."""
    pass


class AiTimeoutError(AiServiceError):
    """Excepción cuando la llamada a la AI excede el tiempo límite."""
    pass


class AiUnprocessableExpenseError(AiServiceError):
    """Excepción cuando el texto OCR no contiene datos suficientes para estructurar un gasto."""
    pass


class AiExpenseService:
    """
    Servicio encargado de enviar texto OCR a la AI para extraer
    y validar un gasto adicional para CyclePay.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        api_key: Optional[str] = None,
    ):
        self.base_url = (base_url or settings.AI_BASE_URL).rstrip("/")
        self.model = model or settings.AI_MODEL
        self.timeout_seconds = timeout_seconds or settings.AI_TIMEOUT_SECONDS
        self.api_key = (api_key or settings.AI_APIKEY)

    @staticmethod
    def _sanitize_json_response(raw_text: str) -> Dict[str, Any]:
        """
        Extrae y decodifica un diccionario JSON de la respuesta de texto del modelo,
        removiendo bloques de markdown ```json ... ``` si estuvieran presentes.
        """
        text = raw_text.strip()

        # Remover bloques de código markdown
        if "```" in text:
            match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
            if match:
                text = match.group(1).strip()

        # Si aún hay texto circundante, buscar el bloque JSON exterior
        if not (text.startswith("{") and text.endswith("}")):
            match = re.search(r"\{[\s\S]*\}", text)
            if match:
                text = match.group(0).strip()

        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                return parsed
            raise ValueError("El resultado JSON no es un objeto de primer nivel.")
        except json.JSONDecodeError as err:
            raise AiUnprocessableExpenseError(
                f"La respuesta de la IA no pudo ser interpretada como JSON válido: {str(err)}"
            ) from err

    async def extract_expense_from_ocr(
        self, request: OcrExpenseExtractRequest
    ) -> AiExpenseExtractResponse:
        """
        Envía el texto OCR al modelo local de la AI y valida la salida con Pydantic.
        """
        start_time = time.perf_counter()

        # Determinar período por defecto
        now = datetime.now()
        default_period = request.period_key or f"{now.year:04d}-{now.month:02d}"
        user_prompt = build_expense_extraction_user_prompt(
            raw_text=request.raw_text,
            default_period=default_period,
            reference_date=now.strftime("%Y-%m-%d"),
        )

        ai_payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
            "stream": False,
            "temperature": 0.1,
        }

        endpoint_url = f"{self.base_url}/chat/completions"
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(
                    endpoint_url,
                    json=ai_payload,
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()
        except httpx.ConnectError as err:
            raise AiConnectionError(
                f"No se pudo conectar con el servidor de IA en {self.base_url}. "
                "Verifique que el servicio esté activo y accesible."
            ) from err
        except httpx.TimeoutException as err:
            raise AiTimeoutError(
                f"La solicitud al modelo de IA excedió el tiempo límite de {self.timeout_seconds} segundos."
            ) from err
        except httpx.HTTPStatusError as err:
            raise AiServiceError(
                f"El servidor AI respondió con error HTTP {err.response.status_code}: {err.response.text}"
            ) from err
        except Exception as err:
            raise AiServiceError(f"Error inesperado al consultar el modelo de IA: {str(err)}") from err

        if not isinstance(data, dict):
            raise AiUnprocessableExpenseError(
                "El servidor de IA retornó una respuesta con formato no válido."
            )

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            raise AiUnprocessableExpenseError(
                "El servidor de IA retornó una respuesta sin opciones de finalización."
            )

        message = choices[0].get("message")
        raw_ai_text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(raw_ai_text, str) or not raw_ai_text.strip():
            raise AiUnprocessableExpenseError("El modelo de IA retornó una respuesta vacía.")

        parsed_dict = self._sanitize_json_response(raw_ai_text)

        # Verificar si el modelo reportó explícitamente incapacidad de extraer gasto
        if parsed_dict.get("error") == "unextractable_expense":
            raise AiUnprocessableExpenseError(
                "El texto del documento no contiene información financiera suficiente para registrar un gasto adicional."
            )

        # Garantizar período si no vino en la respuesta
        if not parsed_dict.get("periodKey"):
            parsed_dict["periodKey"] = default_period

        # Validar y normalizar a través de Pydantic
        try:
            expense_payload = AdditionalExpensePayload(**parsed_dict)
        except ValidationError as err:
            raise AiUnprocessableExpenseError(
                f"Los datos extraídos no satisfacen el contrato de gasto adicional: {err.errors()}"
            ) from err

        processing_time_ms = round((time.perf_counter() - start_time) * 1000, 2)

        return AiExpenseExtractResponse(
            success=True,
            expense=expense_payload,
            processing_time_ms=processing_time_ms,
            model=self.model,
            message="Gasto adicional extraído y validado exitosamente.",
        )


ai_expense_service = AiExpenseService()
