# 7. Check AI drafts against the evidence

- Status: Accepted
- Date: 2026-12-21

## Context

The draft is the step most likely to go wrong in a way nobody notices. A language model asked to
fill in "serial number" can produce a plausible value that is in neither the voice note nor the
photos, or transpose two digits while copying. Once written into the field service system, a
wrong serial number follows the equipment's warranty and service history for years. Every draft
is approved by a person (ADR 2), but reviewers skim fields that look right.

## Decision

- The drafting prompt restricts the model to facts in the transcript, the photo findings and the
  work order, prefers photo findings for identifiers, and asks for review notes on anything
  ambiguous. Structured Outputs fix the shape of the result.
- After drafting, a **deterministic check** (`drafting.check_against_evidence`) runs without any
  model:
  - every model and serial number in the draft must appear in the transcript or the photo
    findings, comparing upper-case letters and digits only, so `HX-4024` matches `hx 4024`;
  - parts with a quantity below one are flagged;
  - a nameplate photo the vision model marked as partly legible is flagged.
- The check's warnings are stored and shown **separately** from the model's own review notes, so
  the reviewer can tell a hard fact ("this serial appears nowhere in the evidence") from the
  model's opinion.
- The pipeline (`drafting.process`) has no database access: transcribe, analyse each photo,
  draft, check. Errors propagate unchanged so the worker decides whether to retry.

## Consequences

- The check cannot tell whether an identifier that *does* appear in the evidence is the right
  one (for example, if the technician reads out the wrong unit's serial). It targets the common,
  silent failure: values with no source.
- Substring matching over normalised text can accept a short identifier that happens to occur
  inside a longer one. Identifiers on nameplates are long enough for this to be rare; the
  reviewer still sees the photo next to the field.
- The demo's second sample draft deliberately transposes two serial digits, so the warning can be
  seen in the review screen without an API key.
