"""
tests/test_plagiarism_evaluator.py

Regression tests for Dolos plagiarism evaluation and batch integration:
  - Excludes dependency/venv/generated/minified/template files
  - Single-file student repos are eligible for cross-team comparison
  - Threshold is configurable and never invented when unconfigured
  - Unavailable Dolos never produces flagged=False or copy penalties
  - Duplicated code repos are flagged with evidence when threshold is configured
    and innovation score is halved under the official rubric
  - Unrelated code repos below threshold receive flagged=False and full innovation
  - Unconfigured threshold reports measurements without applying penalty
"""

import csv
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from tools.batch_runner import run_batch_evaluation
from tools.plagiarism_evaluator import (
    _collect_files_for_dolos,
    resolve_threshold,
    run_plagiarism_check,
)
from tools.score_integrator import compute_scores


DUPLICATED_JS = """
export function matchLostAndFoundItems(lostItems, foundItems) {
  const matches = [];
  for (const lost of lostItems) {
    for (const found of foundItems) {
      if (lost.category === found.category && lost.title.toLowerCase() === found.title.toLowerCase()) {
        matches.push({ lostId: lost.id, foundId: found.id, score: 1.0 });
      }
    }
  }
  return matches;
}
""".strip()

UNRELATED_JS = """
export function renderPaginationBar(currentPage, totalPages) {
  const pages = [];
  for (let i = 1; i <= totalPages; i++) {
    pages.push({ page: i, active: i === currentPage });
  }
  return pages;
}
""".strip()


