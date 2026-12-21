import base64
import json
import re
from collections.abc import Callable
from pathlib import Path

import httpx2
import openai
import pytest
from pydantic import SecretStr

from tests.media import image, wav
from truckside.ai import (
    CloseoutDraft,
    DraftRequest,
    JobContext,
    OpenAIProvider,
    PermanentAIError,
    PhotoFinding,
    TransientAIError,
    make_provider,
)
from truckside.config import Settings
from truckside.demo import DemoProvider

JOB = JobContext(work_order="WO-20417", trade="hvac", summary="Heat pump blows warm air.")
FINDING = {
    "kind": "nameplate",
    "description": "Heat pump data plate.",
    "make": "Aldermoor Climate",
    "model_number": "AHP-4024S",
    "serial_number": "2219K0447",
    "legible": True,
}

Handler = Callable[[httpx2.Request], httpx2.Response]


def provider(handler: Handler) -> OpenAIProvider:
    client = openai.OpenAI(
        api_key="sk-test",
        max_retries=0,
        http_client=httpx2.Client(transport=httpx2.MockTransport(handler)),
    )
    return OpenAIProvider(
        client,
        transcription_model="stt-model",
        vision_model="vision-model",
        draft_model="draft-model",
    )


def response_with(content: list[dict[str, object]]) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "resp_1",
            "object": "response",
            "created_at": 1,
            "status": "completed",
            "model": "vision-model",
            "output": [
                {
                    "type": "message",
                    "id": "msg_1",
                    "status": "completed",
                    "role": "assistant",
                    "content": content,
                }
            ],
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
        },
    )


def output_text(payload: object) -> httpx2.Response:
    return response_with([{"type": "output_text", "text": json.dumps(payload), "annotations": []}])


@pytest.fixture
def photo(tmp_path: Path) -> Path:
    path = tmp_path / "photo.jpg"
    path.write_bytes(image())
    return path


@pytest.fixture
def audio(tmp_path: Path) -> Path:
    path = tmp_path / "note.wav"
    path.write_bytes(wav())
    return path


def test_transcribe_sends_the_file_model_and_job_context(audio: Path) -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json={"text": "  Replaced the capacitor.  "})

    assert provider(handler).transcribe(audio, JOB) == "Replaced the capacitor."
    [request] = seen
    assert request.url.path == "/v1/audio/transcriptions"
    body = request.read()
    assert b'name="model"\r\n\r\nstt-model' in body
    assert re.search(rb'name="languages\[\]"\r\n\r\nen\r\n', body)
    assert b'name="language"' not in body
    assert b"work order WO-20417 (hvac): Heat pump blows warm air." in body
    assert wav() in body


def test_long_job_summaries_are_cut_in_the_transcription_prompt(audio: Path) -> None:
    seen: list[bytes] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request.read())
        return httpx2.Response(200, json={"text": "ok"})

    long_job = JOB.model_copy(update={"summary": "x" * 5000})
    provider(handler).transcribe(audio, long_job)
    assert b"x" * 500 in seen[0]
    assert b"x" * 501 not in seen[0]


def test_empty_transcripts_are_permanent_errors(audio: Path) -> None:
    with pytest.raises(PermanentAIError, match="no speech"):
        provider(lambda _: httpx2.Response(200, json={"text": " "})).transcribe(audio, JOB)


def test_analyse_photo_sends_the_image_with_a_strict_schema(photo: Path) -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.read()))
        return output_text(FINDING)

    finding = provider(handler).analyse_photo(photo, JOB)

    assert finding == PhotoFinding.model_validate(FINDING)
    [body] = seen
    assert body["model"] == "vision-model"
    assert body["store"] is False
    content = body["input"][0]["content"]  # type: ignore[index]
    assert content[0] == {
        "type": "input_text",
        "text": "Job: hvac. Reported problem: Heat pump blows warm air.",
    }
    assert content[1]["type"] == "input_image"
    prefix = "data:image/jpeg;base64,"
    assert content[1]["image_url"].startswith(prefix)
    assert base64.b64decode(content[1]["image_url"].removeprefix(prefix)) == photo.read_bytes()
    text_format = body["text"]["format"]  # type: ignore[index]
    assert text_format["type"] == "json_schema"
    assert text_format["strict"] is True
    assert set(text_format["schema"]["required"]) == set(FINDING)


