"""Unit tests for ai_judge module (no Ollama call)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import pytest
from tools.ai_judge import _build_prompt, _extract_json, _validate_scores


def test_prompt_builder_wraps_untrusted_content():
    prompt = _build_prompt("TEAM001", "README here", "source summary")
    assert "<UNTRUSTED_CONTENT>" in prompt
    assert "TEAM001" in prompt
    assert "innovation" in prompt.lower()


def test_json_extractor_clean():
    raw = '{"understanding_feasibility": 7, "ui_look": 6, "innovation": 5, "reasoning": {}}'
    result = _extract_json(raw)
    assert result["understanding_feasibility"] == 7


def test_json_extractor_markdown_fenced():
    fenced = '```json\n{"understanding_feasibility": 7, "ui_look": 6, "innovation": 5, "reasoning": {}}\n```'
    result = _extract_json(fenced)
    assert result["ui_look"] == 6


def test_score_validator_valid_input():
    scores = _validate_scores({
        "understanding_feasibility": 7,
        "ui_look": 6,
        "innovation": 5,
        "reasoning": {
            "understanding_feasibility": "good",
            "ui_look": "ok",
            "innovation": "meh",
        },
    })
    assert scores["understanding_feasibility"] == 7
    assert scores["ui_look"] == 6
    assert scores["innovation"] == 5


def test_score_validator_out_of_range_raises():
    with pytest.raises(ValueError):
        _validate_scores({"understanding_feasibility": 11, "ui_look": 5, "innovation": 5})


def test_score_validator_missing_key_raises():
    with pytest.raises(ValueError):
        _validate_scores({"understanding_feasibility": 7, "ui_look": 6})


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
