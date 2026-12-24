import asyncio
import base64
import json
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
import httpx
from pydantic import ValidationError

from app.core.config import settings
from app.prompts.receipt_image_extraction import (
    RECEIPT_IMAGE_SYSTEM_PROMPT,
    RECEIPT_IMAGE_USER_PROMPT,
)
from app.schemas.ai import (
    AdditionalExpensePayload,
    AiExpenseExtractResponse,
)
from app.services.image_preprocessor import prepare_image_for_vision
from app.services.receipt_normalizer import normalize_receipt_fields


class AiServiceError(Exception):
    """Excepción base para errores del servicio de IA."""
    pass


class AiConnectionError(AiServiceError):
    """Excepción cuando no es posible conectar con la AI."""
    pass


class AiTimeoutError(AiServiceError):
    """Excepción cuando la llamada a la AI excede el tiempo límite."""
    pass


class AiBusyError(AiServiceError):
    """Excepción cuando otra imagen ocupa el modelo y se agota la espera."""
    pass


class AiUnprocessableExpenseError(AiServiceError):
    """Excepción cuando el comprobante no contiene datos suficientes para estructurar un gasto."""
    pass


class AiExpenseService:
    """
    Servicio encargado de enviar la imagen de un comprobante a la AI para extraer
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
        # El modelo local atiende una imagen a la vez.
        self._image_slot = asyncio.Semaphore(1)

    def _release_abandoned_slot(self, decoding: "asyncio.Task[bytes]") -> None:
        """Libera el turno de una solicitud cancelada cuando termina su decodificación."""
        if not decoding.cancelled():
            decoding.exception()  # Se consulta para que asyncio no lo registre como perdido.
        self._image_slot.release()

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
            # Los decimales se conservan como texto: "6.870" perdería el cero como float.
            parsed = json.loads(text, parse_float=str)
            if isinstance(parsed, dict):
                return parsed
            raise ValueError("El resultado JSON no es un objeto de primer nivel.")
        except ValueError as err:
            raise AiUnprocessableExpenseError(
                f"La respuesta de la IA no pudo ser interpretada como JSON válido: {str(err)}"
            ) from err

    async def extract_expense_from_image(
        self, image_bytes: bytes, period_key: Optional[str] = None
    ) -> AiExpenseExtractResponse:
        """
        Envía la imagen del comprobante al modelo de visión y valida la salida.
        Procesa una imagen a la vez y lanza AiBusyError si la espera se agota.
        """
        start_time = time.perf_counter()
        try:
            async with asyncio.timeout(settings.AI_QUEUE_WAIT_SECONDS):
                await self._image_slot.acquire()
        except TimeoutError as err:
            raise AiBusyError("El modelo de IA está procesando otra imagen.") from err

        # Un hilo no se puede interrumpir: si se cancela la solicitud mientras decodifica,
        # el turno se libera cuando termina el hilo, para no acumular imágenes en memoria.
        decoding = asyncio.create_task(
            asyncio.to_thread(prepare_image_for_vision, image_bytes)
        )
        try:
            jpeg_bytes = await asyncio.shield(decoding)
        except asyncio.CancelledError:
            decoding.add_done_callback(self._release_abandoned_slot)
            raise
        except BaseException:
            self._image_slot.release()
            raise

        try:
            now = datetime.now()
            default_period = period_key or f"{now.year:04d}-{now.month:02d}"
            encoded = base64.b64encode(jpeg_bytes).decode("ascii")
            data = await self._request_completion(
                [
                    {"role": "system", "content": RECEIPT_IMAGE_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
                            },
                            {
                                "type": "text",
                                "text": RECEIPT_IMAGE_USER_PROMPT,
                            },
                        ],
                    },
                ],
            )
        finally:
            self._image_slot.release()

        return self._build_response(data, default_period, start_time)

    async def _request_completion(
        self, messages: List[Dict[str, Any]]
    ) -> Any:
        """Llama a /chat/completions y traduce los fallos a errores del servicio."""
        ai_payload = {
            "model": self.model,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "stream": False,
            "temperature": 0.1,
            "max_tokens": settings.AI_MAX_TOKENS,
        }
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        # Conexión corta: si la Mac está apagada se detecta sin agotar el tiempo de respuesta.
        timeout = httpx.Timeout(
            self.timeout_seconds, connect=settings.AI_CONNECT_TIMEOUT_SECONDS
        )
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    json=ai_payload,
                    headers=headers,
                )
                response.raise_for_status()
                return response.json()
        except (httpx.ConnectError, httpx.ConnectTimeout) as err:
            raise AiConnectionError(
                f"No se pudo conectar con el servidor de IA en {self.base_url}. "
                "Verifique que el servicio esté activo y accesible."
            ) from err
        except httpx.TimeoutException as err:
            raise AiTimeoutError(
                f"La solicitud al modelo de IA excedió el tiempo límite de {self.timeout_seconds} segundos."
            ) from err
        except (httpx.NetworkError, httpx.RemoteProtocolError) as err:
            raise AiConnectionError(
                f"Se perdió la conexión con el servidor de IA en {self.base_url}."
            ) from err
        except httpx.HTTPStatusError as err:
            raise AiServiceError(
                f"El servidor AI respondió con error HTTP {err.response.status_code}: {err.response.text}"
            ) from err
        except Exception as err:
            raise AiServiceError(f"Error inesperado al consultar el modelo de IA: {str(err)}") from err

    def _build_response(
        self, data: Any, default_period: str, start_time: float
    ) -> AiExpenseExtractResponse:
        """Interpreta la respuesta del modelo y la valida contra el contrato."""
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

        try:
            fields = normalize_receipt_fields(parsed_dict, default_period)
        except ValueError as err:
            raise AiUnprocessableExpenseError(str(err)) from err

        # Validar y normalizar a través de Pydantic
        try:
            expense_payload = AdditionalExpensePayload(**fields)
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
