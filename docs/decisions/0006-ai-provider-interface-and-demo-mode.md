# 6. AI provider interface and demo mode

- Status: Accepted
- Date: 2026-12-21

## Context

Truckside needs speech-to-text for voice notes and image recognition for photos (and, next,
drafting). The calls are slow, cost money, fail transiently, and need an API key that someone
cloning the repository, CI, and the end-to-end tests will not have. The rest of the system
(worker, review screens, sync) must still be runnable and testable without that key.

## Decision

- **One small interface**, `AIProvider`, with one method per capability (`transcribe`,
  `analyse_photo`, and `draft_closeout` from #7). Callers depend on the interface; the provider is
  chosen once from `AI_PROVIDER`.
- **OpenAI implementation** using the official SDK: the transcription endpoint
  (`gpt-transcribe`, English, with a prompt built from the work order to help with model numbers
  and part names) and the Responses API with image input and **Structured Outputs** for photo
  findings (`gpt-6.1-terra`, which OpenAI positions for visual reasoning). A strict JSON schema is
  generated from the Pydantic model, so the result is validated on the way in. Requests set
  `store=False`. Model names and the timeout are environment variables.
- **Error classification**: timeouts, connection errors, 408, 409, 429 and 5xx become
  `TransientAIError` (the worker retries with backoff); everything else, including refusals,
  truncated output and schema violations, becomes `PermanentAIError` (the closeout fails with a
  reason a person can read). The SDK's own two quick retries handle blips. Error messages carry
  the status and a truncated API message, never the request content.
- **Demo provider** for running without a key. It returns scripted results for the bundled,
  synthetic sample media and an explicit "[Demo mode] not analysed" placeholder for anything else,
  so it never pretends to understand an unknown file. Voice notes are matched by SHA-256. Photos
  are matched by a 256-bit average hash, because the capture page re-encodes every upload and an
  uploaded copy of a sample photo has different bytes.
- **Tests run the real SDK** against `httpx2.MockTransport` and assert the request shape (model,
  data-URL image, strict schema, `store=False`). No test calls the real API.

The OpenAI SDK now uses `httpx2`, so the HTTP client choice in ADR 3 becomes `httpx2` for the
FSM client too; one HTTP library and one mocking approach serve both.

## Consequences

- Swapping vendors, or adding a local model, means implementing three methods.
- The demo shows the workflow end to end but not model quality. The README says so, and the
  scripted transcripts and findings are written to look like plausible model output, not measured
  output.
- Average hashing could confuse two very similar pictures. It only selects scripted demo results
  for three visually distinct samples; it plays no part when a real provider is configured.
