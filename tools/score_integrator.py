"""
tools/score_integrator.py

Bridges batch_runner stage results to scoring_engine.py with strict
scoring eligibility.

Rules:
- Missing data must NEVER become an invented score.
- Unavailable security must NEVER receive 40/40.
- Missing functionality tests must NOT be treated as 5 failed tests.
- Missing AI scores must NOT become 0.
- Missing README file (confirmed absent/empty in repo) = 0/40;
  missing/failed README evaluation (repo_analysis failed/unavailable) = incomplete.
- Partial category scores are stored in `partial_scores`;
  `app_score` and `final_score` are populated ONLY when all 5 categories
  are complete (`eligible_for_ranking = True`).
"""

import logging
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Per-dimension extractors — return (value_or_None, evidence_notes)
# ---------------------------------------------------------------------------

def _extract_lighthouse(lh_stage: dict) -> tuple[float | None, float | None, list[str]]:
    """
    Return (mobile_accessibility_0_100, mobile_best_practices_0_100, evidence_notes).

    Official rule: uses ONLY mobile Accessibility and mobile Best Practices.
    NEVER falls back to desktop scores when mobile Lighthouse failed or is missing.
    """
    stage_status = lh_stage.get("status", "not_tested")
    if stage_status not in ("success", "partial"):
        return None, None, [f"Lighthouse: stage status is '{stage_status}' — incomplete"]

    result = lh_stage.get("result", {})
    if not isinstance(result, dict):
        return None, None, ["Lighthouse: result object missing — incomplete"]

    mobile = result.get("mobile")
    if not isinstance(mobile, dict):
        return None, None, [
            "Lighthouse: mobile audit results missing — incomplete (desktop scores not substituted)"
        ]

    if mobile.get("status") != "success":
        reason = mobile.get("message") or mobile.get("status", "failed")
        return None, None, [
            f"Lighthouse mobile audit did not succeed ({reason}) — incomplete (desktop scores not substituted)"
        ]

    mobile_scores = mobile.get("scores")
    if not isinstance(mobile_scores, dict) or not mobile_scores:
        return None, None, ["Lighthouse: mobile scores missing — incomplete"]

    acc = mobile_scores.get("accessibility")
    bp = mobile_scores.get("best_practices")
    if acc is None or bp is None:
        return None, None, [
            "Lighthouse: mobile accessibility or best_practices missing — incomplete"
        ]

    if isinstance(acc, bool) or isinstance(bp, bool):
        return None, None, ["Lighthouse: invalid boolean mobile score — incomplete"]

    try:
        acc_f = float(acc)
        bp_f = float(bp)
        if not (0.0 <= acc_f <= 100.0 and 0.0 <= bp_f <= 100.0):
            return None, None, ["Lighthouse: mobile scores out of [0, 100] range — incomplete"]
        return acc_f, bp_f, [
            f"lighthouse_mobile_accessibility: {acc_f}",
            f"lighthouse_mobile_best_practices: {bp_f}",
        ]
    except (TypeError, ValueError):
        return None, None, ["Lighthouse: non-numeric mobile scores — incomplete"]


def _extract_ui_score(visual_stage: dict, ui_stage: dict) -> tuple[float | None, str | None, list[str]]:
    """
    Extract UI score (0-10). Prefers visual_evaluator if it succeeded,
    otherwise falls back to browser ui_evaluator if it succeeded.
    Returns (None, None, notes) if neither succeeded.
    """
    if visual_stage.get("status") == "success":
        result = visual_stage.get("result", {})
        total = result.get("total_score")
        maximum = result.get("maximum_score", 50) or 50
        if isinstance(total, (int, float)) and not isinstance(total, bool):
            ui_10 = round((float(total) / float(maximum)) * 10, 2)
            return ui_10, "visual_evaluator", [f"visual_ui_score: {total}/{maximum} -> {ui_10}/10"]

    if ui_stage.get("status") == "success":
        result = ui_stage.get("result", {})
        passed = result.get("dimensions_passed")
        total = result.get("total_dimensions", 5)
        if isinstance(passed, (int, float)) and isinstance(total, (int, float)) and total > 0:
            ui_10 = round((float(passed) / float(total)) * 10, 2)
            return ui_10, "ui_evaluator", [f"ui_score: {passed}/{total} dimensions passed -> {ui_10}/10"]

    return None, None, ["ui_score: neither visual nor ui evaluator succeeded — incomplete"]