def _create_repo(root: Path, rel_files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in rel_files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return root


def _fake_dolos_subprocess(pairs_spec: list[tuple[str, str, float, int, int]]):
    """
    Create a fake subprocess.run side_effect that verifies Dolos CLI arguments
    (`--output-format csv`, `--output-dir`, `info.csv`) and writes realistic
    Dolos `pairs.csv` output.
    """
    def _side_effect(cmd, capture_output=True, text=True, timeout=300, cwd=None):
        assert "--output-format" in cmd
        fmt_idx = cmd.index("--output-format")
        assert cmd[fmt_idx + 1] == "csv"
        out_idx = cmd.index("--output-dir")
        output_dir = Path(cmd[out_idx + 1])
        output_dir.mkdir(parents=True, exist_ok=True)
        manifest_path = Path(cmd[-1])
        assert manifest_path.is_file()

        with open(output_dir / "pairs.csv", "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f,
                fieldnames=[
                    "id", "leftFileId", "leftFilePath", "rightFileId", "rightFilePath",
                    "similarity", "totalOverlap", "longestFragment", "leftCovered", "rightCovered",
                ],
            )
            writer.writeheader()
            for idx, (left_p, right_p, sim, overlap, frag) in enumerate(pairs_spec, start=1):
                writer.writerow({
                    "id": idx,
                    "leftFileId": idx * 2,
                    "leftFilePath": left_p,
                    "rightFileId": idx * 2 + 1,
                    "rightFilePath": right_p,
                    "similarity": sim,
                    "totalOverlap": overlap,
                    "longestFragment": frag,
                    "leftCovered": overlap,
                    "rightCovered": overlap,
                })

        return MagicMock(returncode=0, stdout="", stderr="")

    return _side_effect


def test_exclusions_filter_deps_venvs_generated_minified_and_templates():
    with tempfile.TemporaryDirectory() as tmp:
        repo = _create_repo(Path(tmp) / "repo", {
            "src/app.js": DUPLICATED_JS,
            "node_modules/pkg/index.js": "module.exports = {};",
            ".venv/lib/helper.py": "x = 1",
            "venv/site.py": "x = 2",
            "dist/app.bundle.js": "var a=1;",
            "build/out.js": "var b=2;",
            "public/vendor.min.js": "var c=3;",
            "templates/starter.js": "function starter() {}",
            "template/base.js": "function base() {}",
        })
        collected = _collect_files_for_dolos(repo, [".js"])
        rel_paths = [p.relative_to(repo).as_posix() for p in collected]
        assert rel_paths == ["src/app.js"]


def test_threshold_is_configurable_and_not_invented():
    with patch.dict("os.environ", {}, clear=True):
        assert resolve_threshold(None) is None
    with patch.dict("os.environ", {"BID2BUILD_PLAGIARISM_THRESHOLD": "0.80"}):
        assert resolve_threshold(None) == 0.80
    assert resolve_threshold(0.75) == 0.75
    with pytest.raises(ValueError):
        resolve_threshold(0.0)
    with pytest.raises(ValueError):
        resolve_threshold(1.5)
    with pytest.raises(ValueError):
        resolve_threshold(True)


def test_unavailable_dolos_never_returns_flagged_false():
    with tempfile.TemporaryDirectory() as tmp:
        r1 = _create_repo(Path(tmp) / "r1", {"app.js": DUPLICATED_JS})
        r2 = _create_repo(Path(tmp) / "r2", {"app.js": DUPLICATED_JS})
        with patch("tools.plagiarism_evaluator.shutil.which", return_value=None):
            res = run_plagiarism_check(
                [{"eval_id": "TEAM_A_p1", "source_dir": str(r1)},
                 {"eval_id": "TEAM_B_p1", "source_dir": str(r2)}],
                threshold=0.75,
            )

    assert res["status"] == "unavailable"
    assert res["flags"] == {}
    assert res["flagged_teams"] == []
    assert "Visual Studio Build Tools" in res["unavailable_reason"]


def test_duplicated_repos_flagged_with_evidence_and_penalized_when_threshold_configured():
    with tempfile.TemporaryDirectory() as tmp:
        r1 = _create_repo(Path(tmp) / "team_a", {"src/app.js": DUPLICATED_JS})
        r2 = _create_repo(Path(tmp) / "team_b", {"src/app.js": DUPLICATED_JS})

        fake_run = _fake_dolos_subprocess([
            ("TEAM_A_p1/src/app.js", "TEAM_B_p1/src/app.js", 0.96, 120, 48),
        ])
        with patch("tools.plagiarism_evaluator.shutil.which", return_value="C:\\npm\\dolos.cmd"), \
             patch("tools.plagiarism_evaluator.subprocess.run", side_effect=fake_run):
            res = run_plagiarism_check(
                [{"eval_id": "TEAM_A_p1", "source_dir": str(r1)},
                 {"eval_id": "TEAM_B_p1", "source_dir": str(r2)}],
                threshold=0.75,
            )

    assert res["status"] == "success"
    assert res["threshold_configured"] is True
    assert res["threshold"] == 0.75
    assert res["flags"] == {"TEAM_A_p1": True, "TEAM_B_p1": True}
    assert res["flagged_teams"] == ["TEAM_A_p1", "TEAM_B_p1"]
    assert len(res["flagged_pairs"]) == 1
    assert res["flagged_pairs"][0]["similarity"] == 0.96
    assert res["flagged_pairs"][0]["total_overlap"] == 120

    # Confirm official innovation formula halves the score when flagged
    state = {
        "eval_id": "TEAM_A_p1",
        "overall_status": "success",
        "submission": {"team_id": "TEAM_A", "level": "easy", "unspent_points": 0},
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
            "lighthouse": {
                "status": "success",
                "result": {
                    "desktop": {"status": "success", "scores": {"accessibility": 90, "best_practices": 90}},
                    "mobile": {"status": "success", "scores": {"accessibility": 90, "best_practices": 90}},
                },
            },
            "topic": {"status": "success", "result": {"features_found": 5}},
            "visual": {"status": "success", "result": {"total_score": 40, "maximum_score": 50}},
            "ai_judge": {"status": "success", "result": {"medians": {"understanding_feasibility": 8.0, "ui_look": 8.0, "innovation": 8.0}}},
            "security": {"status": "success", "result": {"security_score_40": 40.0}},
        },
    }
    unpenalized = compute_scores(state, dolos_flagged=False)
    penalized = compute_scores(state, dolos_flagged=True)
    assert unpenalized["app_score"]["breakdown"]["innovation"]["score"] == 8.0
    assert penalized["app_score"]["breakdown"]["innovation"]["score"] == 4.0


def test_unrelated_repos_below_threshold_not_flagged():
    with tempfile.TemporaryDirectory() as tmp:
        r1 = _create_repo(Path(tmp) / "team_a", {"src/app.js": DUPLICATED_JS})
        r2 = _create_repo(Path(tmp) / "team_b", {"src/pagination.js": UNRELATED_JS})

        fake_run = _fake_dolos_subprocess([
            ("TEAM_A_p1/src/app.js", "TEAM_B_p1/src/pagination.js", 0.08, 4, 4),
        ])
        with patch("tools.plagiarism_evaluator.shutil.which", return_value="C:\\npm\\dolos.cmd"), \
             patch("tools.plagiarism_evaluator.subprocess.run", side_effect=fake_run):
            res = run_plagiarism_check(
                [{"eval_id": "TEAM_A_p1", "source_dir": str(r1)},
                 {"eval_id": "TEAM_B_p1", "source_dir": str(r2)}],
                threshold=0.75,
            )

    assert res["status"] == "success"
    assert res["flags"] == {"TEAM_A_p1": False, "TEAM_B_p1": False}
    assert res["flagged_teams"] == []
    assert res["flagged_pairs"] == []


