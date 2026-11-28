import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse


# Categories we extract from every Lighthouse run
CATEGORIES = ["performance", "accessibility", "best-practices", "seo"]
LIGHTHOUSE_TIMEOUT_S = 120


def _validate_localhost_url(url: str) -> str | None:
    """
    Return None if the URL is a valid localhost URL, or an error message.
    """
    try:
        parsed = urlparse(url)
    except (ValueError, TypeError, AttributeError):
        return "Could not parse URL."

    if parsed.scheme not in ("http", "https"):
        return "URL must use http or https."

    if parsed.hostname not in ("127.0.0.1", "localhost"):
        return "Only localhost URLs are allowed during development."

    if parsed.username is not None or parsed.password is not None:
        return "URL must not contain credentials."

    return None


def _run_lighthouse(
    url: str,
    output_path: str,
    extra_flags: list[str] | None = None,
) -> tuple[int, str]:
    """
    Run Lighthouse CLI and return (return_code, stderr_output).
    """
    lighthouse_path = shutil.which("lighthouse")
    if not lighthouse_path:
        return 1, "Lighthouse CLI was not found in PATH."

    command = [
        lighthouse_path,
        url,
        "--output=json",
        f"--output-path={output_path}",
        "--only-categories=performance,accessibility,best-practices,seo",
        "--chrome-flags=--headless --no-sandbox --disable-gpu",
        "--quiet",
        "--no-enable-error-reporting",
        *(extra_flags or []),
    ]

    if platform.system().lower() == "windows":
        full_cmd = ["cmd.exe", "/c", *command]
    else:
        full_cmd = command

    result = subprocess.run(
        full_cmd,
        capture_output=True,
        text=True,
        timeout=LIGHTHOUSE_TIMEOUT_S,
    )

    return result.returncode, result.stderr


def _extract_scores(report: dict) -> dict:
    """
    Pull the numeric score (0-100) for each Lighthouse category.
    Returns None for a category when the data is absent.
    """
    categories = report.get("categories", {})
    scores = {}

    for key in CATEGORIES:
        category = categories.get(key)
        if category and isinstance(category.get("score"), (int, float)) and not isinstance(category.get("score"), bool):
            scores[key] = round(category["score"] * 100)
        else:
            scores[key] = None

    return scores


def _extract_audits(report: dict) -> list:
    """
    Return a summary of failed or warn-level audits for context.
    Limits output to the 10 most impactful items.
    """
    audits = report.get("audits", {})
    failures = []

    for audit_id, audit in audits.items():
        score = audit.get("score")
        display = audit.get("displayValue", "")
        title = audit.get("title", audit_id)

        if (
            isinstance(score, (int, float))
            and not isinstance(score, bool)
            and score < 0.9
            and audit.get("scoreDisplayMode") not in ("informative", "notApplicable", "manual")
        ):
            failures.append({
                "id": audit_id,
                "title": title,
                "score": round(score * 100) if score is not None else None,
                "display_value": display,
            })

    failures.sort(key=lambda a: (a["score"] is None, a["score"] or 0))
    return failures[:10]


