import math
import statistics


RUBRIC_WEIGHTS = {
    "easy": {
        "design_approach": 25,
        "functionality": 40,
        "topic_specific": 15,
        "innovation": 10,
        "code_readme": 10,
    },
    "hard": {
        "design_approach": 15,
        "functionality": 60,
        "topic_specific": 10,
        "innovation": 10,
        "code_readme": 5,
    },
}


def _validate_finite_number(value: float, name: str) -> float:
    """Validate that a value is a finite int/float (not bool, NaN, or inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number.")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite (not NaN or infinity).")
    return float(value)


def _validate_range(value: float, minimum: float, maximum: float, name: str) -> float:
    """Validate that a finite numeric input falls within [minimum, maximum]."""
    num = _validate_finite_number(value, name)
    if not (minimum <= num <= maximum):
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return num


def _validate_max_marks(max_marks: float) -> float:
    """Validate that max_marks is a finite, non-negative number."""
    num = _validate_finite_number(max_marks, "max_marks")
    if num < 0:
        raise ValueError("max_marks must be non-negative.")
    return num


def calculate_median_score(scores: list[float]) -> float:
    """Generic helper returning the median of a non-empty list of finite 0-100 scores."""
    if not scores:
        raise ValueError("scores must be a non-empty list.")
    validated = [
        _validate_range(score, 0, 100, f"score[{idx}]")
        for idx, score in enumerate(scores)
    ]
    return float(statistics.median(validated))


def calculate_ai_median_score(scores: list[float]) -> float:
    """Validate 3 successful AI judge runs on the 0-10 scale and return their median."""
    if not isinstance(scores, list) or len(scores) != 3:
        raise ValueError("AI judging requires exactly 3 successful runs.")
    validated = [
        _validate_range(score, 0, 10, f"ai_score[{idx}]")
        for idx, score in enumerate(scores)
    ]
    return round(float(statistics.median(validated)), 2)


def get_level_weights(level: str) -> dict:
    """Return official mark distribution for 'easy' or 'hard' level."""
    normalized = str(level).strip().lower()
    if normalized not in RUBRIC_WEIGHTS:
        raise ValueError("level must be 'easy' or 'hard'.")
    return RUBRIC_WEIGHTS[normalized]


def score_functionality(tests_passed: int, total_tests: int, max_marks: float) -> dict:
    """Functionality = Maximum marks * (tests passed / total tests)."""
    validated_max = _validate_max_marks(max_marks)
    if isinstance(total_tests, bool) or not isinstance(total_tests, int) or total_tests < 0:
        raise ValueError("total_tests must be a non-negative integer.")
    if isinstance(tests_passed, bool) or not isinstance(tests_passed, int) or tests_passed < 0:
        raise ValueError("tests_passed must be a non-negative integer.")
    if tests_passed > total_tests:
        raise ValueError("tests_passed cannot exceed total_tests.")

    ratio = (tests_passed / total_tests) if total_tests > 0 else 0.0
    score = round(validated_max * ratio, 2)

    return {
        "score": score,
        "max_marks": validated_max,
        "tests_passed": tests_passed,
        "total_tests": total_tests,
    }


def score_topic_specific(features_found: int, max_marks: float) -> dict:
    """Topic-specific = Maximum marks * (features found / 5)."""
    validated_max = _validate_max_marks(max_marks)
    if isinstance(features_found, bool) or not isinstance(features_found, int):
        raise ValueError("features_found must be an integer.")
    if not (0 <= features_found <= 5):
        raise ValueError("features_found must be between 0 and 5.")

    score = round(validated_max * (features_found / 5.0), 2)

    return {
        "score": score,
        "max_marks": validated_max,
        "features_found": features_found,
        "total_features": 5,
    }


def score_code_readme(
    readme_sections_score: float,
    project_structure_score: float,
    security_score: float,
    max_marks: float,
) -> dict:
    """
    Code & README = Maximum marks * (score out of 100).
    Comprises: README sections (0-40), clean project structure (0-20), security (0-40).
    """
    validated_max = _validate_max_marks(max_marks)
    readme = _validate_range(readme_sections_score, 0, 40, "readme_sections_score")
    structure = _validate_range(project_structure_score, 0, 20, "project_structure_score")
    security = _validate_range(security_score, 0, 40, "security_score")

    total_out_of_100 = readme + structure + security
    score = round(validated_max * (total_out_of_100 / 100.0), 2)

    return {
        "score": score,
        "max_marks": validated_max,
        "raw_total_100": round(total_out_of_100, 2),
        "components": {
            "readme_sections": readme,
            "project_structure": structure,
            "security": security,
        },
    }


def score_design_approach(
    understanding_score: float,
    ui_score: float,
    lighthouse_accessibility: float,
    lighthouse_best_practices: float,
    max_marks: float,
) -> dict:
    """
    Design & Approach = Maximum marks * (40% understanding + 30% UI + 30% Lighthouse).
    AI scores (0-10) are converted to proportions; Lighthouse uses the average of
    mobile Accessibility and Best Practices (0-100).
    """
    validated_max = _validate_max_marks(max_marks)
    understanding = _validate_range(understanding_score, 0, 10, "understanding_score")
    ui = _validate_range(ui_score, 0, 10, "ui_score")
    accessibility = _validate_range(lighthouse_accessibility, 0, 100, "lighthouse_accessibility")
    best_practices = _validate_range(lighthouse_best_practices, 0, 100, "lighthouse_best_practices")

    understanding_ratio = understanding / 10.0
    ui_ratio = ui / 10.0
    lighthouse_avg = (accessibility + best_practices) / 2.0
    lighthouse_ratio = lighthouse_avg / 100.0

    weighted_ratio = (0.40 * understanding_ratio) + (0.30 * ui_ratio) + (0.30 * lighthouse_ratio)
    score = round(validated_max * weighted_ratio, 2)

    return {
        "score": score,
        "max_marks": validated_max,
        "weighted_percentage": round(weighted_ratio * 100, 2),
        "components": {
            "understanding_0_10": understanding,
            "ui_0_10": ui,
            "lighthouse_avg_0_100": round(lighthouse_avg, 2),
        },
    }


def score_innovation(
    ai_innovation_score: float,
    max_marks: float,
    dolos_copy_flagged: bool = False,
) -> dict:
    """
    Innovation = Maximum marks * (AI innovation score / 10),
    halved if Dolos flags copying.
    """
    validated_max = _validate_max_marks(max_marks)
    innovation = _validate_range(ai_innovation_score, 0, 10, "ai_innovation_score")
    if not isinstance(dolos_copy_flagged, bool):
        raise ValueError("dolos_copy_flagged must be a boolean.")

    raw_score = validated_max * (innovation / 10.0)
    final_score = raw_score * 0.5 if dolos_copy_flagged else raw_score

    return {
        "score": round(final_score, 2),
        "max_marks": validated_max,
        "ai_innovation_0_10": innovation,
        "dolos_copy_flagged": dolos_copy_flagged,
    }


def calculate_app_score(
    level: str,
    tests_passed: int,
    total_tests: int,
    features_found: int,
    understanding_score: float,
    ui_score: float,
    lighthouse_accessibility: float,
    lighthouse_best_practices: float,
    ai_innovation_score: float,
    readme_sections_score: float,
    project_structure_score: float,
    security_score: float,
    dolos_copy_flagged: bool = False,
) -> dict:
    """Calculate the complete 0-100 app score for a single submission."""
    weights = get_level_weights(level)

    design = score_design_approach(
        understanding_score=understanding_score,
        ui_score=ui_score,
        lighthouse_accessibility=lighthouse_accessibility,
        lighthouse_best_practices=lighthouse_best_practices,
        max_marks=weights["design_approach"],
    )
    functionality = score_functionality(
        tests_passed=tests_passed,
        total_tests=total_tests,
        max_marks=weights["functionality"],
    )
    topic = score_topic_specific(
        features_found=features_found,
        max_marks=weights["topic_specific"],
    )
    innovation = score_innovation(
        ai_innovation_score=ai_innovation_score,
        max_marks=weights["innovation"],
        dolos_copy_flagged=dolos_copy_flagged,
    )
    code_readme = score_code_readme(
        readme_sections_score=readme_sections_score,
        project_structure_score=project_structure_score,
        security_score=security_score,
        max_marks=weights["code_readme"],
    )

    total_app_score = round(
        design["score"]
        + functionality["score"]
        + topic["score"]
        + innovation["score"]
        + code_readme["score"],
        2,
    )

    return {
        "status": "success",
        "level": str(level).strip().lower(),
        "total_app_score": total_app_score,
        "maximum_app_score": 100,
        "breakdown": {
            "design_approach": design,
            "functionality": functionality,
            "topic_specific": topic,
            "innovation": innovation,
            "code_readme": code_readme,
        },
    }


def calculate_final_score(
    app_scores: list[float],
    unspent_points: int = 0,
    penalty: float = 0,
) -> dict:
    """
    Final Score = max(App Scores) + floor(Unspent Points / 5) - Penalty.
    """
    if not app_scores:
        raise ValueError("app_scores must contain at least one score.")

    validated_scores = [
        _validate_range(s, 0, 100, f"app_scores[{idx}]")
        for idx, s in enumerate(app_scores)
    ]

    if isinstance(unspent_points, bool) or not isinstance(unspent_points, int) or unspent_points < 0:
        raise ValueError("unspent_points must be a non-negative integer.")

    validated_penalty = _validate_finite_number(penalty, "penalty")
    if validated_penalty < 0:
        raise ValueError("penalty must be non-negative.")

    best_app_score = max(validated_scores)
    unspent_bonus = math.floor(unspent_points / 5)
    final_score = round(best_app_score + unspent_bonus - validated_penalty, 2)

    return {
        "status": "success",
        "best_app_score": best_app_score,
        "unspent_points": unspent_points,
        "unspent_bonus": unspent_bonus,
        "penalty": validated_penalty,
        "final_score": final_score,
    }
