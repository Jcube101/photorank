"""
Full shoot's Gemini timeout and request budget (core/score_vision.py,
V2-PLAN §10.1). Only the shoot API passes attempt_timeout_s; /rank and the CLI
behave exactly as before.

Measured against the real API on 2026-11-29: google-genai sends the timeout
to Google as the request's deadline, Google refuses one under 10 s (400
INVALID_ARGUMENT), and an attempt that runs past it comes back as a 504
DEADLINE_EXCEEDED ServerError.
"""

import json
import time

import httpx
import pytest
from google.genai import errors as genai_errors
from google.genai import types

from core import score_vision


def _reply(*labels):
    return json.dumps([
        {"photo_id": label, "subject_1_expression": 7, "subject_2_expression": None,
         "camera_engagement": 8, "composition": 6, "subject_focus": 7,
         "relative_rank": i + 1, "notes": "a secret note about the subject"}
        for i, label in enumerate(labels)
    ])


class _Client:
    """Each call takes the next outcome: reply text, or an exception to raise."""

    def __init__(self, *outcomes):
        self.outcomes, self.configs = list(outcomes), []
        self.models = self

    def generate_content(self, model, contents, config):
        self.configs.append(config)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return type("Response", (), {"text": outcome})()


CONFIG = types.GenerateContentConfig(system_instruction="score these")
IDS = ["photo_1", "photo_2"]


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(score_vision.time, "sleep", lambda s: None)
    image = tmp_path / "a.jpg"
    image.write_bytes(b"\xff\xd8")
    return [image, image]


def _timeouts(client):
    return [c.http_options.timeout if c.http_options else None for c in client.configs]


def test_each_attempt_gets_the_timeout_and_the_config_is_not_changed(paths):
    client = _Client(_reply(*IDS))
    score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                              attempt_timeout_s=45, deadline=time.monotonic() + 85)
    assert _timeouts(client) == [45_000]
    assert CONFIG.http_options is None
    assert client.configs[0].system_instruction == "score these"


def test_without_a_timeout_nothing_changes(paths):
    client = _Client(_reply(*IDS))
    score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True)
    assert client.configs == [CONFIG]


def test_a_retry_runs_only_if_a_full_attempt_still_fits(paths, monkeypatch):
    clock = iter([0.0, 30.0])            # first attempt at 0 s; after it, 30 s have gone
    monkeypatch.setattr(score_vision.time, "monotonic", lambda: next(clock))
    client = _Client("not json", _reply(*IDS))
    with pytest.raises(RuntimeError, match="after 1 attempts") as err:
        score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                                  attempt_timeout_s=45, deadline=70.0)
    assert not isinstance(err.value, score_vision.GeminiTimeout)   # a bad reply: 502, not 504
    assert len(client.configs) == 1


def test_a_retry_runs_when_it_fits(paths):
    client = _Client("not json", _reply(*IDS))
    rows = score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                                     attempt_timeout_s=45, deadline=time.monotonic() + 85)
    assert len(rows) == 2 and _timeouts(client) == [45_000, 45_000]


def test_the_first_attempt_may_be_shorter_but_never_under_10_s(paths, monkeypatch):
    client = _Client(_reply(*IDS))
    monkeypatch.setattr(score_vision.time, "monotonic", lambda: 0.0)
    score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                              attempt_timeout_s=45, deadline=20.0)
    assert _timeouts(client) == [20_000]

    client = _Client(_reply(*IDS))
    with pytest.raises(score_vision.GeminiTimeout, match="No time left"):
        score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                                  attempt_timeout_s=45, deadline=9.0)
    assert client.configs == []


@pytest.mark.parametrize("exc", [
    genai_errors.ServerError(504, {"error": {"code": 504, "message": "Deadline expired before "
                                             "operation could complete.", "status": "DEADLINE_EXCEEDED"}}),
    httpx.ReadTimeout("timed out"),
])
def test_a_timed_out_attempt_raises_gemini_timeout_and_is_not_retried(paths, exc):
    client = _Client(exc, _reply(*IDS))
    with pytest.raises(score_vision.GeminiTimeout, match="timed out after 45 s"):
        score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                                  attempt_timeout_s=45, deadline=time.monotonic() + 85)
    assert len(client.configs) == 1


def test_other_api_errors_pass_through(paths):
    unavailable = genai_errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
    client = _Client(unavailable)
    with pytest.raises(genai_errors.ServerError):
        score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True,
                                  attempt_timeout_s=45, deadline=time.monotonic() + 85)


def test_without_a_timeout_a_504_is_not_turned_into_gemini_timeout(paths):
    # /rank's error handling is unchanged.
    late = genai_errors.ServerError(504, {"error": {"code": 504, "status": "DEADLINE_EXCEEDED"}})
    with pytest.raises(genai_errors.ServerError):
        score_vision._score_batch(_Client(late), CONFIG, paths, IDS, strict_ids=True)


def test_score_photos_passes_the_timing_through(monkeypatch):
    seen = {}

    def fake(client, config, image_paths, photo_ids, retries=2, strict_ids=False, **timing):
        seen.update(timing)
        return json.loads(_reply(*photo_ids))

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(score_vision, "_score_batch", fake)
    monkeypatch.setattr(score_vision.genai, "Client", lambda api_key: object())
    score_vision.score_photos(["/x/1.jpg"], photo_ids=["DSC1.JPG"], batch_size=1,
                              prompt_mode="shoot", force_spread=False,
                              attempt_timeout_s=45, deadline=123.0)
    assert seen == {"attempt_timeout_s": 45, "deadline": 123.0}

    seen.clear()
    score_vision.score_photos(["/x/1.jpg"], photo_ids=["DSC1.JPG"])
    assert seen == {}


def test_a_timeout_under_gemini_s_minimum_is_refused():
    with pytest.raises(ValueError, match="at least 10"):
        score_vision.score_photos(["/x/1.jpg"], attempt_timeout_s=5)


def test_a_parse_error_is_logged_without_the_reply(paths, capsys):
    bad = _reply("photo_1", "photo_2").replace('"composition": 6', '"composition": 11', 1)
    client = _Client(bad, _reply(*IDS))
    score_vision._score_batch(client, CONFIG, paths, IDS, strict_ids=True)
    printed = capsys.readouterr().out
    assert "Score out of range for composition" in printed
    assert "secret note" not in printed
