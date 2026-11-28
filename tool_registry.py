import json
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

from tools.github_analyzer import inspect_github_repository
from tools.source_analyzer import analyze_source_structure
from tools.repository_downloader import download_github_repository
from tools.submission_analyzer import analyze_github_submission
from tools.code_inspector import inspect_source_code
from tools.topic_evaluator import (
    evaluate_topic_features,
    load_topic_config
)
from tools.ui_evaluator import evaluate_ui
from tools.lighthouse_evaluator import run_lighthouse
from tools.visual_evaluator import evaluate_visual_design
from tools.website_evaluator import evaluate_website
from tools.unified_evaluator import run_unified_evaluation


WORKSPACE = (
    Path(__file__).parent
    / "workspace"
    / "demo_submission"
).resolve()


def list_submission_files() -> str:
    """List files in the local demo submission."""

    files = []

    for path in WORKSPACE.rglob("*"):
        if path.is_file():
            files.append(str(path.relative_to(WORKSPACE)))

        if len(files) >= 100:
            break

    return "\n".join(files) if files else "No files found."


def read_submission_readme() -> str:
    """Read the local demo submission README."""

    readme = WORKSPACE / "README.md"

    if not readme.is_file():
        return "README.md not found."

    return readme.read_text(
        encoding="utf-8",
        errors="replace"
    )[:12000]


def evaluate_topic_features_tool(
    url: str,
    config_path: str,
    max_marks: int
) -> str:
    """
    Evaluate a submitted website against predefined topic-specific features.

    Args:
        url: Website URL to evaluate.
        config_path: Topic configuration JSON path inside topic_configs.
        max_marks: Maximum available marks (10 or 15).

    Returns:
        JSON report containing feature results and topic score.

    Development restriction:
        Only localhost URLs are allowed until isolated browser
        infrastructure is implemented.
    """

    try:
        # Validate URL
        parsed = urlparse(url)

        if (
            parsed.scheme not in ("http", "https")
            or parsed.hostname not in ("127.0.0.1", "localhost")
            or parsed.username is not None
            or parsed.password is not None
        ):
            return json.dumps({
                "status": "error",
                "message": "Only localhost URLs are allowed during development."
            }, indent=2)

        # Validate configuration path
        project_root = Path(__file__).resolve().parent
        config_root = (project_root / "topic_configs").resolve()
        config_file = (project_root / config_path).resolve()

        if not config_file.is_relative_to(config_root):
            return json.dumps({
                "status": "error",
                "message": "Configuration must be inside topic_configs."
            }, indent=2)

        # Load topic configuration
        config = load_topic_config(str(config_file))

        # Launch browser and evaluate website
        with sync_playwright() as playwright:

            browser = playwright.chromium.launch(headless=True)

            try:
                page = browser.new_page()

                page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=30000
                )

                result = evaluate_topic_features(
                    page,
                    config,
                    max_marks
                )

                return result

            finally:
                browser.close()

    except Exception as error:

        return json.dumps({
            "status": "error",
            "message": str(error)
        }, indent=2)


def evaluate_ui_tool(url: str) -> str:
    """
    Evaluate the design and UI quality of a submitted website.

    Checks five dimensions: typography, color contrast, responsive design,
    navigation usability, and visual consistency.

    Args:
        url: Website URL to evaluate (localhost only during development).

    Returns:
        JSON report with per-dimension evidence and pass/fail results.

    Development restriction:
        Only localhost URLs are allowed until isolated browser
        infrastructure is implemented.
    """

    try:
        parsed = urlparse(url)

        if (
            parsed.scheme not in ("http", "https")
            or parsed.hostname not in ("127.0.0.1", "localhost")
            or parsed.username is not None
            or parsed.password is not None
        ):
            return json.dumps({
                "status": "error",
                "message": "Only localhost URLs are allowed during development."
            }, indent=2)

        with sync_playwright() as playwright:

            browser = playwright.chromium.launch(headless=True)

            try:
                page = browser.new_page()
                page.set_viewport_size({"width": 1366, "height": 768})
                page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=30000
                )
                return evaluate_ui(page)

            finally:
                browser.close()

    except Exception as error:

        return json.dumps({
            "status": "error",
            "message": str(error)
        }, indent=2)


