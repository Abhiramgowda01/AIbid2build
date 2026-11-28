import json

from tools.repository_downloader import download_github_repository
from tools.source_analyzer import analyze_source_structure
from tools.code_inspector import inspect_source_code
from tools.readme_evaluator import evaluate_readme


def analyze_github_submission(repo_url: str) -> str:
    """
    Download a public GitHub repository and inspect its source files.
    """

    # Step 1: Download the repository
    download_result = download_github_repository(repo_url)

    # Step 2: Check whether download succeeded
    if download_result.startswith("Error") or \
       download_result.startswith("GitHub") or \
       download_result.startswith("Download failed"):
        return json.dumps({
            "status": "failed",
            "stage": "download",
            "message": download_result
        }, indent=2)

    # Step 3: Analyze the downloaded source code
    analysis_result = analyze_source_structure(download_result)
    code_result = inspect_source_code(download_result)
    readme_result = evaluate_readme(download_result)

    try:
        analysis_data = json.loads(analysis_result)
    except json.JSONDecodeError:
        return json.dumps({
            "status": "failed",
            "stage": "analysis",
            "message": analysis_result
        }, indent=2)

    try:
        readme_data = json.loads(readme_result)
    except json.JSONDecodeError:
        readme_data = {"status": "error", "message": readme_result}

    # Step 4: Return combined results
    return json.dumps({
        "status": "success",
        "repository_url": repo_url,
        "local_path": download_result,
        "source_analysis": analysis_data,
        "code_inspection": json.loads(code_result),
        "readme_evaluation": readme_data
    }, indent=2)
