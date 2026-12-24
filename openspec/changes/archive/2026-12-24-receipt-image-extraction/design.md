## Context

El flujo actual usa OCR en la Raspberry Pi y luego un modelo de texto en una Mac de la red local. Ver `proposal.md`.

## Goals / Non-Goals

**Goals:** una sola llamada, mínimo trabajo en la Raspberry, consumo acotado y fallo rápido si la Mac no responde.

**Non-Goals:** varios workers, colas persistentes y acceso desde fuera de la red local.

## Decisions

### Decisión 1: Endpoint nuevo junto a los antiguos
Permite validar con recibos reales y volver atrás. Los antiguos se borran cuando el frontend migre. `AI_MODEL` es compartido, por lo que el endpoint de texto usará el mismo modelo durante la transición.

### Decisión 2: Verificar el ID token con `PyJWT` y las claves públicas de Google
Se validan firma RS256, `aud`, `iss`, `exp`, `iat` y `sub`. Las claves se guardan en caché según `Cache-Control`, y un `kid` desconocido provoca como mucho una descarga por minuto. Se descartó `firebase-admin` porque añade muchas dependencias y suele requerir una cuenta de servicio. Si falta `FIREBASE_PROJECT_ID`, el endpoint responde 503: nunca queda abierto.

### Decisión 3: Autenticar antes de leer el cuerpo
FastAPI lee los formularios antes de resolver las dependencias si se declaran con `File`/`Form`. Por eso el endpoint recibe `Request`, resuelve autenticación y límite de uso, y después lee el formulario contando bytes. El esquema OpenAPI se declara a mano.

### Decisión 4: Una imagen a la vez, cancelable
Un semáforo cubre decodificación e inferencia. Si no se libera en pocos segundos se responde `ai_busy`. Si el cliente se desconecta se cancela la inferencia, para que cancelar y reintentar no choque con la solicitud anterior.

### Decisión 5: Límite de uso en memoria
Ventana deslizante por `uid`. Es suficiente con un solo worker; con varios haría falta un almacén compartido.

### Decisión 6: Errores con código estable
`detail` es `{ "code", "message" }`. El detalle técnico solo va a los logs, sin contenido de los recibos.

| HTTP | code |
|---|---|
| 400 | `invalid_image`, `invalid_request` |
| 401 | `unauthenticated` |
| 413 | `image_too_large` |
| 422 | `unextractable_expense` |
| 429 | `rate_limited` |
| 503 | `ai_offline`, `ai_busy`, `ai_timeout`, `ai_error`, `auth_unavailable` |

### Decisión 7: El modelo transcribe y el código interpreta
En la primera prueba con 10 comprobantes, Qwen2.5-VL-3B leía bien el texto pero lo convertía mal: `$6.870` pasaba a `6.87`, `$792.000,00` a `7920000`, y copiaba el período sugerido. Ahora devuelve `total_text` y `date_text` literales, y `receipt_normalizer.py` los convierte. Un separador seguido de tres dígitos es de miles, y las fechas numéricas ambiguas se leen como día/mes. El contrato de la API no cambia.

### Decisión 8: Un megapíxel como máximo hacia el modelo
Con entradas de más de unos 2.300 tokens, el modelo devolvió respuestas vacías en algunas fotos y tardó unos 23 s. `AI_IMAGE_MAX_PIXELS` limita el área, no el lado mayor, para conservar detalle en tickets largos.

## Risks / Trade-offs

- **[Importe mal leído con JSON válido]** → Validación con 20-30 recibos antes de migrar y revisión del usuario antes de guardar.
- **[Mac apagada o suspendida]** → Tiempo máximo de conexión de 3 s y código `ai_offline`.
- **[Sin Internet]** → No se pueden renovar las claves de Google; se responde `auth_unavailable`.
- **[HTTP sin cifrar en la LAN]** → Riesgo aceptado temporalmente; HTTPS recomendado.
- **[Recibos muy largos pierden detalle al reducirse]** → Se mide en la validación; `AI_IMAGE_MAX_PIXELS` es configurable.
