# expense-extraction

## Purpose

Provides AI-powered extraction of structured additional expense data from receipt images, producing validated entities directly compatible with CyclePay expense contracts.

## Requirements

### Requirement: OpenAI-Compatible Local AI Integration
The system SHALL call the configured local AI server through its OpenAI-compatible chat completions API and parse the assistant message content from the response.

#### Scenario: Extraction request sent to local AI
- **WHEN** an expense extraction request is processed
- **THEN** the system sends system and user messages to `{AI_BASE_URL}/chat/completions` and reads the generated content from `choices[0].message.content`

#### Scenario: Successful extraction from complete receipt text
- **WHEN** a legible receipt image showing vendor "Supermercado Éxito", date "2026-10-15", and total amount "145000" is submitted
- **THEN** the system returns HTTP 200 with `name: "Supermercado Éxito"`, `amount: 145000.0`, `category: "Alimentación"`, `dueDay: 15`, `periodKey: "2026-10"`, `status: "paid"`, and a brief `description` <= 140 characters

#### Scenario: Extraction from bill with missing dueDay
- **WHEN** a receipt image does not show a clear due day or payment date
- **THEN** the system returns HTTP 200 with `dueDay: null`, maintaining valid values for `name`, `amount`, `category`, and `periodKey`

### Requirement: Strict CyclePay Contract Validation
The system SHALL validate all AI-extracted payloads using Pydantic v2 before returning them to the client. The output MUST conform strictly to CyclePay's additional expense contract (`CreateManualExpenseInput`). It MUST NOT output recurring template schemas.

#### Scenario: Valid categories enforced
- **WHEN** the AI model categorizes an expense
- **THEN** the `category` attribute MUST be exactly one of the 10 allowed categories: `Vivienda`, `Servicios`, `Alimentación`, `Transporte`, `Salud`, `Educación`, `Entretenimiento`, `Seguros`, `Suscripciones`, `Otros`

#### Scenario: Amount and period constraints enforced
- **WHEN** the extracted payload is validated
- **THEN** `amount` MUST be a positive number greater than 0, `dueDay` MUST be null or an integer between 1 and 31, and `periodKey` MUST strictly match the `YYYY-MM` format

### Requirement: Error Handling and Fallbacks for AI Ingestion
The system SHALL handle AI connection failures, timeouts, and unparseable model responses gracefully without crashing the backend service.

#### Scenario: AI service unavailable
- **WHEN** the local AI server is unreachable or fails to respond within the configured timeout
- **THEN** the system returns HTTP 503 Service Unavailable with a descriptive error message indicating AI service unavailability

#### Scenario: Image contains no financial data
- **WHEN** the provided image is not a receipt or lacks identifiable merchant, amount, or expense data
- **THEN** the system returns HTTP 422 Unprocessable Entity with a clear message indicating that an expense could not be reliably extracted from the image

### Requirement: Expense extraction from receipt image
The system SHALL provide `POST /api/v1/ai/extract-expense-from-image`, accepting a multipart `file` and an optional `period_key` in `YYYY-MM` format, and SHALL return the validated additional expense using the configured vision model in a single request. Images MUST NOT be persisted.

#### Scenario: Successful extraction
- **GIVEN** an authenticated user and a legible receipt image
- **WHEN** the image is submitted
- **THEN** the system returns HTTP 200 with an expense conforming to `CreateManualExpenseInput`

#### Scenario: Image without expense data
- **GIVEN** an authenticated user
- **WHEN** the model cannot identify an expense or its output violates the contract
- **THEN** the system returns HTTP 422 with code `unextractable_expense`

### Requirement: Authenticated image extraction
The system SHALL require a valid Firebase ID token for the configured project before reading the request body.

#### Scenario: Missing or invalid token
- **GIVEN** a request whose token is missing, expired, wrongly signed, or issued for another project
- **WHEN** the endpoint is called
- **THEN** the system returns HTTP 401 with code `unauthenticated`

#### Scenario: Project not configured
- **GIVEN** `FIREBASE_PROJECT_ID` is not set
- **WHEN** the endpoint is called
- **THEN** the system returns HTTP 503 with code `auth_unavailable`

### Requirement: Bounded image processing
The system SHALL accept only real PNG, JPEG, or WEBP content, SHALL enforce the byte limit while receiving the upload, and SHALL enforce the pixel limit before decoding.

#### Scenario: Disguised or corrupted file
- **GIVEN** a file whose content is not a supported image
- **WHEN** it is submitted with a `.png` name
- **THEN** the system returns HTTP 400 with code `invalid_image`

#### Scenario: Oversized image
- **GIVEN** an image above the byte or pixel limit
- **WHEN** it is submitted
- **THEN** the system returns HTTP 413 with code `image_too_large`

### Requirement: Bounded AI usage
The system SHALL allow 5 requests per minute per user by default and SHALL process one image at a time.

#### Scenario: Rate limit exceeded
- **GIVEN** a user with 5 requests in the last minute
- **WHEN** the user submits another
- **THEN** the system returns HTTP 429 with code `rate_limited` and a `Retry-After` header

#### Scenario: Model busy
- **GIVEN** an image is being processed
- **WHEN** another request waits longer than the configured queue time
- **THEN** the system returns HTTP 503 with code `ai_busy`

#### Scenario: Client disconnects
- **GIVEN** an image is being processed
- **WHEN** the client disconnects
- **THEN** the system cancels the inference and frees the slot

### Requirement: Distinguishable AI unavailability
The system SHALL limit connection time to the AI server separately from response time and SHALL NOT expose internal details in errors from the image endpoint.

#### Scenario: AI server powered off
- **GIVEN** the AI server does not accept connections
- **WHEN** an image is submitted
- **THEN** the system returns HTTP 503 with code `ai_offline` after the short connection timeout

#### Scenario: AI server too slow
- **GIVEN** the AI server accepted the connection
- **WHEN** it exceeds the response timeout
- **THEN** the system returns HTTP 503 with code `ai_timeout`
