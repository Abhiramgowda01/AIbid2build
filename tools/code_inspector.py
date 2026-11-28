import json
from pathlib import Path


SOURCE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx",
    ".html", ".css", ".java", ".c", ".cpp",
    ".h", ".hpp", ".php", ".go", ".rs",
    ".sql", ".vue", ".svelte"
}

IGNORED_DIRECTORIES = {
    ".git", ".venv", "venv", "__pycache__",
    "node_modules", "dist", "build",
    ".next", "coverage"
}

MAX_FILES = 20
MAX_FILE_SIZE = 100_000
MAX_TOTAL_CHARS = 50_000


def inspect_source_code(repo_path: str) -> str:
    """
    Read selected source files without executing student code.
    """

    root = Path(repo_path).resolve()

    if not root.exists() or not root.is_dir():
        return json.dumps({
            "status": "error",
            "message": "Repository folder does not exist."
        }, indent=2)

    results = {
        "status": "success",
        "project_path": str(root),
        "files_inspected": [],
        "files_skipped": [],
        "total_files_inspected": 0,
        "source_code": [],
        "errors": []
    }

    total_chars = 0

    for file_path in sorted(root.rglob("*")):

        if not file_path.is_file():
            continue

        # Skip generated, dependency and version-control folders
        if any(part in IGNORED_DIRECTORIES for part in file_path.parts):
            continue

        if file_path.suffix.lower() not in SOURCE_EXTENSIONS:
            continue

        if len(results["files_inspected"]) >= MAX_FILES:
            results["files_skipped"].append(
                "Maximum file inspection limit reached."
            )
            break

        try:
            resolved_path = file_path.resolve()

            # Do not follow files outside the repository
            if not resolved_path.is_relative_to(root):
                results["files_skipped"].append(
                    str(file_path.relative_to(root))
                )
                continue

            if file_path.stat().st_size > MAX_FILE_SIZE:
                results["files_skipped"].append(
                    str(file_path.relative_to(root))
                )
                continue

            content = file_path.read_text(
                encoding="utf-8",
                errors="replace"
            )

            remaining = MAX_TOTAL_CHARS - total_chars

            if remaining <= 0:
                results["files_skipped"].append(
                    "Maximum total source text limit reached."
                )
                break

            truncated = len(content) > remaining
            content = content[:remaining]

            relative_path = str(file_path.relative_to(root))

            results["files_inspected"].append(relative_path)

            results["source_code"].append({
                "file": relative_path,
                "content": content,
                "truncated": truncated
            })

            total_chars += len(content)

            if truncated:
                results["files_skipped"].append(
                    "Remaining source text truncated at total limit."
                )
                break

        except OSError as error:
            results["errors"].append(
                f"{file_path.name}: {error}"
            )

    results["total_files_inspected"] = len(
        results["files_inspected"]
    )

    results["total_characters_read"] = total_chars

    return json.dumps(results, indent=2)
