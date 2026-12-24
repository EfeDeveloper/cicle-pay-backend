## Why

El OCR consume demasiados recursos en la Raspberry Pi y obliga al frontend a hacer dos llamadas. Un modelo de visión local (Qwen2.5-VL) puede leer la imagen y devolver el gasto en un solo paso. Además, la auditoría del 2026-12-24 detectó que los endpoints actuales no exigen autenticación ni limitan el consumo; el nuevo debe hacerlo desde el principio.

## What Changes

- Nuevo `POST /api/v1/ai/extract-expense-from-image`: recibe la imagen y un `period_key` opcional, y devuelve el mismo `AiExpenseExtractResponse` actual.
- ID token de Firebase obligatorio, 5 solicitudes por minuto por usuario y una imagen a la vez.
- Imágenes PNG, JPEG o WEBP reales, con límite de bytes durante la recepción y de píxeles antes de decodificar.
- Detección rápida de servidor de IA apagado y errores genéricos con código estable.
- **BREAKING** (última fase, con el frontend ya migrado): se eliminan `/api/v1/ocr/extract-text`, `/api/v1/ai/extract-expense` y las dependencias de OCR.

## Non-goals

- No se almacenan imágenes ni gastos en el backend.
- No se admiten PDF, HEIC ni documentos multipágina.
- No se generan plantillas (`ExpenseTemplate`).
- No se incluye exposición a Internet: el servicio es de red local.

## Capabilities

### Modified Capabilities
- `expense-extraction`: extracción directa desde imagen, con autenticación y límites de uso.
- `ocr-ingestion`: se retira al finalizar la migración.

## Impact

- **Módulos**: `app/core` (config, security, rate_limit), `app/services` (ai_service, image_preprocessor), `app/schemas/ai.py`, `app/prompts`, `app/api/v1/endpoints/ai.py`.
- **Compatibilidad**: el JSON del gasto (`CreateManualExpenseInput`) no cambia. El frontend migra en su change `single-step-receipt-scan`.
- **Dependencias**: se añade `PyJWT[crypto]`. Al final se retiran `pytesseract`, `easyocr` y Tesseract.
- **Entorno**: `FIREBASE_PROJECT_ID` es obligatorio para el endpoint nuevo.
