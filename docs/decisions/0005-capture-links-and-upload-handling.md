# 5. Capture links and upload handling

- Status: Accepted
- Date: 2026-12-21

## Context

Technicians submit closeouts from their phones on job sites. They do not have Truckside accounts
(ADR 2), connections are poor, and the upload is the first place untrusted files enter the
system. The voice note goes to a transcription API with a 25 MB limit; photos go to a vision
model and are shown to the office.

## Decision

**The link is the credential.** Each work order's capture link is
`/capture/<id>/<token>` where the token is `base64url(HMAC-SHA256(CAPTURE_LINK_SECRET,
"capture:<id>"))`. It needs no storage, can be shown again at any time, and cannot be derived for
another work order. A wrong token and a missing work order return the same 404 page, so ids
cannot be probed. Responses send `Referrer-Policy: no-referrer` (amended to `same-origin` by
ADR 9) and `Cache-Control: no-store`,
and the request log records the route template, so the token does not leak through referrers,
caches or logs. The link only allows one submission per work order and then shows its status.

**Validate by content, not by name or declared type.**

- Audio is identified by magic bytes (M4A/MP4, MP3, WAV, WebM, Ogg, FLAC: the formats the
  transcription API accepts) and capped at 25 MB.
- Photos are opened with Pillow, limited to JPEG, PNG and WebP and 40 megapixels (checked from
  the header before decoding, against decompression bombs), then **re-encoded** as JPEG: rotated
  upright from the EXIF orientation flag, downscaled to 2048 px on the long edge, with all
  metadata, including GPS, dropped. Only the normalised copy is stored.
- The whole request is capped (`max_body_size`) before parsing, and the form parser's file and
  field counts are limited.
- Files are written under random names outside the static root; the database row is committed
  after the files, and the files are deleted if the commit fails.

**Progressive enhancement.** The form is a plain multipart POST that works without JavaScript.
Where `MediaRecorder` is available, a Record button captures audio in the browser and attaches it
to the same file input.

## Consequences

- A leaked link lets someone submit a closeout for that one job until the technician does.
  Every closeout is reviewed by the office before it reaches the FSM, which limits the damage.
  Links cannot be revoked individually; rotating the secret revokes all of them.
- Storing only normalised photos means the original full-resolution files are not kept. 2048 px
  is enough to read a nameplate, and it keeps storage and vision costs predictable.
- Validation errors re-render the page, and browsers do not keep chosen files, so the technician
  has to attach them again. Client-side checks could prevent most of these round trips later.
