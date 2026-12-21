"""Speech-to-text and photo recognition behind one small interface.

``OpenAIProvider`` calls the OpenAI API. ``DemoProvider`` (in ``demo.py``) returns scripted
results so the whole system runs without an API key.
"""

import base64
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, Protocol

import openai
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from truckside.config import Settings


class TransientAIError(Exception):
    """Worth retrying later: timeouts, rate limits, server errors."""


class PermanentAIError(Exception):
    """Retrying will not help: bad input, authentication, refusals, unparseable output."""


class JobContext(BaseModel):
    """What the models are told about the job, to help with vocabulary and expectations."""

    work_order: str
    trade: str
    summary: str


class PhotoFinding(BaseModel):
    """What a vision model saw in one photo. Also the Structured Outputs schema."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["nameplate", "fault", "completed_work", "other"] = Field(
        description="nameplate: an equipment data plate or label; fault: damage or a failed "
        "part; completed_work: the repair or installation after the work; other: anything else."
    )
    description: str = Field(
        description="One or two sentences on what is visible that matters for the job."
    )
    make: str | None = Field(description="Manufacturer exactly as printed, or null.")
    model_number: str | None = Field(description="Model number exactly as printed, or null.")
    serial_number: str | None = Field(description="Serial number exactly as printed, or null.")
    legible: bool = Field(
        description="False if any printed make, model or serial is partly unreadable."
    )


class Part(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="The part as the technician described it, with its rating.")
    quantity: int = Field(description="How many were installed.")


class Equipment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    make: str | None
    model_number: str | None
    serial_number: str | None


class FollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid")

    needed: bool = Field(description="True only if the technician recommends more work.")
    reason: str | None = Field(description="The recommended work, or null.")
    urgency: Literal["none", "routine", "soon", "urgent"]


class CloseoutDraft(BaseModel):
    """The closeout fields the field service system needs. Also the Structured Outputs schema."""

    model_config = ConfigDict(extra="forbid")

    customer_summary: str = Field(
        description="Two to four plain sentences for the customer: what was wrong, what was done "
        "and any recommendation. No jargon and no prices."
    )
    work_performed: str = Field(
        description="Concise technical notes for the job record, including measurements."
    )
    parts_used: list[Part] = Field(description="Only parts the technician says they installed.")
    equipment: Equipment
    follow_up: FollowUp
    review_notes: list[str] = Field(
        description="Anything ambiguous that the office should check. Empty if nothing."
    )


class DraftRequest(BaseModel):
    job: JobContext
    transcript: str
    photos: list[PhotoFinding]


class AIProvider(Protocol):
    def transcribe(self, audio: Path, job: JobContext) -> str: ...

    def analyse_photo(self, photo: Path, job: JobContext) -> PhotoFinding: ...

    def draft_closeout(self, request: DraftRequest) -> CloseoutDraft: ...


PROMPT_SUMMARY_CHARS = 500
TRANSCRIPTION_PROMPT = (
    "A field service technician's voice note closing out work order {work_order} "
    "({trade}): {summary} Expect equipment model and serial numbers, part names, "
    "measurements and units."
)

PHOTO_INSTRUCTIONS = """\
You look at one photo taken by a field service technician at a customer's site.
Describe only what is visible; do not infer what is outside the frame.
If an equipment nameplate or data label is visible, copy the make, model number and serial
number exactly as printed, character for character. Use null for anything you cannot read with
confidence and never guess characters. Set legible to false if any of them is partly unreadable.
"""

DRAFT_INSTRUCTIONS = """\
You write the closeout for a field service job from the technician's voice note transcript and
the findings from their photos. The input is JSON.
Use only facts stated in the transcript, the photo findings or the work order. Never invent
parts, quantities, measurements, makes, model numbers or serial numbers.
For make, model and serial numbers prefer the photo findings: speech recognition garbles them.
Copy them exactly. Use null when no evidence gives them.
List a part only if the technician says it was installed; use quantity 1 when they mention a
single part without a number.
Set follow_up.needed only when the technician recommends more work, and take the urgency from
their words: routine (whenever convenient), soon (within weeks), urgent (safety or no service).
Add a review note for anything ambiguous, contradictory or missing that the office should check.
"""


class OpenAIProvider:
    def __init__(
        self,
        client: openai.OpenAI,
        *,
        transcription_model: str,
        vision_model: str,
        draft_model: str,
    ) -> None:
        self._client = client
        self._transcription_model = transcription_model
        self._vision_model = vision_model
        self._draft_model = draft_model

    def transcribe(self, audio: Path, job: JobContext) -> str:
        with _classified("transcription"), audio.open("rb") as file:
            result = self._client.audio.transcriptions.create(
                model=self._transcription_model,
                file=file,
                languages=["en"],  # gpt-transcribe takes the list form, not `language`
                prompt=TRANSCRIPTION_PROMPT.format(
                    work_order=job.work_order,
                    trade=job.trade,
                    # The API rejects over-long prompts; the start of the summary is enough.
                    summary=job.summary[:PROMPT_SUMMARY_CHARS],
                ),
                response_format="json",
            )
        text = result.text.strip()
        if not text:
            raise PermanentAIError("transcription: no speech recognised")
        return text

    def analyse_photo(self, photo: Path, job: JobContext) -> PhotoFinding:
        # Photos are stored as normalised JPEGs without metadata (see uploads.py).
        image = base64.b64encode(photo.read_bytes()).decode()
        with _classified("photo analysis"):
            response = self._client.responses.parse(
                model=self._vision_model,
                instructions=PHOTO_INSTRUCTIONS,
                input=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_text",
                                "text": f"Job: {job.trade}. Reported problem: {job.summary}",
                            },
                            {
                                "type": "input_image",
                                "image_url": f"data:image/jpeg;base64,{image}",
                                "detail": "high",
                            },
                        ],
                    }
                ],
                text_format=PhotoFinding,
                store=False,
            )
        if response.output_parsed is None:
            raise PermanentAIError("photo analysis: the model returned no result or refused")
        return response.output_parsed

    def draft_closeout(self, request: DraftRequest) -> CloseoutDraft:
        with _classified("drafting"):
            response = self._client.responses.parse(
                model=self._draft_model,
                instructions=DRAFT_INSTRUCTIONS,
                input=request.model_dump_json(),
                text_format=CloseoutDraft,
                store=False,
            )
        if response.output_parsed is None:
            raise PermanentAIError("drafting: the model returned no result or refused")
        return response.output_parsed


@contextmanager
def _classified(step: str) -> Iterator[None]:
    """Translate SDK errors into transient or permanent ones, without leaking request data."""
    try:
        yield
    except (openai.APIConnectionError, openai.RateLimitError) as exc:
        raise TransientAIError(f"{step}: {type(exc).__name__}") from exc
    except openai.APIStatusError as exc:
        if exc.status_code >= 500 or exc.status_code in {408, 409}:
            raise TransientAIError(f"{step}: HTTP {exc.status_code}") from exc
        raise PermanentAIError(f"{step}: HTTP {exc.status_code}: {exc.message[:200]}") from exc
    except (openai.OpenAIError, ValidationError) as exc:
        # Output cut off by the token limit, a content filter, or output that failed validation.
        raise PermanentAIError(f"{step}: {type(exc).__name__}") from exc


def make_provider(settings: Settings) -> AIProvider:
    if settings.ai_provider == "demo":
        from truckside.demo import DemoProvider  # demo imports this module

        return DemoProvider()
    assert settings.openai_api_key is not None  # noqa: S101  # guaranteed by Settings validation
    client = openai.OpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        timeout=settings.openai_timeout_seconds,
        max_retries=2,  # quick retries for blips; the worker retries longer outages
    )
    return OpenAIProvider(
        client,
        transcription_model=settings.openai_transcription_model,
        vision_model=settings.openai_vision_model,
        draft_model=settings.openai_draft_model,
    )