def _extract_ai_scores(ai_stage: dict) -> tuple[float | None, float | None, list[str]]:
    """
    Extract (understanding_0_10, innovation_0_10, notes) from ai_judge stage.
    Returns (None, None, notes) unless ai_judge status == 'success' with valid medians.
    """
    status = ai_stage.get("status", "not_tested")
    if status != "success":
        return None, None, [f"ai_judge: status is '{status}' — incomplete (no score invented)"]

    result = ai_stage.get("result", {})
    medians = result.get("medians") if isinstance(result, dict) else None
    if not isinstance(medians, dict):
        return None, None, ["ai_judge: medians missing — incomplete"]

    und = medians.get("understanding_feasibility")
    inn = medians.get("innovation")
    if und is None or inn is None:
        return None, None, ["ai_judge: median keys missing — incomplete"]

    try:
        und_f = float(und)
        inn_f = float(inn)
        return und_f, inn_f, [
            f"understanding_feasibility_median: {und_f}/10",
            f"innovation_median: {inn_f}/10",
        ]
    except (TypeError, ValueError):
        return None, None, ["ai_judge: non-numeric medians — incomplete"]


def _extract_functionality(website_stage: dict) -> tuple[int | None, int | None, list[str]]:
    """
    Extract real (tests_passed, total_tests, notes) from website_evaluator output.
    Does NOT derive from topic_specific and does NOT assume 5 tests if missing.
    """
    status = website_stage.get("status", "not_tested")
    if status != "success":
        return None, None, [f"functionality: website stage status is '{status}' — incomplete"]

    result = website_stage.get("result", {})
    if not isinstance(result, dict):
        return None, None, ["functionality: website result missing — incomplete"]

    tests = result.get("tests")
    if not isinstance(tests, dict) or not tests:
        return None, None, ["functionality: website 'tests' object missing — incomplete"]

    passed = 0
    total = 0
    notes = []

    if "desktop_loaded" in tests:
        total += 1
        if bool(tests["desktop_loaded"]):
            passed += 1

    if "mobile_loaded" in tests:
        total += 1
        if bool(tests["mobile_loaded"]):
            passed += 1

    if tests.get("mobile_horizontal_overflow") is not None:
        total += 1
        if tests["mobile_horizontal_overflow"] is False:
            passed += 1

    if isinstance(tests.get("javascript_error_count"), int):
        total += 1
        if tests["javascript_error_count"] == 0:
            passed += 1

    # Include interaction_tests if they actually ran (not skipped)
    inter = result.get("interaction_tests")
    if isinstance(inter, dict) and inter.get("status") in ("success", "partial"):
        for key in ("working_button", "registration_form", "disabled_button"):
            item = inter.get(key)
            if isinstance(item, dict) and "passed" in item:
                total += 1
                if bool(item["passed"]):
                    passed += 1
        broken = inter.get("broken_button")
        if isinstance(broken, dict) and "error_detected" in broken:
            total += 1
            if bool(broken["error_detected"]):
                passed += 1

    if total == 0:
        return None, None, ["functionality: 0 website tests executed — incomplete"]

    notes.append(f"functionality: {passed}/{total} website checks passed")
    return passed, total, notes


def _extract_topic(topic_stage: dict) -> tuple[int | None, list[str]]:
    """Extract features_found (0-5) from topic_evaluator stage."""
    status = topic_stage.get("status", "not_tested")
    if status != "success":
        return None, [f"topic_specific: stage status is '{status}' — incomplete"]

    result = topic_stage.get("result", {})
    features_found = result.get("features_found") if isinstance(result, dict) else None
    if features_found is None or isinstance(features_found, bool):
        return None, ["topic_specific: features_found missing — incomplete"]

    try:
        ff = max(0, min(5, int(features_found)))
        return ff, [f"features_found: {ff}/5"]
    except (TypeError, ValueError):
        return None, ["topic_specific: invalid features_found — incomplete"]


