"""
tools/submission_loader.py

Loads and validates hackathon submissions from a CSV file.

Expected columns:
    team_id, level, problem_id, repo_url, site_url,
    submitted_at, unspent_points
"""

import csv
import re
from datetime import datetime, timezone
from pathlib import Path


REQUIRED_COLUMNS = {
    "team_id",
    "level",
    "problem_id",
    "repo_url",
    "site_url",
    "submitted_at",
    "unspent_points",
}

VALID_LEVELS = {"easy", "hard"}

GITHUB_REPO_PATTERN = re.compile(
    r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/?$"
)

TEAM_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
PROBLEM_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


def _validate_row(row: dict, row_number: int) -> list[str]:
    """Validate a single CSV row. Returns a list of error messages."""

    errors = []

    # team_id
    team_id = row.get("team_id", "").strip()
    if not team_id:
        errors.append(f"Row {row_number}: team_id is missing.")
    elif not TEAM_ID_PATTERN.match(team_id):
        errors.append(
            f"Row {row_number}: team_id '{team_id}' contains invalid characters."
        )

    # level
    level = row.get("level", "").strip().lower()
    if level not in VALID_LEVELS:
        errors.append(
            f"Row {row_number}: level '{level}' must be 'easy' or 'hard'."
        )

    # problem_id
    problem_id = row.get("problem_id", "").strip()
    if not problem_id:
        errors.append(f"Row {row_number}: problem_id is missing.")
    elif not PROBLEM_ID_PATTERN.match(problem_id):
        errors.append(
            f"Row {row_number}: problem_id '{problem_id}' contains invalid characters."
        )

    # repo_url — accept public GitHub URL or an existing local directory path
    repo_url = row.get("repo_url", "").strip()
    if not repo_url:
        errors.append(f"Row {row_number}: repo_url is missing.")
    elif not GITHUB_REPO_PATTERN.match(repo_url) and not Path(repo_url).is_dir():
        errors.append(
            f"Row {row_number}: repo_url '{repo_url}' "
            "must be a valid public GitHub repository URL."
        )

    # site_url — allow http or https, non-empty hostname, no credentials
    site_url = row.get("site_url", "").strip()
    if not site_url:
        errors.append(f"Row {row_number}: site_url is missing.")
    else:
        from urllib.parse import urlparse
        try:
            parsed = urlparse(site_url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise ValueError("Invalid scheme or hostname.")
            if parsed.username or parsed.password:
                raise ValueError("URL must not contain credentials.")
        except ValueError as exc:
            errors.append(f"Row {row_number}: site_url '{site_url}' is invalid: {exc}")

    # submitted_at — accept ISO 8601 with or without timezone
    submitted_at = row.get("submitted_at", "").strip()
    if not submitted_at:
        errors.append(f"Row {row_number}: submitted_at is missing.")
    else:
        for fmt in (
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
        ):
            try:
                datetime.strptime(submitted_at, fmt)
                break
            except ValueError:
                continue
        else:
            errors.append(
                f"Row {row_number}: submitted_at '{submitted_at}' "
                "is not a recognisable ISO 8601 datetime."
            )

    # unspent_points — non-negative integer
    raw_points = row.get("unspent_points", "").strip()
    if raw_points == "":
        errors.append(f"Row {row_number}: unspent_points is missing.")
    else:
        try:
            points = int(raw_points)
            if points < 0:
                raise ValueError("Negative value.")
            if str(points) != raw_points:
                # catches floats like "5.5" parsed by int()
                raise ValueError("Must be an integer, not a decimal.")
        except ValueError as exc:
            errors.append(
                f"Row {row_number}: unspent_points '{raw_points}' "
                f"must be a non-negative integer: {exc}"
            )

    return errors


def load_submissions(csv_path: str) -> dict:
    """
    Load and validate a submissions CSV file.

    Returns:
        {
            "valid": [ {...submission dict...}, ... ],
            "invalid": [ {"row": N, "data": {...}, "errors": [...]}, ... ],
            "errors": [ "file-level error messages" ],
            "total_rows": N,
        }
    """

    result = {
        "valid": [],
        "invalid": [],
        "errors": [],
        "total_rows": 0,
    }

    path = Path(csv_path)
    if not path.is_file():
        result["errors"].append(f"File not found: {csv_path}")
        return result

    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)

            if reader.fieldnames is None:
                result["errors"].append("CSV file is empty or missing a header row.")
                return result

            actual_columns = {c.strip().lower() for c in reader.fieldnames}
            missing_columns = REQUIRED_COLUMNS - actual_columns

            if missing_columns:
                result["errors"].append(
                    f"CSV is missing required columns: {sorted(missing_columns)}"
                )
                return result

            # Normalise column names in-place for downstream code
            rows = []
            for raw_row in reader:
                rows.append({k.strip().lower(): v for k, v in raw_row.items()})

    except (OSError, csv.Error) as exc:
        result["errors"].append(f"Could not read CSV: {exc}")
        return result

    result["total_rows"] = len(rows)

    # Track duplicates: (team_id, problem_id) → first row number
    seen_keys: dict[tuple, int] = {}

    for row_number, row in enumerate(rows, start=2):  # row 1 = header
        row_errors = _validate_row(row, row_number)

        team_id = row.get("team_id", "").strip()
        problem_id = row.get("problem_id", "").strip()
        key = (team_id.lower(), problem_id.lower())

        if not row_errors and key in seen_keys:
            row_errors.append(
                f"Row {row_number}: Duplicate submission — "
                f"team '{team_id}' already has an entry for problem '{problem_id}' "
                f"at row {seen_keys[key]}."
            )

        if row_errors:
            result["invalid"].append({
                "row": row_number,
                "data": row,
                "errors": row_errors,
            })
        else:
            seen_keys[key] = row_number
            result["valid"].append({
                "team_id":       team_id,
                "level":         row["level"].strip().lower(),
                "problem_id":    problem_id,
                "repo_url":      row["repo_url"].strip().rstrip("/"),
                "site_url":      row["site_url"].strip(),
                "submitted_at":  row["submitted_at"].strip(),
                "unspent_points": int(row["unspent_points"].strip()),
            })

    return result