def test_unconfigured_threshold_never_applies_copy_penalty():
    with tempfile.TemporaryDirectory() as tmp:
        r1 = _create_repo(Path(tmp) / "team_a", {"src/app.js": DUPLICATED_JS})
        r2 = _create_repo(Path(tmp) / "team_b", {"src/app.js": DUPLICATED_JS})

        fake_run = _fake_dolos_subprocess([
            ("TEAM_A_p1/src/app.js", "TEAM_B_p1/src/app.js", 0.98, 120, 48),
        ])
        with patch.dict("os.environ", {}, clear=True), \
             patch("tools.plagiarism_evaluator.shutil.which", return_value="C:\\npm\\dolos.cmd"), \
             patch("tools.plagiarism_evaluator.subprocess.run", side_effect=fake_run):
            res = run_plagiarism_check([
                {"eval_id": "TEAM_A_p1", "source_dir": str(r1)},
                {"eval_id": "TEAM_B_p1", "source_dir": str(r2)},
            ])

    assert res["status"] == "success"
    assert res["threshold_configured"] is False
    assert res["threshold"] is None
    assert "No official event plagiarism threshold" in res["threshold_notice"]
    assert res["flags"] == {}
    assert res["flagged_teams"] == []
    assert res["flagged_pairs"] == []
    assert len(res["pairs"]) == 1
    assert res["pairs"][0]["similarity"] == 0.98


def test_batch_runner_unavailable_dolos_sets_flagged_none():
    with tempfile.TemporaryDirectory() as tmp:
        repo1 = _create_repo(Path(tmp) / "repo1", {"app.js": DUPLICATED_JS})
        repo2 = _create_repo(Path(tmp) / "repo2", {"app.js": UNRELATED_JS})
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            f"TEAM_A,easy,p1,{repo1.as_posix()},http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n"
            f"TEAM_B,easy,p1,{repo2.as_posix()},http://127.0.0.1:8000,2026-12-01T09:05:00Z,0\n",
            encoding="utf-8",
        )

        with patch("tools.batch_runner._run_repo_analysis", side_effect=[
                {"status": "success", "result": {"local_path": str(repo1)}},
                {"status": "success", "result": {"local_path": str(repo2)}},
            ]), \
             patch("tools.batch_runner._run_website", return_value={"status": "success", "result": {"tests": {"desktop_loaded": True, "mobile_loaded": True}}}), \
             patch("tools.batch_runner._run_ui", return_value={"status": "success", "result": {"dimensions_passed": 5, "total_dimensions": 5}}), \
             patch("tools.batch_runner._run_lighthouse", return_value={
                 "status": "success",
                 "result": {
                     "desktop": {"status": "success", "scores": {"accessibility": 90, "best_practices": 90}},
                     "mobile": {"status": "success", "scores": {"accessibility": 90, "best_practices": 90}},
                 },
             }), \
             patch("tools.batch_runner._run_topic", return_value={"status": "success", "result": {"features_found": 5}}), \
             patch("tools.batch_runner._run_visual", return_value={"status": "success", "result": {"total_score": 40, "maximum_score": 50}}), \
             patch("tools.batch_runner._run_ai_judge", return_value={"status": "success", "result": {"medians": {"understanding_feasibility": 8.0, "ui_look": 8.0, "innovation": 8.0}}}), \
             patch("tools.batch_runner._run_security", return_value={"status": "success", "result": {"security_score_40": 40.0}}), \
             patch("tools.plagiarism_evaluator.shutil.which", return_value=None):
            summary = run_batch_evaluation(str(csv_path), output_dir=str(Path(tmp) / "out"))

        assert summary["plagiarism"]["status"] == "unavailable"
        for team_res in summary["results"]:
            plag = team_res["stages"]["plagiarism"]
            assert plag["status"] == "unavailable"
            assert plag["flagged"] is None
            assert team_res["scores"]["inputs"]["dolos_copy_flagged"] is False


