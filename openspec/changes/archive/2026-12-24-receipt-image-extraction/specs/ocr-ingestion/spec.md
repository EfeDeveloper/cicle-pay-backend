## REMOVED Requirements

### Requirement: Image file upload validation
**Reason**: OCR is retired; image validation moves to `expense-extraction`.
**Migration**: Use `POST /api/v1/ai/extract-expense-from-image`.

### Requirement: OCR text extraction
**Reason**: The vision model reads the image directly.
**Migration**: Use `POST /api/v1/ai/extract-expense-from-image`.

### Requirement: Handling images without readable text
**Reason**: Images without expense data return `unextractable_expense`.
**Migration**: Handle HTTP 422 from the image endpoint.