DRAFT = {
    "customer_summary": "We replaced a failed capacitor.",
    "work_performed": "Replaced dual run capacitor.",
    "parts_used": [{"name": "Dual run capacitor 45/5 uF", "quantity": 1}],
    "equipment": {"make": "Aldermoor Climate", "model_number": "AHP-4024S", "serial_number": None},
    "follow_up": {"needed": False, "reason": None, "urgency": "none"},
    "review_notes": [],
}


def test_draft_closeout_sends_the_evidence_as_json_with_a_strict_schema() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(json.loads(request.read()))
        return output_text(DRAFT)

    request = DraftRequest(
        job=JOB, transcript="Replaced the capacitor.", photos=[PhotoFinding.model_validate(FINDING)]
    )
    assert provider(handler).draft_closeout(request) == CloseoutDraft.model_validate(DRAFT)

    [body] = seen
    assert body["model"] == "draft-model"
    assert body["store"] is False
    assert "Never invent" in body["instructions"]  # type: ignore[operator]
    assert DraftRequest.model_validate_json(body["input"]) == request  # type: ignore[arg-type]
    schema = body["text"]["format"]["schema"]  # type: ignore[index]
    assert body["text"]["format"]["strict"] is True  # type: ignore[index]
    assert set(schema["required"]) == set(DRAFT)


def test_draft_refusals_are_permanent_errors() -> None:
    refusal = response_with([{"type": "refusal", "refusal": "No."}])
    request = DraftRequest(job=JOB, transcript="x", photos=[])
    with pytest.raises(PermanentAIError, match="drafting"):
        provider(lambda _: refusal).draft_closeout(request)


def test_refusals_are_permanent_errors(photo: Path) -> None:
    refusal = response_with([{"type": "refusal", "refusal": "I can't help with that."}])
    with pytest.raises(PermanentAIError, match="no result or refused"):
        provider(lambda _: refusal).analyse_photo(photo, JOB)


def test_output_that_breaks_the_schema_is_a_permanent_error(photo: Path) -> None:
    broken = output_text(FINDING | {"kind": "selfie"})
    with pytest.raises(PermanentAIError, match="ValidationError"):
        provider(lambda _: broken).analyse_photo(photo, JOB)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (429, TransientAIError),
        (500, TransientAIError),
        (503, TransientAIError),
        (408, TransientAIError),
        (400, PermanentAIError),
        (401, PermanentAIError),
        (404, PermanentAIError),
    ],
)
def test_http_errors_are_classified(
    photo: Path, audio: Path, status: int, error: type[Exception]
) -> None:
    failing = provider(lambda _: httpx2.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(error, match=f"HTTP {status}" if status != 429 else "RateLimitError"):
        failing.analyse_photo(photo, JOB)
    with pytest.raises(error):
        failing.transcribe(audio, JOB)


def test_network_failures_are_transient(photo: Path) -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused", request=request)

    with pytest.raises(TransientAIError, match="APIConnectionError"):
        provider(handler).analyse_photo(photo, JOB)


def test_permanent_error_messages_do_not_include_the_request(photo: Path) -> None:
    failing = provider(lambda _: httpx2.Response(400, json={"error": {"message": "x" * 1000}}))
    with pytest.raises(PermanentAIError) as error:
        failing.analyse_photo(photo, JOB)
    assert len(str(error.value)) < 300
    assert "base64" not in str(error.value)


def test_make_provider_defaults_to_demo(settings: Settings) -> None:
    assert isinstance(make_provider(settings), DemoProvider)


def test_make_provider_builds_openai_from_settings(settings: Settings) -> None:
    configured = settings.model_copy(
        update={"ai_provider": "openai", "openai_api_key": SecretStr("sk-test")}
    )
    assert isinstance(make_provider(configured), OpenAIProvider)
