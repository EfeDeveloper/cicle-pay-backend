## 1. Seguridad y configuración

- [x] 1.1 [dev] Añadir la configuración nueva en `app/core/config.py` y `.env.example`, y `PyJWT[crypto]` en `requirements.txt`.
- [x] 1.2 [dev] Crear `app/core/security.py` con la verificación del ID token de Firebase.
- [x] 1.3 [dev] Crear `app/core/rate_limit.py` con el límite por usuario.

## 2. Imagen y modelo

- [x] 2.1 [dev] Validar formato y píxeles antes de decodificar, y generar un JPEG reducido sin metadatos en `image_preprocessor.py`.
- [x] 2.2 [dev] Crear el prompt para imagen de recibo.
- [x] 2.3 [dev] Limitar `name`, rechazar importes no finitos y validar `period_key` en `schemas/ai.py`.
- [x] 2.4 [dev] Añadir la extracción desde imagen a `ai_service.py`, con una ejecución a la vez, tiempo de conexión corto y errores tipados.

## 3. Endpoint

- [x] 3.1 [dev] Exponer `POST /api/v1/ai/extract-expense-from-image` con límite de bytes, cancelación y errores con código.
- [x] 3.2 [test] Cubrir éxito, autenticación, imágenes inválidas, límites, IA apagada, ocupada o lenta y desconexión.
- [x] 3.3 [test] Ejecutar la suite completa sin regresiones en los endpoints antiguos.

## 4. Validación con recibos reales

- [x] 4.1 [test] Configurar `AI_MODEL` y medir importe, comercio, fecha y tiempo en 20-30 recibos. Continuar con al menos un 90 % de importes correctos. Parcial (2026-12-24): 10 capturas, importe y fecha 10/10 tanto limpias (~5 s) como degradadas para simular foto (~10 s). El usuario validó después el flujo manualmente y aprobó la retirada del OCR.

## 5. Retirada del OCR (tras migrar el frontend)

- [x] 5.1 [dev] Eliminar los endpoints antiguos, `ocr_service.py`, sus schemas, prompt y tests.
- [x] 5.2 [dev] Retirar dependencias, variables y paquetes de OCR, y actualizar `openspec/config.yaml`.
- [x] 5.3 [test] Ejecutar la suite en un entorno limpio, sin dependencias de OCR. La comparación de CPU y RAM en la Raspberry queda para después del despliegue.
