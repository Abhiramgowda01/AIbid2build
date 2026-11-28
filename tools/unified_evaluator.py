import json

# Output limits to protect the model's context window.
MAX_STRING_LENGTH = 300
MAX_LIST_ITEMS = 8

# Large or unnecessary details to remove.
EXCLUDED_KEYS = {
    "interactions",
    "computed_styles",
    "raw_styles",
    "style_details",
    "font_families",
    "color_values",
    "screenshot_metadata",
}


def _parse_result(result):
    """Convert evaluator JSON strings into Python dictionaries."""

    if isinstance(result, dict):
        return result

    if isinstance(result, str):
        return json.loads(result)

    raise ValueError("Evaluator returned an unsupported result type.")


def _compact(value, key=None):
    """Reduce verbose evaluator output while preserving useful information."""

    if key in EXCLUDED_KEYS:
        return None

    if isinstance(value, dict):
        compacted = {}
        for k, v in value.items():
            compacted_v = _compact(v, key=k)
            if compacted_v is not None:
                compacted[k] = compacted_v
        return compacted

    if isinstance(value, list):
        return [_compact(item) for item in value[:MAX_LIST_ITEMS]]

    if isinstance(value, str) and len(value) > MAX_STRING_LENGTH:
        return value[:MAX_STRING_LENGTH] + "…"

    return value


def _run_safely(name, function, *args):
    """Run one evaluator without stopping the entire workflow."""

    try:
        result = _parse_result(function(*args))

        if not isinstance(result, dict):
            raise ValueError("Evaluator result must be a JSON object.")

        return result

    except Exception as error:
        return {
            "status": "error",
            "message": str(error)
        }


def _summarise_website(data: dict) -> dict:
    """
    Keep load status, times, JS errors and screenshot paths.
    Drop interaction inventories and raw page metadata.
    """

    desktop = data.get("desktop", {})
    mobile  = data.get("mobile",  {})

    return {
        "status":          data.get("status"),
        "desktop_status":  desktop.get("status"),
        "mobile_status":   mobile.get("status"),
        "desktop_load_ms": desktop.get("load_time_ms"),
        "mobile_load_ms":  mobile.get("load_time_ms"),
        "js_errors":       desktop.get("js_errors", [])[:3],
        "mobile_overflow": mobile.get("horizontal_overflow"),
        "screenshots":     data.get("screenshots", {}),
    }


def _summarise_ui(data: dict) -> dict:
    """
    Keep per-dimension pass/fail and key evidence.
    Drop raw computed style strings and font-family lists.
    """

    checks = data.get("checks", {})
    slim_checks = {}

    for dimension, details in checks.items():
        if not isinstance(details, dict):
            continue

        slim = {}
        for k, v in details.items():
            if k in EXCLUDED_KEYS or k == "font_family":
                continue
            if isinstance(v, str) and len(v) > 80:
                continue
            slim[k] = v

        slim_checks[dimension] = slim

    return {
        "status":            data.get("status"),
        "dimensions_passed": data.get("dimensions_passed"),
        "total_dimensions":  data.get("total_dimensions"),
        "checks":            slim_checks,
    }


def _summarise_lighthouse(data: dict) -> dict:
    """
    Keep desktop and mobile category scores separately plus top 5 failing audits.
    """

    audits = data.get("failed_audits", [])[:5]
    slim_audits = [
        {"title": a.get("title"), "score": a.get("score")}
        for a in audits
    ]

    desktop = data.get("desktop", {})
    mobile = data.get("mobile", {})

    return {
        "status":             data.get("status"),
        "lighthouse_version": data.get("lighthouse_version"),
        "scores":             data.get("scores", {}),
        "desktop": {
            "status": desktop.get("status"),
            "scores": desktop.get("scores", {}),
        } if isinstance(desktop, dict) and desktop else None,
        "mobile": {
            "status": mobile.get("status"),
            "scores": mobile.get("scores", {}),
        } if isinstance(mobile, dict) and mobile else None,
        "top_failed_audits":  slim_audits,
    }


def _summarise_visual(data: dict) -> dict:
    """
    Keep all five dimension scores (with short reasons), total score,
    top 3 strengths and top 3 improvements.
    """

    if data.get("status") in ("error", "skipped", "unavailable"):
        return data

    dimensions = [
        "visual_hierarchy",
        "color_harmony",
        "typography",
        "spacing_alignment",
        "responsive_consistency",
    ]

    scores = {}
    for dim in dimensions:
        item = data.get(dim, {})
        reason = (item.get("reason") or "")[:200]
        scores[dim] = {
            "score":  item.get("score"),
            "reason": reason
        }

    return {
        "status":        data.get("status"),
        "total_score":   data.get("total_score"),
        "maximum_score": data.get("maximum_score"),
        "average_score": data.get("average_score"),
        "scores":        scores,
        "strengths":     data.get("strengths", [])[:3],
        "improvements":  data.get("improvements", [])[:3],
    }


def run_unified_evaluation(
    url,
    website_runner,
    ui_runner,
    lighthouse_runner,
    visual_runner
):
    """
    Coordinate website, browser UI, Lighthouse and visual evaluations.

    Returns a compact summary to protect the model's context window.
    Evaluator functions are injected by tool_registry.py.
    """

    # 1. Website evaluation and screenshot capture
    website_raw = _run_safely("website", website_runner, url)
    website     = _summarise_website(website_raw)

    # 2. Browser-based UI evaluation
    ui_raw = _run_safely("ui", ui_runner, url)
    ui     = _summarise_ui(ui_raw)

    # 3. Lighthouse performance evaluation
    lighthouse_raw = _run_safely("lighthouse", lighthouse_runner, url)
    lighthouse     = _summarise_lighthouse(lighthouse_raw)

    # 4. AI visual design evaluation — only if screenshots captured
    screenshots = website_raw.get("screenshots", {})
    desktop     = screenshots.get("desktop")
    mobile      = screenshots.get("mobile")

    if website_raw.get("status") == "success" and desktop and mobile:
        visual_raw = _run_safely("visual_design", visual_runner, desktop, mobile)
        visual     = _summarise_visual(visual_raw)
    else:
        visual = {
            "status":  "skipped",
            "message": "Valid desktop and mobile screenshots were not available."
        }

    # Determine overall execution status
    statuses = [
        website.get("status"),
        ui.get("status"),
        lighthouse.get("status"),
        visual.get("status"),
    ]

    if all(s == "success" for s in statuses):
        overall = "success"
    elif any(s == "success" for s in statuses):
        overall = "partial_success"
    else:
        overall = "error"

    return {
        "status": overall,
        "url":    url,
        "summary": {
            "website":       website.get("status"),
            "ui":            ui.get("status"),
            "lighthouse":    lighthouse.get("status"),
            "visual_design": visual.get("status"),
        },
        "evaluations": {
            "website":       website,
            "ui":            ui,
            "lighthouse":    lighthouse,
            "visual_design": visual,
        }
    }
