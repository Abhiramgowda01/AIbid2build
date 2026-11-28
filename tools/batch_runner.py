"""
tools/batch_runner.py

Processes multiple hackathon submissions sequentially.

Workflow per submission:
  1. Repository download + analysis
  2. README evaluation
  3. Source / code inspection
  4. Website evaluation (unified: Playwright + UI + Lighthouse + Visual)
  5. Topic-specific evaluation

Checkpoint files are saved after every stage so an interrupted run can
resume without repeating stages that already succeeded.
"""

import json
import logging
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from tools.submission_loader import load_submissions
from tools.submission_analyzer import analyze_github_submission
from tools.website_evaluator import evaluate_website, SCREENSHOT_DIR
from tools.ui_evaluator import evaluate_ui
from tools.lighthouse_evaluator import run_lighthouse
from tools.topic_evaluator import load_topic_config, evaluate_topic_features
from tools.unified_evaluator import run_unified_evaluation
from tools.score_integrator import compute_scores

from playwright.sync_api import sync_playwright


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STAGE_ORDER = [
    "repo_analysis",
    "website",
    "ui",
    "lighthouse",
    "topic",
    "visual",
    "ai_judge",
    "security",
]

VALID_STATUSES = {
    "pending",
    "running",
    "success",
    "partial",
    "failed",
    "unavailable",
    "skipped",
}

TOPIC_CONFIGS_DIR = Path("topic_configs")
WORKSPACE_DIR = Path("workspace") / "downloaded_submissions"


# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------