def evaluate_visual_design_tool(
    desktop_screenshot: str,
    mobile_screenshot: str
) -> str:
    """
    Evaluate website visual design using desktop and mobile screenshots.

    Args:
        desktop_screenshot: Path to the desktop screenshot.
        mobile_screenshot: Path to the mobile screenshot.

    Returns:
        JSON report containing five visual design scores.
    """

    try:
        project_root = Path(__file__).resolve().parent
        screenshot_root = (project_root / "reports" / "screenshots").resolve()

        desktop_path = Path(desktop_screenshot).resolve()
        mobile_path = Path(mobile_screenshot).resolve()

        # Only allow screenshots inside the project's screenshot folder.
        if not desktop_path.is_relative_to(screenshot_root):
            raise ValueError("Desktop screenshot must be inside reports/screenshots.")

        if not mobile_path.is_relative_to(screenshot_root):
            raise ValueError("Mobile screenshot must be inside reports/screenshots.")

        result = evaluate_visual_design(
            str(desktop_path),
            str(mobile_path)
        )

        return json.dumps(result, indent=2)

    except Exception as error:
        return json.dumps({
            "status": "error",
            "message": str(error)
        }, indent=2)


def run_unified_evaluation_tool(url: str) -> str:
    """
    Run the complete website evaluation pipeline.

    Evaluates:
    1. Desktop and mobile website behavior.
    2. Browser-based UI quality.
    3. Lighthouse performance, accessibility, SEO and best practices.
    4. AI visual design using desktop and mobile screenshots.

    Args:
        url: Localhost website URL to evaluate.

    Returns:
        Combined JSON evaluation report.

    Development restriction:
        Only localhost URLs are allowed.
    """

    try:
        parsed = urlparse(url)

        if (
            parsed.scheme not in ("http", "https")
            or parsed.hostname not in ("127.0.0.1", "localhost")
            or parsed.username is not None
            or parsed.password is not None
        ):
            return json.dumps({
                "status": "error",
                "message": "Only localhost URLs are allowed during development."
            }, indent=2)

        result = run_unified_evaluation(
            url=url,
            website_runner=evaluate_website,
            ui_runner=evaluate_ui_tool,
            lighthouse_runner=run_lighthouse,
            visual_runner=evaluate_visual_design_tool
        )

        return json.dumps(result, indent=2)

    except Exception as error:

        return json.dumps({
            "status": "error",
            "message": str(error)
        }, indent=2)


AVAILABLE_TOOLS = [
    list_submission_files,
    read_submission_readme,
    inspect_github_repository,
    analyze_source_structure,
    download_github_repository,
    analyze_github_submission,
    inspect_source_code,
    evaluate_topic_features_tool,
    evaluate_ui_tool,
    run_lighthouse,
    evaluate_visual_design_tool,
    run_unified_evaluation_tool
]


TOOL_MAP = {
    "list_submission_files": list_submission_files,
    "read_submission_readme": read_submission_readme,
    "inspect_github_repository": inspect_github_repository,
    "analyze_source_structure": analyze_source_structure,
    "download_github_repository": download_github_repository,
    "analyze_github_submission": analyze_github_submission,
    "inspect_source_code": inspect_source_code,
    "evaluate_topic_features_tool": evaluate_topic_features_tool,
    "evaluate_ui_tool": evaluate_ui_tool,
    "run_lighthouse": run_lighthouse,
    "evaluate_visual_design_tool": evaluate_visual_design_tool,
    "run_unified_evaluation_tool": run_unified_evaluation_tool
}
