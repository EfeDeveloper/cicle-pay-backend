import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from app.api.v1.uploads import RECEIPT_UPLOAD_OPENAPI, read_receipt_upload
from app.core.rate_limit import enforce_ai_rate_limit, single_scan_per_user
from app.schemas.ai import AiExpenseExtractResponse
from app.services.ai_service import (
    AiBusyError,
    AiConnectionError,
    AiServiceError,
    AiTimeoutError,
    AiUnprocessableExpenseError,
    ai_expense_service,
)
from app.services.image_preprocessor import ImagePreprocessingError, ImageTooLargeError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai", tags=["AI"])


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message}
    )


async def _wait_for_disconnect(request: Request) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def _extract_unless_disconnected(
    request: Request, image_bytes: bytes, period_key: Optional[str]
) -> AiExpenseExtractResponse:
    """
    Cancela la inferencia si el cliente se desconecta. Sin esto, cancelar y
    reintentar encontraría el modelo ocupado con la solicitud abandonada.
    """
    extraction = asyncio.create_task(
        ai_expense_service.extract_expense_from_image(image_bytes, period_key)
    )
    disconnection = asyncio.create_task(_wait_for_disconnect(request))
    try:
        await asyncio.wait(
            {extraction, disconnection}, return_when=asyncio.FIRST_COMPLETED
        )
        if not extraction.done():
            # Nadie recibirá esta respuesta; solo cierra la solicitud.
            raise _error(499, "client_disconnected", "Solicitud cancelada.")
        return extraction.result()
    finally:
        extraction.cancel()
        disconnection.cancel()
        await asyncio.gather(extraction, disconnection, return_exceptions=True)


@router.post(
    "/extract-expense-from-image",
    response_model=AiExpenseExtractResponse,
    summary="Extraer gasto adicional desde la imagen de un comprobante",
    description=(
        "Recibe la foto de una factura o recibo y devuelve un gasto adicional validado conforme "
        "al contrato CreateManualExpenseInput de CyclePay. Requiere el ID token de Firebase. "
        "Los errores incluyen `detail.code` y `detail.message`."
    ),
    responses={
        400: {"description": "invalid_image, invalid_request"},
        401: {"description": "unauthenticated"},
        403: {"description": "email_not_verified"},
        413: {"description": "image_too_large"},
        422: {"description": "unextractable_expense"},
        429: {"description": "rate_limited"},
        503: {
            "description": "ai_offline, ai_busy, ai_timeout, ai_error, auth_unavailable"
        },
    },
    openapi_extra=RECEIPT_UPLOAD_OPENAPI,
)
async def extract_additional_expense_from_image(
    request: Request,
    uid: str = Depends(enforce_ai_rate_limit),
) -> AiExpenseExtractResponse:
    with single_scan_per_user(uid):
        return await _extract(request)


async def _extract(request: Request) -> AiExpenseExtractResponse:
    image_bytes, period_key = await read_receipt_upload(request)

    try:
        return await _extract_unless_disconnected(request, image_bytes, period_key)
    except ImageTooLargeError as err:
        raise _error(
            413, "image_too_large", "La imagen tiene demasiada resolución."
        ) from err
    except ImagePreprocessingError as err:
        raise _error(
            400, "invalid_image", "La imagen no es válida. Usa PNG, JPG o WEBP."
        ) from err
    except AiUnprocessableExpenseError as err:
        raise _error(
            422,
            "unextractable_expense",
            "No se pudieron identificar los datos del gasto en la imagen.",
        ) from err
    except AiBusyError as err:
        raise _error(
            503, "ai_busy", "Se está procesando otro comprobante. Intenta en unos segundos."
        ) from err
    except AiConnectionError as err:
        logger.warning("Servidor de IA no disponible: %s", err)
        raise _error(
            503, "ai_offline", "El lector de recibos no está disponible."
        ) from err
    except AiTimeoutError as err:
        logger.warning("Servidor de IA sin respuesta a tiempo: %s", err)
        raise _error(
            503, "ai_timeout", "El lector de recibos tardó demasiado en responder."
        ) from err
    except AiServiceError as err:
        logger.error("Error del servidor de IA: %s", str(err)[:500])
        raise _error(
            503, "ai_error", "El lector de recibos no pudo procesar la imagen."
        ) from err