def _extract_readme_score(repo_stage: dict) -> tuple[float | None, list[str]]:
    """
    Extract README sections score (0-40) from repo_analysis stage.
    Distinguishes an actual missing/empty README file (0.0/40) from
    missing/failed repo analysis (None -> incomplete).
    """
    if repo_stage.get("status") != "success":
        return None, [f"readme: repo_analysis status is '{repo_stage.get('status', 'not_tested')}' — incomplete"]

    result = repo_stage.get("result", {})
    readme_eval = result.get("readme_evaluation") if isinstance(result, dict) else None
    if not isinstance(readme_eval, dict):
        return None, ["readme: readme_evaluation missing — incomplete"]

    if readme_eval.get("status") != "success":
        msg = str(readme_eval.get("message", ""))
        if "README file not found" in msg or "README file is empty" in msg:
            return 0.0, [f"readme: {msg} -> 0.0/40"]
        return None, [f"readme: evaluation failed ({msg}) — incomplete"]

    dims = [
        "problem_understanding",
        "solution_clarity",
        "feature_specificity",
        "technical_feasibility",
        "innovation",
    ]
    scores = []
    for dim in dims:
        item = readme_eval.get(dim, {})
        sc = item.get("score") if isinstance(item, dict) else None
        if isinstance(sc, (int, float)) and not isinstance(sc, bool):
            scores.append(float(sc))

    if len(scores) != len(dims):
        return None, ["readme: incomplete dimension scores — incomplete"]

    avg = sum(scores) / len(scores)
    readme_40 = round((avg / 10.0) * 40.0, 2)
    return readme_40, [f"readme_score: avg {round(avg, 2)}/10 -> {readme_40}/40"]


def _extract_project_structure(repo_stage: dict) -> tuple[float | None, list[str]]:
    """Extract project structure score (0-20) from repo_analysis stage."""
    if repo_stage.get("status") != "success":
        return None, [f"project_structure: repo_analysis status is '{repo_stage.get('status', 'not_tested')}' — incomplete"]

    result = repo_stage.get("result", {})
    source = result.get("source_analysis") if isinstance(result, dict) else None
    if not isinstance(source, dict):
        return None, ["project_structure: source_analysis missing — incomplete"]

    detected = source.get("detected_files", [])
    errors = source.get("errors", [])
    score = min(20.0, len(detected) * 4.0)
    if errors:
        score = max(0.0, score - len(errors) * 2.0)

    return round(score, 2), [
        f"project_structure: {len(detected)} detected files, {len(errors)} errors -> {round(score, 2)}/20"
    ]


