import re
from typing import Optional, Tuple

from fastapi import HTTPException, Request, status
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import Message

from app.core.config import settings
from app.schemas.ai import PERIOD_KEY_PATTERN

# Margen para los separadores multipart y el campo period_key.
MULTIPART_OVERHEAD_BYTES = 16 * 1024

RECEIPT_UPLOAD_OPENAPI = {
    "requestBody": {
        "required": True,
        "content": {
            "multipart/form-data": {
                "schema": {
                    "type": "object",
                    "required": ["file"],
                    "properties": {
                        "file": {
                            "type": "string",
                            "format": "binary",
                            "description": "Imagen PNG, JPEG o WEBP",
                        },
                        "period_key": {
                            "type": "string",
                            "pattern": PERIOD_KEY_PATTERN,
                            "description": "Período sugerido (YYYY-MM)",
                        },
                    },
                }
            }
        },
    }
}


def _too_large() -> HTTPException:
    return HTTPException(
        status_code=413,
        detail={
            "code": "image_too_large",
            "message": f"La imagen supera el máximo de {settings.MAX_IMAGE_SIZE_MB} MB.",
        },
    )


def _invalid_request(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"code": "invalid_request", "message": message},
    )


async def read_receipt_upload(request: Request) -> Tuple[bytes, Optional[str]]:
    """
    Lee `file` y `period_key` del formulario contando los bytes recibidos.

    Se lee aquí, y no con File()/Form(), porque FastAPI consume el cuerpo antes de
    resolver las dependencias: un cliente sin sesión podría subir archivos enormes.
    """
    max_image_bytes = settings.MAX_IMAGE_SIZE_MB * 1024 * 1024
    max_body_bytes = max_image_bytes + MULTIPART_OVERHEAD_BYTES

    content_length = request.headers.get("content-length", "")
    if content_length.isdecimal() and int(content_length) > max_body_bytes:
        raise _too_large()

    received = 0

    async def limited_receive() -> Message:
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > max_body_bytes:
            raise _too_large()
        return message

    limited_request = Request(request.scope, limited_receive)
    try:
        async with limited_request.form(max_files=1, max_fields=1) as form:
            file = form.get("file")
            period_key = form.get("period_key") or None
            if not isinstance(file, UploadFile):
                raise _invalid_request("Falta la imagen del comprobante.")
            if period_key is not None and (
                not isinstance(period_key, str)
                or not re.fullmatch(PERIOD_KEY_PATTERN, period_key)
            ):
                raise _invalid_request("El período debe tener formato YYYY-MM.")
            content = await file.read()
    except StarletteHTTPException as err:
        # Starlette informa de un multipart mal formado con un detalle de texto.
        if isinstance(err.detail, dict):
            raise
        raise _invalid_request("El formulario enviado no es válido.") from err

    if len(content) > max_image_bytes:
        raise _too_large()
    return content, period_key
