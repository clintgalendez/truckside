"""Turn a voice note and photos into a closeout draft, then check the draft against them."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from truckside.ai import AIProvider, CloseoutDraft, DraftRequest, JobContext, PhotoFinding


@dataclass(frozen=True)
class ProcessedCloseout:
    transcript: str
    findings: list[PhotoFinding]
    draft: CloseoutDraft
    # Deterministic checks, shown to the reviewer apart from the model's own review notes.
    warnings: list[str]


def process(
    provider: AIProvider,
    job: JobContext,
    audio: Path,
    photos: list[Path],
    before_step: Callable[[], None] = lambda: None,
) -> ProcessedCloseout:
    """Transcribe, analyse each photo, draft, then check. Provider errors propagate unchanged.

    ``before_step`` runs before each AI call; the worker uses it to renew its lease.
    """
    before_step()
    transcript = provider.transcribe(audio, job)
    findings = []
    for photo in photos:
        before_step()
        findings.append(provider.analyse_photo(photo, job))
    before_step()
    draft = provider.draft_closeout(DraftRequest(job=job, transcript=transcript, photos=findings))
    return ProcessedCloseout(
        transcript, findings, draft, check_against_evidence(draft, transcript, findings)
    )


def check_against_evidence(
    draft: CloseoutDraft, transcript: str, findings: list[PhotoFinding]
) -> list[str]:
    """Flag what a reviewer must verify: identifiers with no source, odd quantities, bad photos.

    Models can produce plausible serial numbers that appear nowhere in the evidence. A model or
    serial number in the draft must appear in the transcript or the photo findings, ignoring
    case, spaces and punctuation.
    """
    evidence = _normalise(
        " ".join(
            [transcript]
            + [
                f"{f.make or ''} {f.model_number or ''} {f.serial_number or ''} {f.description}"
                for f in findings
            ]
        )
    )
    warnings = []
    for label, value in [
        ("Model number", draft.equipment.model_number),
        ("Serial number", draft.equipment.serial_number),
    ]:
        if value and (not _normalise(value) or _normalise(value) not in evidence):
            warnings.append(
                f"{label} {value} does not appear in the voice note or the photos. "
                "Check it against the nameplate."
            )
    warnings += [
        f"Part '{part.name}' has quantity {part.quantity}."
        for part in draft.parts_used
        if part.quantity < 1
    ]
    if any(f.kind == "nameplate" and not f.legible for f in findings):
        warnings.append("A nameplate photo was only partly legible. Check the equipment details.")
    return warnings


def _normalise(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())