def _extract_security(security_stage: dict) -> tuple[float | None, list[str]]:
    """
    Extract security_score_40 (0-40) from security stage.
    NEVER awards 40/40 when security is unavailable or failed.
    """
    status = security_stage.get("status", "not_tested")
    if status != "success":
        return None, [f"security: status is '{status}' — no marks awarded (incomplete)"]

    result = security_stage.get("result", {})
    score = result.get("security_score_40") if isinstance(result, dict) else None
    if score is None or isinstance(score, bool):
        return None, ["security: security_score_40 missing — incomplete"]

    try:
        val = float(score)
        return val, [f"security_score_40: {val}/40"]
    except (TypeError, ValueError):
        return None, ["security: invalid security_score_40 — incomplete"]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compute_scores(
    eval_state: dict,
    dolos_flagged: bool = False,
    penalty: float = 0.0,
) -> dict:
    """
    Derive score inputs from stage results and compute official scores
    with strict completeness enforcement.
    """
    from tools.scoring_engine import (
        get_level_weights,
        score_design_approach,
        score_functionality,
        score_topic_specific,
        score_innovation,
        score_code_readme,
        calculate_app_score,
        calculate_final_score,
    )

    submission = eval_state.get("submission", {})
    stages = eval_state.get("stages", {})
    level = submission.get("level", "easy")
    unspent = submission.get("unspent_points", 0)
    weights = get_level_weights(level)

    repo_stage = stages.get("repo_analysis", {})
    website_stage = stages.get("website", {})
    ui_stage = stages.get("ui", {})
    lh_stage = stages.get("lighthouse", {})
    topic_stage = stages.get("topic", {})
    visual_stage = stages.get("visual", {})
    ai_stage = stages.get("ai_judge", {})
    security_stage = stages.get("security", {})

    ui_10, ui_source, notes_ui = _extract_ui_score(visual_stage, ui_stage)
    lh_acc, lh_bp, notes_lh = _extract_lighthouse(lh_stage)
    und_10, inn_10, notes_ai = _extract_ai_scores(ai_stage)
    tests_passed, total_tests, notes_func = _extract_functionality(website_stage)
    features_found, notes_topic = _extract_topic(topic_stage)
    readme_40, notes_rm = _extract_readme_score(repo_stage)
    structure_20, notes_st = _extract_project_structure(repo_stage)
    security_40, notes_sec = _extract_security(security_stage)

    evidence = {
        "ui_score_source": ui_source,
        "ui": notes_ui,
        "lighthouse": notes_lh,
        "ai_judge": notes_ai,
        "functionality": notes_func,
        "topic_specific": notes_topic,
        "readme": notes_rm,
        "project_structure": notes_st,
        "security": notes_sec,
    }

    inputs = {
        "level": level,
        "understanding_score": und_10,
        "ui_score": ui_10,
        "lighthouse_accessibility": lh_acc,
        "lighthouse_best_practices": lh_bp,
        "ai_innovation_score": inn_10,
        "features_found": features_found,
        "tests_passed": tests_passed,
        "total_tests": total_tests,
        "readme_sections_score": readme_40,
        "project_structure_score": structure_20,
        "security_score": security_40,
        "dolos_copy_flagged": dolos_flagged,
        "unspent_points": unspent,
        "penalty": penalty,
    }

    partial_scores: dict[str, Any] = {}
    missing_components: list[str] = []

    if und_10 is not None and ui_10 is not None and lh_acc is not None and lh_bp is not None:
        partial_scores["design_approach"] = score_design_approach(
            und_10, ui_10, lh_acc, lh_bp, weights["design_approach"]
        )
    else:
        missing_components.append("design_approach")

    if tests_passed is not None and total_tests is not None:
        partial_scores["functionality"] = score_functionality(
            tests_passed, total_tests, weights["functionality"]
        )
    else:
        missing_components.append("functionality")

    if features_found is not None:
        partial_scores["topic_specific"] = score_topic_specific(
            features_found, weights["topic_specific"]
        )
    else:
        missing_components.append("topic_specific")

    if inn_10 is not None:
        partial_scores["innovation"] = score_innovation(
            inn_10, weights["innovation"], dolos_copy_flagged=dolos_flagged
        )
    else:
        missing_components.append("innovation")

    if readme_40 is not None and structure_20 is not None and security_40 is not None:
        partial_scores["code_readme"] = score_code_readme(
            readme_40, structure_20, security_40, weights["code_readme"]
        )
    else:
        missing_components.append("code_readme")

    eligible = len(missing_components) == 0

    if eligible:
        app_result = calculate_app_score(
            level=level,
            tests_passed=tests_passed,
            total_tests=total_tests,
            features_found=features_found,
            understanding_score=und_10,
            ui_score=ui_10,
            lighthouse_accessibility=lh_acc,
            lighthouse_best_practices=lh_bp,
            ai_innovation_score=inn_10,
            readme_sections_score=readme_40,
            project_structure_score=structure_20,
            security_score=security_40,
            dolos_copy_flagged=dolos_flagged,
        )
        final_result = calculate_final_score(
            app_scores=[app_result["total_app_score"]],
            unspent_points=unspent,
            penalty=penalty,
        )
        return {
            "status": "complete",
            "eligible_for_ranking": True,
            "missing_components": [],
            "partial_scores": partial_scores,
            "app_score": app_result,
            "final_score": final_result,
            "evidence": evidence,
            "inputs": inputs,
        }

    return {
        "status": "incomplete",
        "eligible_for_ranking": False,
        "missing_components": missing_components,
        "partial_scores": partial_scores,
        "app_score": None,
        "final_score": None,
        "evidence": evidence,
        "inputs": inputs,
    }
