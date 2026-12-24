## ADDED Requirements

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

## REMOVED Requirements

### Requirement: AI Expense Extraction from OCR Text
**Reason**: Replaced by extraction directly from the receipt image.
**Migration**: Use `POST /api/v1/ai/extract-expense-from-image`.
