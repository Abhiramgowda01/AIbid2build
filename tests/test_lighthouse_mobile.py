"""
tests/test_lighthouse_mobile.py

Regression tests for dual desktop/mobile Lighthouse auditing and strict
mobile-only Design & Approach scoring:
  1. Successful desktop + mobile Lighthouse evaluation captures all 4 scores separately
  2. Mobile Lighthouse failure (timeout / runtimeError / CLI exit) -> partial, incomplete scoring
  3. Missing mobile scores (or missing mobile dict) -> incomplete evaluation
  4. Official Design & Approach uses ONLY mobile Accessibility & Best Practices
  5. No accidental fallback to desktop scores when mobile fails or is missing
  6. Explicit error handling for invalid URLs and missing CLI binary
"""

import json
import logging
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from tools.batch_runner import _run_lighthouse, _overall_status
from tools.lighthouse_evaluator import run_lighthouse
from tools.score_integrator import compute_scores
from tools.unified_evaluator import _summarise_lighthouse


def _fake_lighthouse_report(
    form_factor: str,
    perf: float | None = 0.96,
    acc: float | None = 0.90,
    bp: float | None = 0.92,
    seo: float | None = 0.90,
    runtime_error: dict | None = None,
) -> dict:
    payload = {
        "fetchTime": "2026-11-27T18:00:00.000Z",
        "lighthouseVersion": "13.6.0",
        "configSettings": {"formFactor": form_factor},
        "categories": {
            "performance": {"score": perf} if perf is not None else {},
            "accessibility": {"score": acc} if acc is not None else {},
            "best-practices": {"score": bp} if bp is not None else {},
            "seo": {"score": seo} if seo is not None else {},
        },
        "audits": {},
    }
    if runtime_error is not None:
        payload["runtimeError"] = runtime_error
    return payload


def _base_complete_state(level: str = "easy") -> dict:
    return {
        "eval_id": "TEAM_LH_lost_and_found",
        "overall_status": "success",
        "submission": {
            "team_id": "TEAM_LH",
            "problem_id": "lost_and_found",
            "level": level,
            "unspent_points": 0,
        },
        "stages": {
            "repo_analysis": {
                "status": "success",
                "result": {
                    "source_analysis": {"detected_files": ["package.json"], "errors": []},
                    "readme_evaluation": {
                        "status": "success",
                        "problem_understanding": {"score": 8},
                        "solution_clarity": {"score": 8},
                        "feature_specificity": {"score": 8},
                        "technical_feasibility": {"score": 8},
                        "innovation": {"score": 8},
                    },
                },
            },
            "website": {"status": "success", "result": {"tests": {"desktop_loaded": True, "mobile_loaded": True}}},
            "ui": {"status": "success", "result": {"dimensions_passed": 5, "total_dimensions": 5}},
            "lighthouse": {},
            "topic": {"status": "success", "result": {"features_found": 5}},
            "visual": {"status": "success", "result": {"total_score": 40, "maximum_score": 50}},  # 8/10
            "ai_judge": {
                "status": "success",
                "result": {"medians": {"understanding_feasibility": 8.0, "ui_look": 8.0, "innovation": 8.0}},
            },
            "security": {"status": "success", "result": {"security_score_40": 40.0}},
        },
    }


def _silent_logger():
    lg = logging.getLogger("test_lighthouse_mobile")
    lg.addHandler(logging.NullHandler())
    return lg


def test_successful_desktop_and_mobile_lighthouse_stores_separate_scores():
    calls = []

    def fake_run(url, output_path, extra_flags=None):
        calls.append(extra_flags)
        if extra_flags and "--form-factor=mobile" in extra_flags:
            rep = _fake_lighthouse_report("mobile", perf=0.88, acc=0.90, bp=0.96, seo=0.91)
        else:
            rep = _fake_lighthouse_report("desktop", perf=1.00, acc=1.00, bp=0.96, seo=0.92)
        Path(output_path).write_text(json.dumps(rep), encoding="utf-8")
        return 0, ""

    with patch("tools.lighthouse_evaluator._run_lighthouse", side_effect=fake_run):
        data = json.loads(run_lighthouse("http://127.0.0.1:8010/index.html"))

    assert calls == [["--preset=desktop"], ["--form-factor=mobile", "--screenEmulation.mobile"]]
    assert data["status"] == "success"
    assert data["desktop"]["status"] == "success"
    assert data["desktop"]["form_factor"] == "desktop"
    assert data["desktop"]["scores"] == {
        "performance": 100,
        "accessibility": 100,
        "best_practices": 96,
        "seo": 92,
    }
    assert data["mobile"]["status"] == "success"
    assert data["mobile"]["form_factor"] == "mobile"
    assert data["mobile"]["scores"] == {
        "performance": 88,
        "accessibility": 90,
        "best_practices": 96,
        "seo": 91,
    }

    summary = _summarise_lighthouse(data)
    assert summary["desktop"]["scores"] == data["desktop"]["scores"]
    assert summary["mobile"]["scores"] == data["mobile"]["scores"]


