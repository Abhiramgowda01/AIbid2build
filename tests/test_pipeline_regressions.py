"""
tests/test_pipeline_regressions.py

Regression tests for the 10 critical pipeline & scoring cases:
  1. Security path successfully passed to evaluator (via local_path)
  2. Security unavailable does not produce 40/40
  3. Missing functionality results remain incomplete
  4. Real website tests map to functionality scoring
  5. Missing AI context is handled correctly (incomplete, no zero invention)
  6. Missing README is correctly recorded (0/40 vs incomplete repo)
  7. Dolos unavailable is not treated as no plagiarism (flagged=None)
  8. Complete Lost & Found sample passes all five topic tests
  9. Complete sample submission produces a valid score
 10. Partial submission is never presented as fully evaluated on leaderboard
"""

import json
import logging
import sys
import threading
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from tools.batch_runner import _run_security
from tools.security_evaluator import evaluate_security
from tools.score_integrator import compute_scores
from tools.ai_judge import run_ai_judge
from tools.plagiarism_evaluator import run_plagiarism_check
from tools.leaderboard import build_rankings
from tools.topic_evaluator import load_topic_config, evaluate_topic_features
from playwright.sync_api import sync_playwright


def _silent_logger():
    lg = logging.getLogger("test_regressions")
    lg.addHandler(logging.NullHandler())
    return lg


def _complete_stages():
    return {
        "repo_analysis": {
            "status": "success",
            "result": {
                "local_path": "sample_repos/team001_lost_and_found",
                "source_analysis": {"detected_files": ["package.json", "README.md"], "errors": []},
                "readme_evaluation": {
                    "status": "success",
                    "problem_understanding": {"score": 8},
                    "solution_clarity": {"score": 8},
                    "feature_specificity": {"score": 8},
                    "technical_feasibility": {"score": 8},
                    "innovation": {"score": 7},
                },
            },
        },
        "website": {
            "status": "success",
            "result": {
                "tests": {
                    "desktop_loaded": True,
                    "mobile_loaded": True,
                    "mobile_horizontal_overflow": False,
                    "javascript_error_count": 0,
                }
            },
        },
        "ui": {"status": "success", "result": {"dimensions_passed": 5, "total_dimensions": 5}},
        "lighthouse": {
            "status": "success",
            "result": {
                "desktop": {"status": "success", "scores": {"performance": 100, "accessibility": 95, "best_practices": 96, "seo": 90}},
                "mobile": {"status": "success", "scores": {"performance": 94, "accessibility": 95, "best_practices": 96, "seo": 90}},
            },
        },
        "topic": {"status": "success", "result": {"features_found": 5}},
        "visual": {"status": "success", "result": {"total_score": 40, "maximum_score": 50}},
        "ai_judge": {
            "status": "success",
            "result": {
                "medians": {
                    "understanding_feasibility": 8.0,
                    "ui_look": 8.0,
                    "innovation": 7.0,
                }
            },
        },
        "security": {"status": "success", "result": {"security_score_40": 40.0}},
    }


def _complete_state(team_id="TEAM001"):
    return {
        "eval_id": f"{team_id}_lost_and_found",
        "overall_status": "success",
        "submission": {
            "team_id": team_id,
            "problem_id": "lost_and_found",
            "level": "easy",
            "repo_url": "sample_repos/team001_lost_and_found",
            "site_url": "http://127.0.0.1:8000/test_websites/lost_and_found/index.html",
            "submitted_at": "2026-12-01T09:00:00Z",
            "unspent_points": 10,
        },
        "stages": _complete_stages(),
    }


def test_01_security_path_passed():
    repo_stage = {
        "status": "success",
        "result": {"local_path": str(Path("sample_repos/team001_lost_and_found").resolve())},
    }
    res = _run_security(repo_stage, _silent_logger())
    assert res["status"] == "success", res
    assert res["result"]["security_status"] == "success"
    assert res["result"]["security_score_40"] == 40.0
    print("Test 01 PASSED — security path passed via local_path")


def test_02_security_unavailable_not_40():
    sec = evaluate_security("nonexistent_dir_xyz")
    assert sec["status"] == "unavailable"
    assert sec["security_score_40"] is None

    state = _complete_state()
    state["stages"]["security"] = {"status": "unavailable", "reason": "missing"}
    scores = compute_scores(state)
    assert scores["eligible_for_ranking"] is False
    assert "code_readme" in scores["missing_components"]
    assert scores["inputs"]["security_score"] is None
    assert scores["app_score"] is None
    print("Test 02 PASSED — unavailable security does not award 40/40")


def test_03_missing_functionality_incomplete():
    state = _complete_state()
    state["stages"]["website"] = {"status": "failed", "error": "timeout"}
    scores = compute_scores(state)
    assert scores["eligible_for_ranking"] is False
    assert "functionality" in scores["missing_components"]
    assert scores["inputs"]["tests_passed"] is None
    assert scores["inputs"]["total_tests"] is None
    assert "functionality" not in scores["partial_scores"]
    print("Test 03 PASSED — missing functionality remains incomplete")


