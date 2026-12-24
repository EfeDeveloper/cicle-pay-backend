import io
import math
from PIL import Image, ImageOps

from app.core.config import settings


class ImagePreprocessingError(Exception):
    """Excepción lanzada cuando la imagen no es válida o no puede ser procesada."""
    pass


class ImageTooLargeError(ImagePreprocessingError):
    """Excepción lanzada cuando la imagen supera el límite de píxeles."""
    pass


ALLOWED_IMAGE_FORMATS = ("PNG", "JPEG", "WEBP")
VISION_JPEG_QUALITY = 90


def open_validated_image(image_bytes: bytes) -> Image.Image:
    """
    Abre la imagen comprobando su formato real y sus dimensiones.

    No decodifica los píxeles: un archivo pequeño puede ocupar cientos de MB
    una vez descomprimido, así que el límite se aplica antes de `load()`.
    """
    if not image_bytes:
        raise ImagePreprocessingError("El archivo de imagen está vacío.")

    try:
        image = Image.open(io.BytesIO(image_bytes), formats=ALLOWED_IMAGE_FORMATS)
    except Image.DecompressionBombError as exc:
        raise ImageTooLargeError("La imagen tiene demasiados píxeles.") from exc
    except Exception as exc:
        raise ImagePreprocessingError(f"Formato de imagen inválido o corrupto: {str(exc)}") from exc

    if image.width * image.height > settings.IMAGE_MAX_PIXELS:
        raise ImageTooLargeError("La imagen tiene demasiados píxeles.")
    return image


def prepare_image_for_vision(image_bytes: bytes) -> bytes:
    """
    Devuelve un JPEG en color, orientado y reducido, listo para el modelo de visión.

    Es una operación bloqueante: debe ejecutarse fuera del event loop. El JPEG
    resultante no conserva los metadatos EXIF (por ejemplo, la ubicación GPS).
    """
    image = open_validated_image(image_bytes)
    # Se limita el área y no el lado mayor para no perder detalle en tickets largos.
    scale = min(1.0, math.sqrt(settings.AI_IMAGE_MAX_PIXELS / (image.width * image.height)))
    max_side = max(1, int(max(image.size) * scale))

    try:
        # En JPEG permite decodificar directamente a menor escala y ahorrar memoria.
        image.draft("RGB", (max_side, max_side))
        image.load()
        image = ImageOps.exif_transpose(image)
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

        if image.has_transparency_data:
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        else:
            image = image.convert("RGB")

        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=VISION_JPEG_QUALITY)
    except Exception as exc:
        raise ImagePreprocessingError("Formato de imagen inválido o corrupto.") from exc
    return buffer.getvalue()
