"""Unit tests for score_integrator partial and complete score behavior."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from tools.score_integrator import compute_scores


def test_partial_state_never_marks_complete_or_invents_40():
    state = {
        "eval_id": "TEST001_lost_and_found",
        "submission": {"team_id": "TEST001", "level": "easy", "unspent_points": 10},
        "stages": {
            "repo_analysis": {"status": "failed"},
            "website": {"status": "success", "result": {"tests": {"desktop_loaded": True, "mobile_loaded": True}}},
            "ui": {"status": "success", "result": {"dimensions_passed": 5, "total_dimensions": 5}},
            "lighthouse": {
                "status": "success",
                "result": {
                    "desktop": {"status": "success", "scores": {"accessibility": 97, "best_practices": 96}},
                    "mobile": {"status": "success", "scores": {"accessibility": 97, "best_practices": 96}},
                },
            },
            "topic": {"status": "success", "result": {"features_found": 0}},
            "visual": {"status": "success", "result": {"total_score": 41, "maximum_score": 50}},
            "ai_judge": {"status": "incomplete"},
            "security": {"status": "unavailable"},
        },
    }

    scores = compute_scores(state, dolos_flagged=False, penalty=0.0)
    assert scores["status"] == "incomplete"
    assert scores["eligible_for_ranking"] is False
    assert scores["app_score"] is None
    assert scores["final_score"] is None
    assert scores["inputs"]["security_score"] is None
    assert "code_readme" in scores["missing_components"]
    assert "design_approach" in scores["missing_components"]
    assert "innovation" in scores["missing_components"]
    assert "functionality" in scores["partial_scores"]
    assert "topic_specific" in scores["partial_scores"]