def _setup_logger(log_dir: Path, eval_id: str) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"batch.{eval_id}")
    logger.setLevel(logging.DEBUG)

    if not logger.handlers:
        fh = logging.FileHandler(log_dir / f"{eval_id}.log", encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
        ch = logging.StreamHandler()
        ch.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
        logger.addHandler(fh)
        logger.addHandler(ch)

    return logger


# ---------------------------------------------------------------------------
# Checkpoint helpers
# ---------------------------------------------------------------------------

def _checkpoint_path(checkpoint_dir: Path, eval_id: str) -> Path:
    return checkpoint_dir / f"{eval_id}.json"


def _load_checkpoint(checkpoint_dir: Path, eval_id: str) -> dict | None:
    """Return saved checkpoint dict or None if none exists."""
    path = _checkpoint_path(checkpoint_dir, eval_id)
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _save_checkpoint(checkpoint_dir: Path, eval_id: str, state: dict) -> None:
    """Atomically save checkpoint using a tmp file + rename."""
    path = _checkpoint_path(checkpoint_dir, eval_id)
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _checkpoint_key(submission: dict) -> str:
    """
    Stable key that invalidates the checkpoint if the submission inputs change.
    """
    return json.dumps({
        "repo_url":   submission["repo_url"],
        "site_url":   submission["site_url"],
        "problem_id": submission["problem_id"],
        "level":      submission["level"],
    }, sort_keys=True)


def _is_checkpoint_stale(checkpoint: dict, submission: dict) -> bool:
    """Return True if any submission input changed since the checkpoint was saved."""
    return checkpoint.get("input_key") != _checkpoint_key(submission)


# ---------------------------------------------------------------------------
# Screenshot directory helper
# ---------------------------------------------------------------------------

def _screenshot_dir(output_dir: Path, eval_id: str) -> Path:
    return output_dir / "screenshots" / eval_id


def _patch_screenshot_dir(eval_id: str, output_dir: Path) -> None:
    """
    Redirect website_evaluator's global SCREENSHOT_DIR for this submission
    so screenshots go to a unique folder and don't overwrite other teams.

    Note: website_evaluator imports SCREENSHOT_DIR at module level as a
    pathlib.Path. We mutate the module attribute to redirect it safely.
    """
    import tools.website_evaluator as we
    we.SCREENSHOT_DIR = _screenshot_dir(output_dir, eval_id)


# ---------------------------------------------------------------------------
# Individual stage runners
# ---------------------------------------------------------------------------

def _run_repo_analysis(submission: dict, logger: logging.Logger) -> dict:
    """Stage 1: Download and analyze the GitHub repository (or local repo dir)."""
    repo_url = submission["repo_url"]
    logger.info("Stage: repo_analysis — %s", repo_url)
    try:
        local_dir = Path(repo_url)
        if local_dir.is_dir():
            from tools.source_analyzer import analyze_source_structure
            from tools.code_inspector import inspect_source_code
            from tools.readme_evaluator import evaluate_readme

            resolved = str(local_dir.resolve())
            analysis_data = json.loads(analyze_source_structure(resolved))
            code_data = json.loads(inspect_source_code(resolved))
            try:
                readme_data = json.loads(evaluate_readme(resolved))
            except json.JSONDecodeError as exc:
                readme_data = {"status": "error", "message": str(exc)}

            result = {
                "status": "success",
                "repository_url": repo_url,
                "local_path": resolved,
                "source_analysis": analysis_data,
                "code_inspection": code_data,
                "readme_evaluation": readme_data,
            }
            return {"status": "success", "result": result}

        raw = analyze_github_submission(repo_url)
        result = json.loads(raw) if isinstance(raw, str) else raw
        status = result.get("status", "failed")
        return {"status": status, "result": result}
    except Exception as exc:
        logger.error("repo_analysis failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_website(submission: dict, output_dir: Path, eval_id: str,
                  logger: logging.Logger) -> dict:
    """Stage 2: Playwright desktop + mobile website evaluation."""
    logger.info("Stage: website — %s", submission["site_url"])
    _patch_screenshot_dir(eval_id, output_dir)
    try:
        raw = evaluate_website(submission["site_url"])
        result = json.loads(raw) if isinstance(raw, str) else raw
        return {"status": result.get("status", "failed"), "result": result}
    except Exception as exc:
        logger.error("website eval failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_ui(submission: dict, logger: logging.Logger) -> dict:
    """Stage 3: Browser-based UI dimension checks."""
    logger.info("Stage: ui — %s", submission["site_url"])
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.set_viewport_size({"width": 1366, "height": 768})
                page.goto(
                    submission["site_url"],
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
                raw = evaluate_ui(page)
            finally:
                browser.close()
        result = json.loads(raw) if isinstance(raw, str) else raw
        return {"status": result.get("status", "failed"), "result": result}
    except Exception as exc:
        logger.error("ui eval failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_lighthouse(submission: dict, logger: logging.Logger) -> dict:
    """Stage 4: Lighthouse desktop + mobile performance / accessibility / best-practices / SEO."""
    logger.info("Stage: lighthouse — %s", submission["site_url"])
    try:
        raw = run_lighthouse(submission["site_url"])
        result = json.loads(raw) if isinstance(raw, str) else raw
        status = result.get("status", "failed")
        if status == "error":
            return {
                "status": "failed",
                "error": result.get("message", "Lighthouse evaluation failed."),
                "result": result,
            }
        if status == "partial":
            return {
                "status": "partial",
                "error": result.get("message", "Lighthouse evaluation partially failed."),
                "result": result,
            }
        return {"status": status, "result": result}
    except Exception as exc:
        logger.error("lighthouse failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_topic(submission: dict, logger: logging.Logger) -> dict:
    """Stage 5: Topic-specific feature evaluation using the JSON test plan."""
    problem_id = submission["problem_id"]
    config_path = TOPIC_CONFIGS_DIR / f"{problem_id}.json"
    logger.info("Stage: topic — problem '%s'", problem_id)

    if not config_path.is_file():
        logger.warning("No topic config for problem '%s'.", problem_id)
        return {
            "status": "unavailable",
            "error": f"Topic configuration not found: {config_path}",
        }

    try:
        config = load_topic_config(str(config_path))
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                page = browser.new_page()
                page.goto(
                    submission["site_url"],
                    wait_until="domcontentloaded",
                    timeout=30000,
                )
                raw = evaluate_topic_features(page, config)
            finally:
                browser.close()
        result = json.loads(raw) if isinstance(raw, str) else raw
        return {"status": result.get("status", "failed"), "result": result}
    except Exception as exc:
        logger.error("topic eval failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_visual(website_stage: dict, output_dir: Path, eval_id: str,
                logger: logging.Logger) -> dict:
    """
    Stage 6: AI visual design evaluation using captured screenshots.
    Only runs if the website stage succeeded and produced both screenshots.
    """
    logger.info("Stage: visual")
    if website_stage.get("status") != "success":
        return {
            "status": "skipped",
            "reason": "Website evaluation did not succeed; no screenshots available.",
        }

    screenshots = website_stage.get("result", {}).get("screenshots", {})
    desktop = screenshots.get("desktop")
    mobile = screenshots.get("mobile")

    if not desktop or not mobile:
        return {
            "status": "skipped",
            "reason": "Screenshots not captured during website evaluation.",
        }

    if not Path(desktop).is_file() or not Path(mobile).is_file():
        return {
            "status": "failed",
            "error": f"Screenshot files not found on disk: desktop={desktop}, mobile={mobile}",
        }

    try:
        from tools.visual_evaluator import evaluate_visual_design
        result = evaluate_visual_design(desktop, mobile)
        raw_status = result.get("status", "failed")
        if raw_status == "success":
            return {"status": "success", "result": result}
        if raw_status == "unavailable":
            reason = result.get("message", "Visual model temporarily unavailable.")
            logger.warning("visual eval unavailable: %s", reason)
            return {"status": "unavailable", "reason": reason, "result": result}

        err_msg = result.get("message", "Visual evaluation failed.")
        logger.error("visual eval error: %s", err_msg)
        return {"status": "failed", "error": err_msg, "result": result}
    except Exception as exc:
        logger.error("visual eval failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_ai_judge(submission: dict, stages: dict, logger: logging.Logger) -> dict:
    """Stage 7: Run the official 3-run AI judging process with full context."""
    logger.info("Stage: ai_judge — team=%s", submission["team_id"])
    try:
        from tools.ai_judge import run_ai_judge

        repo_stage = stages.get("repo_analysis", {})
        repo_result = repo_stage.get("result", {}) if isinstance(repo_stage, dict) else {}

        readme_text = ""
        source_summary = ""
        source_excerpts = ""

        if isinstance(repo_result, dict):
            local_path = repo_result.get("local_path") or repo_result.get("source_path")
            if local_path and Path(local_path).is_dir():
                for candidate_name in ("README.md", "Readme.md", "readme.md"):
                    readme_file = Path(local_path) / candidate_name
                    if readme_file.is_file():
                        readme_text = readme_file.read_text(encoding="utf-8", errors="replace")[:2500]
                        break

            if not readme_text:
                readme_eval = repo_result.get("readme_evaluation", {})
                if isinstance(readme_eval, dict) and readme_eval.get("status") == "success":
                    readme_text = readme_eval.get("overall_summary", "")

            source_anal = repo_result.get("source_analysis", {})
            if isinstance(source_anal, dict):
                techs = source_anal.get("technologies", [])
                deps = source_anal.get("dependencies", [])[:15]
                detected = source_anal.get("detected_files", [])
                if techs or deps or detected:
                    source_summary = (
                        f"Detected files: {', '.join(detected)}. "
                        f"Technologies: {', '.join(techs)}. "
                        f"Dependencies: {', '.join(deps)}."
                    )

            code_insp = repo_result.get("code_inspection", {})
            if isinstance(code_insp, dict):
                snippets = []
                for item in code_insp.get("source_code", [])[:4]:
                    if isinstance(item, dict) and item.get("content"):
                        snippets.append(f"--- {item.get('file', 'file')} ---\n{item['content'][:600]}")
                source_excerpts = "\n\n".join(snippets)

        # Website, UI, Lighthouse, and Visual evidence
        evidence_parts = []
        web_res = stages.get("website", {}).get("result", {})
        if isinstance(web_res, dict) and web_res.get("status") == "success":
            evidence_parts.append(f"Website tests: {json.dumps(web_res.get('tests', {}))}")
        ui_res = stages.get("ui", {}).get("result", {})
        if isinstance(ui_res, dict) and ui_res.get("status") == "success":
            evidence_parts.append(
                f"Browser UI checks: {ui_res.get('dimensions_passed')}/{ui_res.get('total_dimensions')} passed"
            )
        lh_res = stages.get("lighthouse", {}).get("result", {})
        if isinstance(lh_res, dict) and lh_res.get("status") in ("success", "partial"):
            lh_summary = {
                "desktop": lh_res.get("desktop", {}).get("scores", {}),
                "mobile": lh_res.get("mobile", {}).get("scores", {}),
            }
            if not lh_summary["desktop"] and not lh_summary["mobile"]:
                lh_summary = lh_res.get("scores", {})
            evidence_parts.append(f"Lighthouse scores: {json.dumps(lh_summary)}")
        vis_res = stages.get("visual", {}).get("result", {})
        if isinstance(vis_res, dict) and vis_res.get("status") == "success":
            evidence_parts.append(f"Visual design total_score: {vis_res.get('total_score')}/50")

        screenshots = web_res.get("screenshots", {}) if isinstance(web_res, dict) else {}
        screenshot_paths = [
            p for p in (screenshots.get("desktop"), screenshots.get("mobile")) if p
        ]

        result = run_ai_judge(
            team_id=submission["team_id"],
            readme_text=readme_text,
            source_summary=source_summary,
            source_excerpts=source_excerpts,
            website_evidence="\n".join(evidence_parts),
            screenshot_paths=screenshot_paths or None,
        )
        status = result.get("status", "failed")
        return {"status": status, "result": result}

    except Exception as exc:
        logger.error("ai_judge failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


def _run_security(repo_stage: dict, logger: logging.Logger) -> dict:
    """Stage 8: Static security analysis of the downloaded source code."""
    logger.info("Stage: security")
    try:
        from tools.security_evaluator import evaluate_security

        repo_result = repo_stage.get("result", {}) if isinstance(repo_stage, dict) else {}
        source_dir = (
            repo_result.get("local_path") or repo_result.get("source_path")
            if isinstance(repo_result, dict)
            else None
        )

        if not source_dir or not Path(source_dir).is_dir():
            return {
                "status": "unavailable",
                "reason": "Repository source directory not available from repo_analysis stage.",
            }

        result = evaluate_security(source_dir)
        return {"status": result.get("status", "failed"), "result": result}

    except Exception as exc:
        logger.error("security eval failed: %s", exc)
        return {"status": "failed", "error": str(exc)}


# ---------------------------------------------------------------------------
# Overall evaluation status helper
# ---------------------------------------------------------------------------

def _overall_status(stages: dict) -> str:
    statuses = [v.get("status") for v in stages.values()]
    if all(s == "success" for s in statuses):
        return "success"
    if any(s == "success" for s in statuses):
        return "partial"
    return "failed"


# ---------------------------------------------------------------------------
# Single-submission runner
# ---------------------------------------------------------------------------

def _evaluate_submission(
    submission: dict,
    eval_id: str,
    output_dir: Path,
    checkpoint_dir: Path,
    logger: logging.Logger,
) -> dict:
    """
    Evaluate one submission. Loads checkpoint if available; resumes from the
    last completed stage. Returns the complete evaluation state dict.
    """

    input_key = _checkpoint_key(submission)

    # Load existing checkpoint or start fresh
    checkpoint = _load_checkpoint(checkpoint_dir, eval_id)
    if checkpoint and _is_checkpoint_stale(checkpoint, submission):
        logger.info("Checkpoint for %s is stale (inputs changed); starting fresh.", eval_id)
        checkpoint = None

    state: dict = checkpoint or {
        "eval_id":    eval_id,
        "submission": submission,
        "input_key":  input_key,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "stages":     {},
        "overall_status": "running",
    }

    stages: dict = state["stages"]

    def _stage_done(name: str) -> bool:
        s = stages.get(name, {}).get("status")
        return s in {"success", "partial", "unavailable", "skipped"}

    # Stage 1 — repo analysis
    if not _stage_done("repo_analysis"):
        stages["repo_analysis"] = _run_repo_analysis(submission, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 2 — website (Playwright)
    if not _stage_done("website"):
        stages["website"] = _run_website(submission, output_dir, eval_id, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 3 — UI
    if not _stage_done("ui"):
        stages["ui"] = _run_ui(submission, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 4 — Lighthouse
    if not _stage_done("lighthouse"):
        stages["lighthouse"] = _run_lighthouse(submission, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 5 — topic-specific
    if not _stage_done("topic"):
        stages["topic"] = _run_topic(submission, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 6 — visual AI (depends on website stage)
    if not _stage_done("visual"):
        stages["visual"] = _run_visual(stages.get("website", {}), output_dir, eval_id, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 7 — AI judge (understanding, UI look, innovation)
    if not _stage_done("ai_judge"):
        stages["ai_judge"] = _run_ai_judge(submission, stages, logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    # Stage 8 — Security analysis (repo must exist)
    if not _stage_done("security"):
        stages["security"] = _run_security(stages.get("repo_analysis", {}), logger)
        _save_checkpoint(checkpoint_dir, eval_id, state)

    state["overall_status"] = _overall_status(stages)

    # Compute official scores from stage results
    try:
        state["scores"] = compute_scores(state)
        final_val = (state["scores"].get("final_score") or {}).get("final_score", "incomplete")
        logger.info("Scores computed — status=%s final_score=%s",
                    state["scores"].get("status", "?"), final_val)
    except Exception as exc:
        logger.error("Score integration failed for %s: %s", eval_id, exc)
        state["scores"] = {"status": "failed", "error": str(exc)}

    state["completed_at"] = datetime.now(timezone.utc).isoformat()
    _save_checkpoint(checkpoint_dir, eval_id, state)

    return state


# ---------------------------------------------------------------------------
# Public batch runner
# ---------------------------------------------------------------------------

def run_batch_evaluation(
    csv_path: str,
    output_dir: str = "reports",
    plagiarism_threshold: float | None = None,
) -> dict:
    """
    Load submissions from csv_path and evaluate each one sequentially.

    Returns a summary dict with per-submission results.
    """

    output_path     = Path(output_dir).resolve()
    checkpoint_dir  = output_path / "checkpoints"
    log_dir         = Path("logs")
    results_dir     = output_path / "teams"

    for d in (output_path, checkpoint_dir, log_dir, results_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Root logger for the batch run
    batch_logger = _setup_logger(log_dir, "batch")
    batch_logger.info("=" * 60)
    batch_logger.info("Bid2Build AI — Batch evaluation starting")
    batch_logger.info("CSV: %s", csv_path)
    batch_logger.info("=" * 60)

    # Load and validate submissions
    loaded = load_submissions(csv_path)
    valid_subs   = loaded["valid"]
    invalid_subs = loaded["invalid"]
    file_errors  = loaded["errors"]

    if file_errors:
        for err in file_errors:
            batch_logger.error("CSV error: %s", err)
        return {
            "status": "aborted",
            "reason": "CSV could not be loaded.",
            "file_errors": file_errors,
        }

    batch_logger.info(
        "Loaded %d valid, %d invalid rows from %s.",
        len(valid_subs), len(invalid_subs), csv_path,
    )

    if invalid_subs:
        batch_logger.warning("Invalid rows will be skipped:")
        for inv in invalid_subs:
            for err in inv["errors"]:
                batch_logger.warning("  %s", err)

    # Process valid submissions
    all_results: list[dict] = []

    for idx, submission in enumerate(valid_subs, start=1):
        team_id    = submission["team_id"]
        problem_id = submission["problem_id"]
        eval_id    = f"{team_id}_{problem_id}"

        team_logger = _setup_logger(log_dir, eval_id)
        team_logger.info(
            "Processing %d/%d — team=%s problem=%s level=%s",
            idx, len(valid_subs), team_id, problem_id, submission["level"],
        )

        try:
            state = _evaluate_submission(
                submission=submission,
                eval_id=eval_id,
                output_dir=output_path,
                checkpoint_dir=checkpoint_dir,
                logger=team_logger,
            )
        except Exception as exc:
            team_logger.error("Unexpected failure for %s: %s", eval_id, exc)
            state = {
                "eval_id":        eval_id,
                "submission":     submission,
                "overall_status": "failed",
                "error":          str(exc),
            }

        all_results.append(state)

        # Save individual result JSON
        result_file = results_dir / f"{eval_id}.json"
        result_file.write_text(
            json.dumps(state, indent=2, default=str),
            encoding="utf-8",
        )
        team_logger.info(
            "Completed %s — overall_status=%s",
            eval_id, state.get("overall_status"),
        )
        print(
            f"  [{idx}/{len(valid_subs)}] {eval_id}: "
            f"{state.get('overall_status', '?').upper()}"
        )

    # Cross-team plagiarism check (Dolos)
    plagiarism_inputs = []
    for state in all_results:
        repo_res = state.get("stages", {}).get("repo_analysis", {}).get("result", {})
        src_dir = (
            repo_res.get("local_path") or repo_res.get("source_path")
            if isinstance(repo_res, dict)
            else None
        )
        if src_dir and Path(src_dir).is_dir():
            plagiarism_inputs.append({
                "eval_id": state["eval_id"],
                "source_dir": src_dir,
            })

    from tools.plagiarism_evaluator import run_plagiarism_check
    plagiarism_result = run_plagiarism_check(
        plagiarism_inputs, threshold=plagiarism_threshold
    ) if plagiarism_inputs else {
        "status": "unavailable",
        "tool": "dolos",
        "threshold": plagiarism_threshold,
        "threshold_configured": plagiarism_threshold is not None,
        "flags": {},
        "pairs": [],
        "flagged_pairs": [],
        "flagged_teams": [],
        "unavailable_reason": "No downloaded repositories available for plagiarism comparison.",
    }
    batch_logger.info("Plagiarism check status: %s", plagiarism_result.get("status"))

    plag_status = plagiarism_result.get("status", "unavailable")
    threshold_configured = bool(plagiarism_result.get("threshold_configured", False))
    flags = plagiarism_result.get("flags", {})
    all_pairs = plagiarism_result.get("pairs", [])

    for state in all_results:
        eid = state.get("eval_id")
        team_pairs = [
            p for p in all_pairs
            if eid in (p.get("left_team"), p.get("right_team"))
        ]

        if plag_status == "success" and eid in flags and threshold_configured:
            flagged = bool(flags[eid])
            plag_entry = {
                "status": "success",
                "flagged": flagged,
                "threshold": plagiarism_result.get("threshold"),
                "pairs": team_pairs,
            }
        elif plag_status == "success" and not threshold_configured and eid in plagiarism_result.get("compared_teams", []):
            flagged = False
            plag_entry = {
                "status": "threshold_not_configured",
                "flagged": None,
                "threshold": None,
                "reason": plagiarism_result.get("threshold_notice"),
                "pairs": team_pairs,
            }
        else:
            flagged = False
            reason = (
                plagiarism_result.get("unavailable_reason")
                or plagiarism_result.get("error")
                or "No comparable same-language peer repository in batch."
            )
            plag_entry = {
                "status": "unavailable" if plag_status != "failed" else "failed",
                "flagged": None,
                "reason": reason,
            }

        if "stages" in state:
            state["stages"]["plagiarism"] = plag_entry

        if (
            plag_status == "success"
            and threshold_configured
            and flagged
            and state.get("overall_status") in ("success", "partial")
        ):
            try:
                state["scores"] = compute_scores(state, dolos_flagged=True)
            except Exception as exc:
                batch_logger.error("Re-scoring after plagiarism flag failed for %s: %s", eid, exc)
        # Update saved individual result JSON with plagiarism stage (and updated score if flagged)
        if eid:
            (results_dir / f"{eid}.json").write_text(
                json.dumps(state, indent=2, default=str),
                encoding="utf-8",
            )

    # Batch summary
    success_count = sum(1 for r in all_results if r.get("overall_status") == "success")
    partial_count = sum(1 for r in all_results if r.get("overall_status") == "partial")
    failed_count  = sum(1 for r in all_results if r.get("overall_status") in ("failed", "error"))

    summary = {
        "status":           "complete",
        "csv_path":         str(csv_path),
        "total_valid":      len(valid_subs),
        "total_invalid":    len(invalid_subs),
        "success":          success_count,
        "partial":          partial_count,
        "failed":           failed_count,
        "plagiarism":       plagiarism_result,
        "results":          all_results,
        "invalid_rows":     invalid_subs,
    }

    summary_path = output_path / "batch_summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, default=str),
        encoding="utf-8",
    )
    batch_logger.info(
        "Batch complete — success=%d partial=%d failed=%d",
        success_count, partial_count, failed_count,
    )
    batch_logger.info("Summary saved to %s", summary_path)

    return summary
