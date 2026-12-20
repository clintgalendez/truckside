# 9. Office sign-in and session

- Status: Accepted
- Date: 2026-12-21

## Context

The review screens show customer details, voice notes and photos, and approving a closeout
writes to the system of record. The office is a handful of people at one company (ADR 2).
A full identity system (user table, password resets, roles, SSO) would be most of a project by
itself and is not what this sample is about.

## Decision

- **One shared account** from `OFFICE_USERNAME` and `OFFICE_PASSWORD` (at least 12 characters).
  Both are compared in constant time over SHA-256 digests, and both are always checked, so a
  wrong username and a wrong password take the same time and give the same message.
- **Session**: Starlette's signed cookie session (`SESSION_SECRET`), `HttpOnly`,
  `SameSite=Lax`, eight-hour lifetime, `Secure` when `SECURE_COOKIES=true`. It stores only the
  user name, which is recorded as `approved_by` on each approval.
- **Every office page and media file** requires the session; anything else redirects to sign-in
  and back. The return path must be a path on this site, so the redirect cannot send people
  elsewhere.
- **Cross-site requests**: on top of `SameSite=Lax`, state-changing posts are refused when the
  `Origin` header names another site (or is `null`).
- **Referrer policy** is `same-origin`, amending ADR 5's `no-referrer`. Under `no-referrer`,
  Chromium sends `Origin: null` on same-site form posts, which made the origin check refuse
  legitimate sign-ins (found by running the flow in a real browser). `same-origin` still never
  sends a capture link's token to another site.
- **Concurrent edits**: approval is a single `UPDATE … WHERE status = 'needs_review'`, so if two
  people approve at once the second gets "no longer waiting for review" and nothing changes.
  The AI draft is kept next to the approved version for auditing.

## Consequences

- No per-person accounts: `approved_by` records the shared name, not the person. Replacing the
  shared account with real users (or an identity provider) touches only `auth.py`.
- No sign-in rate limiting in 1.0; a reverse proxy or a small attempt counter should add it
  before the service is exposed to the internet.
- Cookie sessions cannot be revoked server-side before they expire, except by rotating
  `SESSION_SECRET`, which signs everyone out.