def test_batch_runner_applies_penalty_only_to_flagged_teams_and_handles_uncompared_team():
    with tempfile.TemporaryDirectory() as tmp:
        repo1 = _create_repo(Path(tmp) / "repo1", {"src/app.js": DUPLICATED_JS})
        repo2 = _create_repo(Path(tmp) / "repo2", {"src/app.js": DUPLICATED_JS})
        repo3 = _create_repo(Path(tmp) / "repo3", {"app.py": "def unique_py():\n    return 42\n"})
        csv_path = Path(tmp) / "subs.csv"
        csv_path.write_text(
            "team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points\n"
            f"TEAM_A,easy,p1,{repo1.as_posix()},http://127.0.0.1:8000,2026-12-01T09:00:00Z,0\n"
            f"TEAM_B,easy,p1,{repo2.as_posix()},http://127.0.0.1:8000,2026-12-01T09:05:00Z,0\n"
            f"TEAM_C,easy,p1,{repo3.as_posix()},http://127.0.0.1:8000,2026-12-01T09:10:00Z,0\n",
            encoding="utf-8",
        )

        fake_run = _fake_dolos_subprocess([
            ("TEAM_A_p1/src/app.js", "TEAM_B_p1/src/app.js", 0.95, 110, 44),
        ])

        with patch("tools.batch_runner._run_repo_analysis", side_effect=[
                {"status": "success", "result": {
                    "local_path": str(repo1),
                    "source_analysis": {"detected_files": ["src/app.js"], "errors": []},
                    "readme_evaluation": {"status": "error", "message": "README file not found."},
                }},
                {"status": "success", "result": {
                    "local_path": str(repo2),
                    "source_analysis": {"detected_files": ["src/app.js"], "errors": []},
                    "readme_evaluation": {"status": "error", "message": "README file not found."},
                }},
                {"status": "success", "result": {
                    "local_path": str(repo3),
                    "source_analysis": {"detected_files": ["app.py"], "errors": []},
                    "readme_evaluation": {"status": "error", "message": "README file not found."},
                }},
            ]), \
             patch("tools.batch_runner._run_website", return_value={"status": "success", "result": {"tests": {"desktop_loaded": True, "mobile_loaded": True}}}), \
             patch("tools.batch_runner._run_ui", return_value={"status": "success", "result": {"dimensions_passed": 5, "total_dimensions": 5}}), \
             patch("tools.batch_runner._run_lighthouse", return_value={
                 "status": "success",
                 "result": {
                     "desktop": {"status": "success", "scores": {"accessibility": 90, "best_practices": 90}},
                     "mobile": {"status": "success", "scores": {"accessibility": 90, "best_practices": 90}},
                 },
             }), \
             patch("tools.batch_runner._run_topic", return_value={"status": "success", "result": {"features_found": 5}}), \
             patch("tools.batch_runner._run_visual", return_value={"status": "success", "result": {"total_score": 40, "maximum_score": 50}}), \
             patch("tools.batch_runner._run_ai_judge", return_value={"status": "success", "result": {"medians": {"understanding_feasibility": 8.0, "ui_look": 8.0, "innovation": 8.0}}}), \
             patch("tools.batch_runner._run_security", return_value={"status": "success", "result": {"security_score_40": 40.0}}), \
             patch("tools.plagiarism_evaluator.shutil.which", return_value="C:\\npm\\dolos.cmd"), \
             patch("tools.plagiarism_evaluator.subprocess.run", side_effect=fake_run):
            summary = run_batch_evaluation(
                str(csv_path),
                output_dir=str(Path(tmp) / "out"),
                plagiarism_threshold=0.75,
            )

        by_id = {r["eval_id"]: r for r in summary["results"]}
        assert by_id["TEAM_A_p1"]["stages"]["plagiarism"]["flagged"] is True
        assert by_id["TEAM_A_p1"]["scores"]["app_score"]["breakdown"]["innovation"]["score"] == 4.0
        assert by_id["TEAM_B_p1"]["stages"]["plagiarism"]["flagged"] is True
        assert by_id["TEAM_B_p1"]["scores"]["app_score"]["breakdown"]["innovation"]["score"] == 4.0
        # Python-only TEAM_C had no peer Python repo to compare against -> unavailable, flagged=None, no penalty
        assert by_id["TEAM_C_p1"]["stages"]["plagiarism"]["status"] == "unavailable"
        assert by_id["TEAM_C_p1"]["stages"]["plagiarism"]["flagged"] is None
        assert by_id["TEAM_C_p1"]["scores"]["app_score"]["breakdown"]["innovation"]["score"] == 8.0
