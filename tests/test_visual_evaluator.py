"""
tests/test_visual_evaluator.py

Regression tests for the TEAM001 visual evaluator failure and fix:
  - Unterminated string / raw newline inside JSON reason string
  - Truncated JSON output triggers retry without inventing scores
  - Persistent invalid JSON returns status='error' with no default score
  - Temporary Ollama unavailability returns status='unavailable' and keeps
    batch/leaderboard state incomplete
  - ollama_client.ask_ollama_vision passes format='json' and num_ctx=6144
"""

import json
import logging
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import httpx
from ollama import ResponseError

import ollama_client
from tools.visual_evaluator import (
    _parse_visual_json,
    evaluate_visual_design,
)
from tools.batch_runner import _run_visual, _overall_status
from tools.leaderboard import build_rankings


def _valid_visual_payload(score: int = 8) -> dict:
    return {
        "visual_hierarchy": {"score": score, "reason": "Clear layout hierarchy."},
        "color_harmony": {"score": score, "reason": "Balanced color contrast."},
        "typography": {"score": score, "reason": "Readable font sizes."},
        "spacing_alignment": {"score": score, "reason": "Consistent padding and margins."},
        "responsive_consistency": {"score": score, "reason": "Clean mobile stacking."},
        "strengths": ["Clear navigation"],
        "improvements": ["Add subtle dividers"],
    }


def _fake_response(content: str, done_reason: str = "stop"):
    return SimpleNamespace(
        done=True,
        done_reason=done_reason,
        message=SimpleNamespace(content=content),
    )


def _silent_logger():
    lg = logging.getLogger("test_visual_evaluator")
    lg.addHandler(logging.NullHandler())
    return lg


def test_parse_recovers_unescaped_newline_in_string():
    raw = (
        '{\n'
        '  "visual_hierarchy": {"score": 8, "reason": "Line 1\nLine 2"},\n'
        '  "color_harmony": {"score": 8, "reason": "ok"},\n'
        '  "typography": {"score": 7, "reason": "ok"},\n'
        '  "spacing_alignment": {"score": 8, "reason": "ok"},\n'
        '  "responsive_consistency": {"score": 9, "reason": "Good\nmobile layout"},\n'
        '  "strengths": ["Good"],\n'
        '  "improvements": ["Minor"]\n'
        '}'
    )
    parsed = _parse_visual_json(raw)
    assert parsed["responsive_consistency"]["score"] == 9


def test_parse_extracts_fenced_and_prefixed_json():
    raw = "Here is the evaluation:\n```json\n" + json.dumps(_valid_visual_payload()) + "\n```"
    parsed = _parse_visual_json(raw)
    assert parsed["visual_hierarchy"]["score"] == 8


def test_truncated_unterminated_string_retries_and_succeeds():
    truncated = (
        '{\n'
        '  "visual_hierarchy": {"score": 8, "reason": "ok"},\n'
        '  "color_harmony": {"score": 8, "reason": "ok"},\n'
        '  "typography": {"score": 7, "reason": "ok"},\n'
        '  "spacing_alignment": {"score": 8, "reason": "ok"},\n'
        '  "responsive_consistency": {\n'
        '    "score": 10,\n'
        '    "reason": "Both screenshots are cut off here without closing quote'
    )
    valid = json.dumps(_valid_visual_payload(8))
    responses = [
        _fake_response(truncated, done_reason="stop"),
        _fake_response(valid, done_reason="stop"),
    ]
    with patch("tools.visual_evaluator.ask_ollama_vision", side_effect=responses) as mock_vis, \
         patch("tools.visual_evaluator.time.sleep"):
        result = evaluate_visual_design("desktop.png", "mobile.png")

    assert mock_vis.call_count == 2
    assert result["status"] == "success"
    assert result["total_score"] == 40


def test_length_truncation_never_invents_scores():
    valid_but_length_flagged = json.dumps(_valid_visual_payload(8))
    responses = [
        _fake_response(valid_but_length_flagged, done_reason="length"),
        _fake_response(valid_but_length_flagged, done_reason="length"),
        _fake_response(valid_but_length_flagged, done_reason="length"),
    ]
    with patch("tools.visual_evaluator.ask_ollama_vision", side_effect=responses), \
         patch("tools.visual_evaluator.time.sleep"):
        result = evaluate_visual_design("desktop.png", "mobile.png")

    assert result["status"] == "error"
    assert "total_score" not in result
    assert "truncated" in result["message"].lower()


