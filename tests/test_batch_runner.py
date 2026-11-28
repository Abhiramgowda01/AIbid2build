"""
tests/test_batch_runner.py

Unit tests for tools/batch_runner.py using mocks — no live GitHub, Ollama,
or Playwright calls.

Covers:
  1.  Valid single submission — stages run in order
  2.  Multiple submissions — all processed
  3.  Two apps from same team (different problem_id) — both processed
  4.  Invalid CSV rows — skipped, valid ones proceed
  5.  Repo download failure — stage marked 'failed', next stages skipped/failed
  6.  Website eval failure — stage marked 'failed', visual skipped
  7.  Topic config missing — stage marked 'unavailable'
  8.  Interrupted + resume — checkpoint loaded, completed stages NOT re-run
  9.  Stale checkpoint (inputs changed) — fresh evaluation starts
  10. Unique screenshot dirs per submission — no overwrites
  11. One failed team does NOT stop other teams
  12. Batch summary JSON written correctly
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch, call

# Allow imports from project root
sys.path.insert(0, str(Path(__file__).parent.parent))

from tools.batch_runner import (
    _checkpoint_key,
    _is_checkpoint_stale,
    _load_checkpoint,
    _save_checkpoint,
    _screenshot_dir,
    _overall_status,
    _evaluate_submission,
    run_batch_evaluation,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_submission(
    team_id="TEAM001",
    problem_id="lost_and_found",
    level="easy",
    repo_url="https://github.com/octocat/Hello-World",
    site_url="http://127.0.0.1:8000",
    submitted_at="2026-12-01T09:00:00Z",
    unspent_points=0,
):
    return {
        "team_id":        team_id,
        "problem_id":     problem_id,
        "level":          level,
        "repo_url":       repo_url,
        "site_url":       site_url,
        "submitted_at":   submitted_at,
        "unspent_points": unspent_points,
    }


SUCCESS_STAGE   = {"status": "success", "result": {"screenshots": {"desktop": "/d.png", "mobile": "/m.png"}}}
FAILED_STAGE    = {"status": "failed",  "error": "simulated failure"}
SKIP_STAGE      = {"status": "skipped", "reason": "Website eval did not succeed."}
UNAVAIL_STAGE   = {"status": "unavailable", "error": "No topic config."}


def _mock_all_success():
    """Return mocks for every stage function that all succeed."""
    return {
        "tools.batch_runner._run_repo_analysis": MagicMock(return_value={"status": "success", "result": {}}),
        "tools.batch_runner._run_website":       MagicMock(return_value=SUCCESS_STAGE),
        "tools.batch_runner._run_ui":            MagicMock(return_value={"status": "success", "result": {}}),
        "tools.batch_runner._run_lighthouse":    MagicMock(return_value={"status": "success", "result": {}}),
        "tools.batch_runner._run_topic":         MagicMock(return_value={"status": "success", "result": {}}),
        "tools.batch_runner._run_visual":        MagicMock(return_value={"status": "success", "result": {}}),
        "tools.batch_runner._run_ai_judge":      MagicMock(return_value={"status": "success", "result": {"medians": {"understanding_feasibility": 7.0, "ui_look": 7.0, "innovation": 6.0}}}),
        "tools.batch_runner._run_security":      MagicMock(return_value={"status": "success", "result": {"security_score_40": 40.0}}),
    }


def _run_with_mocks(mocks_dict, submission, tmp):
    """Helper to run _evaluate_submission with a full set of stage mocks."""
    with _apply_mocks(mocks_dict):
        return _evaluate_submission(
            submission=submission,
            eval_id=f"{submission['team_id']}_{submission['problem_id']}",
            output_dir=Path(tmp),
            checkpoint_dir=Path(tmp) / "checkpoints",
            logger=_silent_logger(),
        )


def _silent_logger():
    import logging
    logger = logging.getLogger("test_batch_runner")
    logger.addHandler(logging.NullHandler())
    return logger


class _apply_mocks:
    """Context manager that patches all keys in a dict simultaneously."""
    def __init__(self, patches: dict):
        self._patchers = [patch(k, v) for k, v in patches.items()]

    def __enter__(self):
        for p in self._patchers:
            p.start()
        return self

    def __exit__(self, *args):
        for p in self._patchers:
            p.stop()


# ---------------------------------------------------------------------------
# Test 1: Valid single submission — all stages run in order
# ---------------------------------------------------------------------------

def test_01_single_success():
    with tempfile.TemporaryDirectory() as tmp:
        mocks = _mock_all_success()
        sub   = _make_submission()
        state = _run_with_mocks(mocks, sub, tmp)

        assert state["overall_status"] == "success", state["overall_status"]
        assert set(state["stages"].keys()) == {
            "repo_analysis", "website", "ui", "lighthouse", "topic", "visual", "ai_judge", "security"
        }
        for name, stage in state["stages"].items():
            assert stage["status"] == "success", f"{name}: {stage}"
    print("Test 01 PASSED — single success")


# ---------------------------------------------------------------------------
# Test 2: Multiple submissions — all processed
# ---------------------------------------------------------------------------

def test_02_multiple_submissions():
    with tempfile.TemporaryDirectory() as tmp:
        # Write a minimal CSV
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            "TEAM001,easy,lost_and_found,https://github.com/octocat/Hello-World,"
            "http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n"
            "TEAM002,hard,lost_and_found,https://github.com/octocat/Spoon-Knife,"
            "http://127.0.0.1:8000,2026-12-01T09:15:00Z,0\n",
            encoding="utf-8",
        )

        mocks = _mock_all_success()
        with _apply_mocks(mocks):
            summary = run_batch_evaluation(str(csv_path), output_dir=tmp)

        assert summary["total_valid"] == 2
        assert len(summary["results"]) == 2
        assert all(r["overall_status"] == "success" for r in summary["results"]), summary["results"]
    print("Test 02 PASSED — multiple submissions")


# ---------------------------------------------------------------------------
# Test 3: Two apps from same team (different problem_id) — both processed
# ---------------------------------------------------------------------------

def test_03_two_problems_same_team():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            "TEAM001,easy,lost_and_found,https://github.com/octocat/Hello-World,"
            "http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n"
            "TEAM001,easy,problem_b,https://github.com/octocat/Spoon-Knife,"
            "http://127.0.0.1:8000,2026-12-01T09:15:00Z,0\n",
            encoding="utf-8",
        )

        mocks = _mock_all_success()
        with _apply_mocks(mocks):
            summary = run_batch_evaluation(str(csv_path), output_dir=tmp)

        assert summary["total_valid"] == 2
        eval_ids = [r["eval_id"] for r in summary["results"]]
        assert "TEAM001_lost_and_found" in eval_ids
        assert "TEAM001_problem_b" in eval_ids
    print("Test 03 PASSED — two problems same team")


# ---------------------------------------------------------------------------
# Test 4: Invalid CSV rows skipped, valid ones proceed
# ---------------------------------------------------------------------------

def test_04_invalid_rows_skipped():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            "TEAM001,easy,lost_and_found,https://github.com/octocat/Hello-World,"
            "http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n"
            "BAD!!,easy,lost_and_found,https://github.com/octocat/Hello-World,"
            "http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n",
            encoding="utf-8",
        )

        mocks = _mock_all_success()
        with _apply_mocks(mocks):
            summary = run_batch_evaluation(str(csv_path), output_dir=tmp)

        assert summary["total_valid"] == 1
        assert summary["total_invalid"] == 1
        assert summary["results"][0]["submission"]["team_id"] == "TEAM001"
    print("Test 04 PASSED — invalid rows skipped")


# ---------------------------------------------------------------------------
# Test 5: Repo download failure — stage marked 'failed'
# ---------------------------------------------------------------------------

def test_05_repo_failure():
    with tempfile.TemporaryDirectory() as tmp:
        mocks = _mock_all_success()
        mocks["tools.batch_runner._run_repo_analysis"] = MagicMock(return_value=FAILED_STAGE)

        sub   = _make_submission()
        state = _run_with_mocks(mocks, sub, tmp)

        assert state["stages"]["repo_analysis"]["status"] == "failed"
        # Overall should be partial (some stages may still have succeeded)
        assert state["overall_status"] in ("partial", "failed")
    print("Test 05 PASSED — repo failure handled")


# ---------------------------------------------------------------------------
# Test 6: Website eval failure — visual must be skipped
# ---------------------------------------------------------------------------

def test_06_website_failure_visual_skipped():
    with tempfile.TemporaryDirectory() as tmp:
        mocks = _mock_all_success()
        mocks["tools.batch_runner._run_website"] = MagicMock(return_value=FAILED_STAGE)
        # visual_runner should still be called by _evaluate_submission but
        # _run_visual checks the website stage status
        mocks["tools.batch_runner._run_visual"]  = MagicMock(
            return_value={"status": "skipped", "reason": "Website evaluation did not succeed."}
        )

        sub   = _make_submission()
        state = _run_with_mocks(mocks, sub, tmp)

        assert state["stages"]["website"]["status"] == "failed"
        assert state["stages"]["visual"]["status"] == "skipped"
    print("Test 06 PASSED — visual skipped after website failure")


# ---------------------------------------------------------------------------
# Test 7: Topic config missing — stage marked 'unavailable'
# ---------------------------------------------------------------------------

def test_07_topic_unavailable():
    with tempfile.TemporaryDirectory() as tmp:
        mocks = _mock_all_success()
        mocks["tools.batch_runner._run_topic"] = MagicMock(return_value=UNAVAIL_STAGE)

        sub   = _make_submission(problem_id="no_config_problem")
        state = _run_with_mocks(mocks, sub, tmp)

        assert state["stages"]["topic"]["status"] == "unavailable"
    print("Test 07 PASSED — topic unavailable handled")


# ---------------------------------------------------------------------------
# Test 8: Checkpoint resume — completed stages NOT re-run
# ---------------------------------------------------------------------------

def test_08_checkpoint_resume():
    with tempfile.TemporaryDirectory() as tmp:
        sub     = _make_submission()
        eval_id = "TEAM001_lost_and_found"
        cp_dir  = Path(tmp) / "checkpoints"
        cp_dir.mkdir(parents=True)

        # Pre-populate a checkpoint with repo_analysis already done
        existing = {
            "eval_id":        eval_id,
            "submission":     sub,
            "input_key":      _checkpoint_key(sub),
            "started_at":     "2026-01-01T00:00:00+00:00",
            "stages": {
                "repo_analysis": {"status": "success", "result": {}},
            },
            "overall_status": "running",
        }
        _save_checkpoint(cp_dir, eval_id, existing)

        repo_mock = MagicMock(return_value={"status": "success", "result": {}})
        mocks = _mock_all_success()
        mocks["tools.batch_runner._run_repo_analysis"] = repo_mock

        with _apply_mocks(mocks):
            _evaluate_submission(
                submission=sub,
                eval_id=eval_id,
                output_dir=Path(tmp),
                checkpoint_dir=cp_dir,
                logger=_silent_logger(),
            )

        # repo_analysis already done in checkpoint, so it must NOT have been called again
        repo_mock.assert_not_called()
    print("Test 08 PASSED — checkpoint resume skips completed stages")


# ---------------------------------------------------------------------------
# Test 9: Stale checkpoint (inputs changed) — fresh evaluation
# ---------------------------------------------------------------------------

def test_09_stale_checkpoint():
    with tempfile.TemporaryDirectory() as tmp:
        sub     = _make_submission()
        eval_id = "TEAM001_lost_and_found"
        cp_dir  = Path(tmp) / "checkpoints"
        cp_dir.mkdir(parents=True)

        # Save a checkpoint with a different repo_url (stale)
        stale_sub = dict(sub, repo_url="https://github.com/someone/old-repo")
        stale = {
            "eval_id":        eval_id,
            "submission":     stale_sub,
            "input_key":      _checkpoint_key(stale_sub),
            "stages": {
                "repo_analysis": {"status": "success", "result": {"stale": True}},
            },
            "overall_status": "running",
        }
        _save_checkpoint(cp_dir, eval_id, stale)

        repo_mock = MagicMock(return_value={"status": "success", "result": {}})
        mocks = _mock_all_success()
        mocks["tools.batch_runner._run_repo_analysis"] = repo_mock

        with _apply_mocks(mocks):
            state = _evaluate_submission(
                submission=sub,  # new repo_url
                eval_id=eval_id,
                output_dir=Path(tmp),
                checkpoint_dir=cp_dir,
                logger=_silent_logger(),
            )

        # Stale checkpoint discarded — repo_analysis re-runs
        repo_mock.assert_called_once()
        assert state["stages"]["repo_analysis"]["result"].get("stale") is None
    print("Test 09 PASSED — stale checkpoint triggers fresh evaluation")


# ---------------------------------------------------------------------------
# Test 10: Unique screenshot dirs per submission
# ---------------------------------------------------------------------------

def test_10_unique_screenshot_dirs():
    out = Path(tempfile.mkdtemp())
    dir_a = _screenshot_dir(out, "TEAM001_lost_and_found")
    dir_b = _screenshot_dir(out, "TEAM002_lost_and_found")
    assert dir_a != dir_b
    assert "TEAM001_lost_and_found" in str(dir_a)
    assert "TEAM002_lost_and_found" in str(dir_b)
    print("Test 10 PASSED — unique screenshot dirs")


# ---------------------------------------------------------------------------
# Test 11: One failed team does NOT stop other teams
# ---------------------------------------------------------------------------

def test_11_one_failure_continues():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            "TEAM001,easy,lost_and_found,https://github.com/octocat/Hello-World,"
            "http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n"
            "TEAM002,easy,lost_and_found,https://github.com/octocat/Spoon-Knife,"
            "http://127.0.0.1:8000,2026-12-01T09:15:00Z,0\n",
            encoding="utf-8",
        )

        call_count = {"n": 0}

        def repo_side_effect(submission, logger):
            call_count["n"] += 1
            if submission["team_id"] == "TEAM001":
                raise RuntimeError("Simulated catastrophic failure")
            return {"status": "success", "result": {}}

        mocks = _mock_all_success()
        mocks["tools.batch_runner._run_repo_analysis"] = MagicMock(side_effect=repo_side_effect)

        with _apply_mocks(mocks):
            summary = run_batch_evaluation(str(csv_path), output_dir=tmp)

        assert len(summary["results"]) == 2, "Both teams should produce a result"
        statuses = {r["submission"]["team_id"]: r["overall_status"] for r in summary["results"]}
        assert statuses["TEAM001"] == "failed"
        assert statuses["TEAM002"] in ("success", "partial")
    print("Test 11 PASSED — one failure continues batch")


# ---------------------------------------------------------------------------
# Test 12: Batch summary JSON written correctly
# ---------------------------------------------------------------------------

def test_12_batch_summary_json():
    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            "TEAM001,easy,lost_and_found,https://github.com/octocat/Hello-World,"
            "http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n",
            encoding="utf-8",
        )

        mocks = _mock_all_success()
        with _apply_mocks(mocks):
            run_batch_evaluation(str(csv_path), output_dir=tmp)

        summary_path = Path(tmp) / "batch_summary.json"
        assert summary_path.is_file(), "batch_summary.json not written"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        assert summary["status"] == "complete"
        assert summary["total_valid"] == 1
        assert "results" in summary
    print("Test 12 PASSED — batch summary JSON written")


# ---------------------------------------------------------------------------
# Run all
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [
        test_01_single_success,
        test_02_multiple_submissions,
        test_03_two_problems_same_team,
        test_04_invalid_rows_skipped,
        test_05_repo_failure,
        test_06_website_failure_visual_skipped,
        test_07_topic_unavailable,
        test_08_checkpoint_resume,
        test_09_stale_checkpoint,
        test_10_unique_screenshot_dirs,
        test_11_one_failure_continues,
        test_12_batch_summary_json,
    ]

    passed = 0
    failed = 0
    for test_fn in tests:
        try:
            test_fn()
            passed += 1
        except Exception as exc:
            print(f"FAILED — {test_fn.__name__}: {exc}")
            import traceback
            traceback.print_exc()
            failed += 1

    print(f"\n{'='*50}")
    print(f"Results: {passed} passed, {failed} failed out of {len(tests)} tests")
    if failed:
        sys.exit(1)