def test_04_real_website_tests_map_to_functionality():
    state = _complete_state()
    state["stages"]["website"] = {
        "status": "success",
        "result": {
            "tests": {
                "desktop_loaded": True,
                "mobile_loaded": True,
                "mobile_horizontal_overflow": True,  # failed 1 of 4
                "javascript_error_count": 0,
            }
        },
    }
    scores = compute_scores(state)
    assert scores["eligible_for_ranking"] is True
    assert scores["inputs"]["tests_passed"] == 3
    assert scores["inputs"]["total_tests"] == 4
    # Easy functionality max_marks=40 -> 40 * 3/4 = 30.0
    assert scores["app_score"]["breakdown"]["functionality"]["score"] == 30.0
    print("Test 04 PASSED — real website tests map to functionality score")


def test_05_missing_ai_context_incomplete():
    with patch("tools.ai_judge.chat") as mock_chat:
        res = run_ai_judge(team_id="TEAM_EMPTY", readme_text="", source_summary="", source_excerpts="", website_evidence="")
        mock_chat.assert_not_called()
    assert res["status"] == "incomplete"
    assert res["medians"] is None

    state = _complete_state()
    state["stages"]["ai_judge"] = {"status": "incomplete", "result": res}
    scores = compute_scores(state)
    assert scores["eligible_for_ranking"] is False
    assert "design_approach" in scores["missing_components"]
    assert "innovation" in scores["missing_components"]
    assert scores["inputs"]["understanding_score"] is None
    assert scores["inputs"]["ai_innovation_score"] is None
    print("Test 05 PASSED — missing AI context marked incomplete without inventing 0")


def test_06_missing_readme_recorded():
    state = _complete_state("TEAM003")
    state["stages"]["repo_analysis"]["result"]["readme_evaluation"] = {
        "status": "error",
        "message": "README file not found.",
    }
    scores = compute_scores(state)
    # Missing README file in a valid repo is legitimately 0/40 for readme_sections
    assert scores["inputs"]["readme_sections_score"] == 0.0
    assert scores["eligible_for_ranking"] is True

    # Contrast with failed repo_analysis (evaluation failed, not missing README)
    state2 = _complete_state("TEAM003")
    state2["stages"]["repo_analysis"] = {"status": "failed", "error": "network"}
    scores2 = compute_scores(state2)
    assert scores2["inputs"]["readme_sections_score"] is None
    assert "code_readme" in scores2["missing_components"]
    print("Test 06 PASSED — missing README (0/40) distinct from failed repo_analysis (incomplete)")


def test_07_dolos_unavailable_not_no_plagiarism():
    with patch("tools.plagiarism_evaluator.shutil.which", return_value=None):
        res = run_plagiarism_check([
            {"eval_id": "A", "source_dir": "sample_repos/team001_lost_and_found"},
            {"eval_id": "B", "source_dir": "sample_repos/team002_lost_and_found"},
        ])
    assert res["status"] == "unavailable"
    assert res["flags"] == {}
    print("Test 07 PASSED — Dolos unavailable does not report flagged=False")


def test_08_lost_and_found_passes_all_five_topic_tests():
    repo_root = Path(__file__).parent.parent.resolve()
    handler = partial(SimpleHTTPRequestHandler, directory=str(repo_root))
    server = HTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config = load_topic_config(str(repo_root / "topic_configs" / "lost_and_found.json"))
        url = f"http://127.0.0.1:{port}/test_websites/lost_and_found/index.html"
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=15000)
                raw = evaluate_topic_features(page, config)
            finally:
                browser.close()
        data = json.loads(raw)
        assert data["status"] == "success"
        assert data["features_found"] == 5, data
        assert data["features_missing"] == 0, data
    finally:
        server.shutdown()
        server.server_close()
    print("Test 08 PASSED — Lost & Found sample website passes all 5 topic tests")


def test_09_complete_submission_valid_score():
    state = _complete_state()
    scores = compute_scores(state)
    assert scores["status"] == "complete"
    assert scores["eligible_for_ranking"] is True
    assert scores["app_score"]["total_app_score"] > 0
    assert scores["final_score"]["final_score"] == scores["app_score"]["total_app_score"] + 2
    print(f"Test 09 PASSED — complete submission score={scores['final_score']['final_score']}")


def test_10_partial_submission_never_ranked():
    complete = _complete_state("TEAM_COMPLETE")
    complete["scores"] = compute_scores(complete)

    partial_state = _complete_state("TEAM_PARTIAL")
    partial_state["overall_status"] = "partial"
    partial_state["stages"]["security"] = {"status": "unavailable"}
    partial_state["scores"] = compute_scores(partial_state)

    rankings = build_rankings([complete, partial_state])
    ranked_ids = [r["team_id"] for r in rankings["ranked"]]
    unranked_ids = [r["team_id"] for r in rankings["unranked"]]
    assert ranked_ids == ["TEAM_COMPLETE"]
    assert unranked_ids == ["TEAM_PARTIAL"]
    print("Test 10 PASSED — partial/incomplete submission excluded from rankings")


if __name__ == "__main__":
    tests = [
        test_01_security_path_passed,
        test_02_security_unavailable_not_40,
        test_03_missing_functionality_incomplete,
        test_04_real_website_tests_map_to_functionality,
        test_05_missing_ai_context_incomplete,
        test_06_missing_readme_recorded,
        test_07_dolos_unavailable_not_no_plagiarism,
        test_08_lost_and_found_passes_all_five_topic_tests,
        test_09_complete_submission_valid_score,
        test_10_partial_submission_never_ranked,
    ]
    for fn in tests:
        fn()
    print(f"\nAll {len(tests)} regression tests PASSED")
