"""Speech to text for recordings (ops/recordings.py, PRODUCT-475), through any service that speaks
the OpenAI audio transcription API (POST <url> multipart: file, model, response_format
verbose_json): OpenAI's own, or one run at the venue (a whisper.cpp or faster-whisper server), so a
local deployment works without the internet.

Settings (environment): TRANSCRIBE_URL (default OpenAI's when TRANSCRIBE_KEY is set),
TRANSCRIBE_KEY, TRANSCRIBE_MODEL (default whisper-1), TRANSCRIBE_LANGUAGE (optional, e.g. "en").
Nothing set: off, and ExCon pastes or types the transcript. Tests use set_client(fake): a function
(data, filename, content_type, language) -> {"text", "segments", "language", "model"}."""

import json
import os
import uuid

DEFAULT_URL = "https://api.openai.com/v1/audio/transcriptions"
MAX_BYTES = 25 * 1024 * 1024  # what the OpenAI API takes in one file
TIMEOUT = 600

_client = None


class TranscribeError(Exception):
    pass


class TooLarge(TranscribeError):
    """The file is over what the service takes: trying again won't help."""


def set_client(fn):
    global _client
    _client = fn


def _conf():
    key = os.environ.get("TRANSCRIBE_KEY", "").strip()
    url = os.environ.get("TRANSCRIBE_URL", "").strip() or (DEFAULT_URL if key else "")
    return url, key, os.environ.get("TRANSCRIBE_MODEL", "").strip() or "whisper-1", \
        os.environ.get("TRANSCRIBE_LANGUAGE", "").strip()


def available():
    return _client is not None or bool(_conf()[0])


def service():
    """Where recordings go to be transcribed, as ExCon sees it ("" when off)."""
    if _client is not None:
        return "test"
    url = _conf()[0]
    return url.split("://", 1)[-1].split("/")[0] if url else ""


def too_large(size):
    """Whether the service refuses a file of size bytes (a test client takes any)."""
    return _client is None and size > MAX_BYTES


def transcribe(data, filename, content_type, language=""):
    """{"text", "segments": [{"start", "end", "text"}], "language", "model"}; raises TranscribeError."""
    if _client is not None:
        return _client(data, filename, content_type, language)
    url, key, model, lang = _conf()
    if not url:
        raise TranscribeError("No transcription service is set (TRANSCRIBE_URL / TRANSCRIBE_KEY).")
    if len(data) > MAX_BYTES:
        raise TooLarge(f"The recording is {len(data) // (1024 * 1024)} MB; the transcription service takes up to "
                       f"{MAX_BYTES // (1024 * 1024)} MB. Type or paste the transcript instead.")
    import httpx
    fields = {"model": model, "response_format": "verbose_json"}
    if language or lang:
        fields["language"] = language or lang
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        r = httpx.post(url, data=fields, files={"file": (filename or f"{uuid.uuid4().hex}.webm", data,
                                                         content_type or "application/octet-stream")},
                       headers=headers, timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise TranscribeError(f"Could not reach the transcription service: {e}"[:500]) from e
    if r.status_code >= 400:
        raise TranscribeError(f"The transcription service said {r.status_code}: {r.text[:300]}")
    try:
        out = r.json()
    except (ValueError, json.JSONDecodeError) as e:
        raise TranscribeError("The transcription service's answer was not JSON.") from e
    segs = [{"start": round(float(s.get("start", 0)), 1), "end": round(float(s.get("end", 0)), 1),
             "text": str(s.get("text", "")).strip()} for s in out.get("segments") or [] if isinstance(s, dict)]
    return {"text": str(out.get("text", "")).strip(), "segments": segs, "language": str(out.get("language", ""))[:20],
            "model": model}