def _run_single_audit(
    url: str,
    form_factor: str,
    extra_flags: list[str],
) -> dict:
    """
    Run one Lighthouse pass ('desktop' or 'mobile') and return a structured result dict.
    Explicitly handles timeouts, CLI/browser runtime failures, and invalid JSON.
    """
    fd, output_path = tempfile.mkstemp(suffix=".json")
    os.close(fd)

    try:
        return_code, stderr = _run_lighthouse(url, output_path, extra_flags=extra_flags)
        report_file = Path(output_path)

        if return_code != 0 and (not report_file.is_file() or report_file.stat().st_size == 0):
            return {
                "status": "error",
                "form_factor": form_factor,
                "message": (
                    f"Lighthouse ({form_factor}) failed with exit code {return_code}: "
                    f"{(stderr or '').strip()[:400]}"
                ),
            }

        if not report_file.is_file() or report_file.stat().st_size == 0:
            return {
                "status": "error",
                "form_factor": form_factor,
                "message": (
                    f"Lighthouse ({form_factor}) did not produce a report "
                    f"(exit code {return_code}). stderr: {(stderr or '')[:400]}"
                ),
            }

        with report_file.open("r", encoding="utf-8") as f:
            report = json.load(f)

        runtime_error = report.get("runtimeError")
        if isinstance(runtime_error, dict) and runtime_error:
            msg = runtime_error.get("message") or runtime_error.get("code") or "Lighthouse browser runtime error."
            return {
                "status": "error",
                "form_factor": form_factor,
                "message": f"Lighthouse ({form_factor}) browser error: {msg}",
            }

        scores = _extract_scores(report)
        mapped_scores = {
            "performance": scores.get("performance"),
            "accessibility": scores.get("accessibility"),
            "best_practices": scores.get("best-practices"),
            "seo": scores.get("seo"),
        }

        if all(v is None for v in mapped_scores.values()):
            return {
                "status": "error",
                "form_factor": form_factor,
                "message": f"Lighthouse ({form_factor}) returned no category scores.",
            }

        audits = _extract_audits(report)
        return {
            "status": "success",
            "form_factor": form_factor,
            "fetch_time": report.get("fetchTime", "unknown"),
            "lighthouse_version": report.get("lighthouseVersion", "unknown"),
            "scores": mapped_scores,
            "failed_audits": audits,
        }

    except subprocess.TimeoutExpired:
        return {
            "status": "error",
            "form_factor": form_factor,
            "message": f"Lighthouse ({form_factor}) timed out after {LIGHTHOUSE_TIMEOUT_S} seconds.",
        }

    except json.JSONDecodeError as error:
        return {
            "status": "error",
            "form_factor": form_factor,
            "message": f"Could not parse Lighthouse ({form_factor}) report: {error}",
        }

    except Exception as error:
        return {
            "status": "error",
            "form_factor": form_factor,
            "message": f"Lighthouse ({form_factor}) failed: {error}",
        }

    finally:
        try:
            Path(output_path).unlink(missing_ok=True)
        except Exception:
            pass


def run_lighthouse(url: str) -> str:
    """
    Run desktop and mobile Lighthouse audits on a localhost website and return JSON.

    Desktop and mobile results are stored separately under 'desktop' and 'mobile'.
    Official Design & Approach scoring uses mobile Accessibility and Best Practices.
    """
    error = _validate_localhost_url(url)
    if error:
        return json.dumps({
            "status": "error",
            "message": error,
            "desktop": {"status": "error", "form_factor": "desktop", "message": error},
            "mobile": {"status": "error", "form_factor": "mobile", "message": error},
        }, indent=2)

    desktop = _run_single_audit(
        url,
        form_factor="desktop",
        extra_flags=["--preset=desktop"],
    )
    mobile = _run_single_audit(
        url,
        form_factor="mobile",
        extra_flags=["--form-factor=mobile", "--screenEmulation.mobile"],
    )

    desktop_ok = desktop.get("status") == "success"
    mobile_ok = mobile.get("status") == "success"

    if desktop_ok and mobile_ok:
        overall_status = "success"
    elif desktop_ok or mobile_ok:
        overall_status = "partial"
    else:
        overall_status = "error"

    primary = desktop if desktop_ok else (mobile if mobile_ok else {})
    payload = {
        "status": overall_status,
        "url": url,
        "fetch_time": primary.get("fetch_time", "unknown"),
        "lighthouse_version": primary.get("lighthouse_version", "unknown"),
        "scores": desktop.get("scores", {}) if desktop_ok else {},
        "failed_audits": desktop.get("failed_audits", []) if desktop_ok else [],
        "desktop": desktop,
        "mobile": mobile,
    }
    if overall_status != "success":
        errors = [
            f"{name}: {part.get('message')}"
            for name, part in (("desktop", desktop), ("mobile", mobile))
            if part.get("status") != "success" and part.get("message")
        ]
        if errors:
            payload["message"] = "; ".join(errors)

    return json.dumps(payload, indent=2)