def test_mobile_lighthouse_failure_returns_partial_and_marks_evaluation_incomplete():
    def fake_run(url, output_path, extra_flags=None):
        if extra_flags and "--form-factor=mobile" in extra_flags:
            raise subprocess.TimeoutExpired(cmd="lighthouse", timeout=120)
        rep = _fake_lighthouse_report("desktop", perf=1.0, acc=1.0, bp=1.0, seo=1.0)
        Path(output_path).write_text(json.dumps(rep), encoding="utf-8")
        return 0, ""

    with patch("tools.lighthouse_evaluator._run_lighthouse", side_effect=fake_run):
        raw = run_lighthouse("http://127.0.0.1:8010/index.html")
        data = json.loads(raw)

    assert data["status"] == "partial"
    assert data["desktop"]["status"] == "success"
    assert data["mobile"]["status"] == "error"
    assert "timed out" in data["mobile"]["message"].lower()

    with patch("tools.batch_runner.run_lighthouse", return_value=raw):
        lh_stage = _run_lighthouse({"site_url": "http://127.0.0.1:8010/index.html"}, _silent_logger())

    assert lh_stage["status"] == "partial"

    state = _base_complete_state()
    state["stages"]["lighthouse"] = lh_stage
    state["overall_status"] = _overall_status(state["stages"])
    assert state["overall_status"] == "partial"

    scores = compute_scores(state)
    assert scores["status"] == "incomplete"
    assert scores["eligible_for_ranking"] is False
    assert "design_approach" in scores["missing_components"]
    assert scores["app_score"] is None
    assert scores["inputs"]["lighthouse_accessibility"] is None
    assert scores["inputs"]["lighthouse_best_practices"] is None


def test_browser_runtime_error_in_mobile_fails_explicitly():
    def fake_run(url, output_path, extra_flags=None):
        if extra_flags and "--form-factor=mobile" in extra_flags:
            rep = _fake_lighthouse_report(
                "mobile",
                perf=None, acc=None, bp=None, seo=None,
                runtime_error={"code": "FAILED_DOCUMENT_REQUEST", "message": "Chrome failed to load page"},
            )
        else:
            rep = _fake_lighthouse_report("desktop", perf=0.99, acc=0.95, bp=0.96, seo=0.90)
        Path(output_path).write_text(json.dumps(rep), encoding="utf-8")
        return 0, ""

    with patch("tools.lighthouse_evaluator._run_lighthouse", side_effect=fake_run):
        data = json.loads(run_lighthouse("http://127.0.0.1:8010/index.html"))

    assert data["status"] == "partial"
    assert data["mobile"]["status"] == "error"
    assert "Chrome failed to load page" in data["mobile"]["message"]


def test_missing_mobile_scores_or_legacy_desktop_only_never_falls_back():
    # Case A: mobile succeeded with missing best_practices
    state_a = _base_complete_state()
    state_a["stages"]["lighthouse"] = {
        "status": "success",
        "result": {
            "desktop": {"status": "success", "scores": {"accessibility": 100, "best_practices": 100}},
            "mobile": {"status": "success", "scores": {"accessibility": 95, "best_practices": None}},
        },
    }
    res_a = compute_scores(state_a)
    assert res_a["status"] == "incomplete"
    assert res_a["eligible_for_ranking"] is False
    assert "design_approach" in res_a["missing_components"]

    # Case B: top-level scores only, no 'mobile' object at all
    state_b = _base_complete_state()
    state_b["stages"]["lighthouse"] = {
        "status": "success",
        "result": {"scores": {"accessibility": 100, "best_practices": 100}},
    }
    res_b = compute_scores(state_b)
    assert res_b["status"] == "incomplete"
    assert res_b["eligible_for_ranking"] is False
    assert "design_approach" in res_b["missing_components"]
    assert res_b["inputs"]["lighthouse_accessibility"] is None
    assert res_b["inputs"]["lighthouse_best_practices"] is None


def test_official_design_approach_uses_mobile_accessibility_and_best_practices_only():
    for level, max_marks, expected_design in [
        ("easy", 25.0, 20.75),  # 25 * (0.4*0.8 + 0.3*0.8 + 0.3*(90+90)/200) = 25 * 0.83 = 20.75
        ("hard", 15.0, 12.45),  # 15 * 0.83 = 12.45
    ]:
        state = _base_complete_state(level=level)
        state["stages"]["lighthouse"] = {
            "status": "success",
            "result": {
                # Deliberately low desktop scores — must NOT affect Design & Approach
                "desktop": {
                    "status": "success",
                    "scores": {"performance": 100, "accessibility": 20, "best_practices": 20, "seo": 100},
                },
                # Mobile Accessibility=90, Best Practices=90 -> avg = 90.0
                # Performance=30, SEO=40 -> must NOT affect Design & Approach
                "mobile": {
                    "status": "success",
                    "scores": {"performance": 30, "accessibility": 90, "best_practices": 90, "seo": 40},
                },
            },
        }
        scores = compute_scores(state)
        assert scores["status"] == "complete"
        assert scores["eligible_for_ranking"] is True
        assert scores["inputs"]["lighthouse_accessibility"] == 90.0
        assert scores["inputs"]["lighthouse_best_practices"] == 90.0
        design = scores["app_score"]["breakdown"]["design_approach"]
        assert design["max_marks"] == max_marks
        assert design["components"]["lighthouse_avg_0_100"] == 90.0
        assert design["score"] == expected_design


def test_invalid_urls_and_missing_cli_handled_explicitly():
    for bad_url in ("https://example.com", "ftp://localhost", "http://user:pass@localhost:8000", "not a url"):
        data = json.loads(run_lighthouse(bad_url))
        assert data["status"] == "error"
        assert data["desktop"]["status"] == "error"
        assert data["mobile"]["status"] == "error"

    with patch("tools.lighthouse_evaluator.shutil.which", return_value=None):
        data = json.loads(run_lighthouse("http://127.0.0.1:8010/index.html"))
    assert data["status"] == "error"
    assert "not found in PATH" in data["desktop"]["message"]
    assert "not found in PATH" in data["mobile"]["message"]