def test_model_unavailable_returns_unavailable_and_preserves_incomplete_state():
    with patch(
        "tools.visual_evaluator.ask_ollama_vision",
        side_effect=httpx.ConnectError("Connection refused"),
    ):
        result = evaluate_visual_design("desktop.png", "mobile.png")

    assert result["status"] == "unavailable"
    assert "total_score" not in result

    with tempfile.TemporaryDirectory() as tmp:
        d_path = Path(tmp) / "desktop.png"
        m_path = Path(tmp) / "mobile.png"
        d_path.write_bytes(b"png")
        m_path.write_bytes(b"png")
        website_stage = {
            "status": "success",
            "result": {"screenshots": {"desktop": str(d_path), "mobile": str(m_path)}},
        }
        with patch(
            "tools.visual_evaluator.evaluate_visual_design",
            return_value={"status": "unavailable", "message": "Ollama down"},
        ):
            vis_stage = _run_visual(website_stage, Path(tmp), "TEAM001_lost_and_found", _silent_logger())

    assert vis_stage["status"] == "unavailable"
    assert "Ollama down" in vis_stage["reason"]

    stages = {
        "repo_analysis": {"status": "success"},
        "website": {"status": "success"},
        "ui": {"status": "success"},
        "lighthouse": {"status": "success"},
        "topic": {"status": "success"},
        "visual": vis_stage,
        "ai_judge": {"status": "success"},
        "security": {"status": "success"},
    }
    overall = _overall_status(stages)
    assert overall == "partial"

    state = {
        "eval_id": "TEAM001_lost_and_found",
        "overall_status": overall,
        "submission": {"team_id": "TEAM001", "problem_id": "lost_and_found", "level": "easy"},
        "scores": {
            "eligible_for_ranking": True,
            "final_score": {"final_score": 80.0},
            "app_score": {"total_app_score": 80.0, "breakdown": {}},
        },
    }
    rankings = build_rankings([state])
    assert rankings["ranked"] == []
    assert len(rankings["unranked"]) == 1


def test_ollama_response_error_returns_unavailable():
    with patch(
        "tools.visual_evaluator.ask_ollama_vision",
        side_effect=ResponseError("model not found", status_code=404),
    ):
        result = evaluate_visual_design("desktop.png", "mobile.png")

    assert result["status"] == "unavailable"
    assert "total_score" not in result


def test_ask_ollama_vision_passes_json_format_and_num_ctx():
    with tempfile.TemporaryDirectory() as tmp:
        d_path = Path(tmp) / "desktop.png"
        m_path = Path(tmp) / "mobile.png"
        d_path.write_bytes(b"png")
        m_path.write_bytes(b"png")

        with patch("ollama_client.chat", return_value=_fake_response("{}")) as mock_chat:
            ollama_client.ask_ollama_vision([str(d_path), str(m_path)], "test prompt")

        mock_chat.assert_called_once()
        kwargs = mock_chat.call_args.kwargs
        assert kwargs["format"] == "json"
        assert kwargs["options"]["num_ctx"] == 6144
        assert kwargs["options"]["temperature"] == 0


def test_batch_run_visual_normalizes_error_status_to_failed():
    with tempfile.TemporaryDirectory() as tmp:
        d_path = Path(tmp) / "desktop.png"
        m_path = Path(tmp) / "mobile.png"
        d_path.write_bytes(b"png")
        m_path.write_bytes(b"png")
        website_stage = {
            "status": "success",
            "result": {"screenshots": {"desktop": str(d_path), "mobile": str(m_path)}},
        }
        with patch(
            "tools.visual_evaluator.evaluate_visual_design",
            return_value={"status": "error", "message": "Invalid JSON"},
        ):
            vis_stage = _run_visual(website_stage, Path(tmp), "TEAM001_lost_and_found", _silent_logger())

    assert vis_stage["status"] == "failed"
    assert vis_stage["error"] == "Invalid JSON"
