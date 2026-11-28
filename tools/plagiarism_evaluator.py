"""
tools/plagiarism_evaluator.py

Plagiarism detection for Bid2Build using Dolos (https://dolos.ugent.be/).

Dolos must be compared across ALL eligible repositories in a batch —
not one at a time. This module:

1. Accepts a list of {"eval_id", "source_dir"} entries.
2. Excludes dependencies, virtual environments, generated artifacts, minified
   assets, and third-party template folders.
3. Groups comparable source files by language and writes an official Dolos
   `info.csv` manifest (`filename,label`) per language group.
4. Runs `dolos run --language <lang> --output-format csv --output-dir <dir> info.csv`.
5. Parses Dolos `pairs.csv` output with similarity and overlap evidence.
6. Applies copying flags ONLY when both:
   - Dolos completed cleanly for that submission, AND
   - an official event similarity threshold has been explicitly configured
     (via `threshold` argument or `BID2BUILD_PLAGIARISM_THRESHOLD` env var).

No threshold is ever invented or silently defaulted.
Unavailable Dolos or unconfigured thresholds never produce `flagged=False`.
Student code is never executed — Dolos performs static AST/token analysis.
"""

import csv
import logging
import math
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

# Official event threshold MUST be configured explicitly (argument, CLI flag,
# or environment variable). None means no official threshold is configured.
DEFAULT_SIMILARITY_THRESHOLD: float | None = None
ENV_THRESHOLD_VAR = "BID2BUILD_PLAGIARISM_THRESHOLD"

# File extensions Dolos supports per language
DOLOS_LANGUAGE_EXTENSIONS = {
    "python": [".py"],
    "javascript": [".js", ".jsx", ".mjs", ".cjs"],
    "typescript": [".ts", ".tsx"],
}

# Minimum source files per repo for inclusion in cross-team comparison
MIN_FILES_PER_REPO = 1

# Directories excluded relative to each repository root
SKIP_DIRS = {
    "node_modules",
    ".venv",
    "venv",
    "env",
    "site-packages",
    "__pycache__",
    ".git",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "out",
    "coverage",
    ".pytest_cache",
    "vendor",
    "template",
    "templates",
    "boilerplate",
    "starter",
}

IGNORED_FILE_SUFFIXES = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".chunk.js",
    ".d.ts",
    ".map",
)

IGNORED_FILENAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "composer.lock",
}


# ---------------------------------------------------------------------------
# Threshold helper
# ---------------------------------------------------------------------------

def resolve_threshold(threshold: float | None = None) -> float | None:
    """
    Resolve an explicitly configured similarity threshold in (0.0, 1.0].
    Returns None if no official event threshold is configured.
    """
    raw = threshold
    if raw is None:
        env_val = os.environ.get(ENV_THRESHOLD_VAR, "").strip()
        if env_val == "":
            return None
        try:
            raw = float(env_val)
        except ValueError as exc:
            raise ValueError(
                f"{ENV_THRESHOLD_VAR} must be a float in (0, 1], got {env_val!r}."
            ) from exc

    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"threshold must be a number in (0, 1], got {type(raw).__name__}.")
    val = float(raw)
    if not math.isfinite(val) or not (0.0 < val <= 1.0):
        raise ValueError(f"threshold must be in (0, 1], got {val}.")
    return val


# ---------------------------------------------------------------------------
# File collection
# ---------------------------------------------------------------------------

def _is_excluded(file_path: Path, repo_root: Path) -> bool:
    """Return True if file resides in an excluded directory or matches generated assets."""
    try:
        rel_parts = file_path.relative_to(repo_root).parts
    except ValueError:
        return True

    if any(part.lower() in SKIP_DIRS for part in rel_parts[:-1]):
        return True
    name_lower = file_path.name.lower()
    if name_lower in IGNORED_FILENAMES:
        return True
    if any(name_lower.endswith(suffix) for suffix in IGNORED_FILE_SUFFIXES):
        return True
    return False


def _collect_files_for_dolos(source_dir: Path, extensions: list[str]) -> list[Path]:
    """Return eligible student-written source files in a repository for a language."""
    ext_set = {e.lower() for e in extensions}
    files: list[Path] = []
    for f in sorted(source_dir.rglob("*")):
        if not f.is_file():
            continue
        if f.suffix.lower() not in ext_set:
            continue
        if _is_excluded(f, source_dir):
            continue
        files.append(f)
    return files


# ---------------------------------------------------------------------------
# Dolos CLI runner & parser
# ---------------------------------------------------------------------------

def _run_dolos(manifest_csv: Path, language: str, work_dir: Path) -> dict:
    """
    Run Dolos CLI using official CSV output format (`pairs.csv`).

    Returns:
      {"ok": True, "pairs": [...], "output_dir": str}
      or {"ok": False, "error": str}
    """
    dolos_bin = shutil.which("dolos")
    if not dolos_bin:
        return {"ok": False, "error": "Dolos executable not found in PATH."}

    output_dir = work_dir / f"dolos_output_{language}"
    output_dir.mkdir(parents=True, exist_ok=True)

    args = [
        "run",
        "--language", language,
        "--output-format", "csv",
        "--output-dir", str(output_dir),
        str(manifest_csv),
    ]
    if platform.system().lower() == "windows":
        cmd = ["cmd.exe", "/c", dolos_bin, *args]
    else:
        cmd = [dolos_bin, *args]

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=300,
            cwd=str(work_dir),
        )
        logger.info("Dolos (%s) exit code: %d", language, result.returncode)

        if result.returncode != 0:
            err_detail = (result.stderr or result.stdout or "").strip()[:500]
            return {
                "ok": False,
                "error": f"Dolos exited with code {result.returncode}: {err_detail}",
            }

        pairs_csv = output_dir / "pairs.csv"
        if not pairs_csv.is_file():
            matches = list(output_dir.rglob("pairs.csv"))
            pairs_csv = matches[0] if matches else None

        if not pairs_csv or not pairs_csv.is_file():
            return {
                "ok": False,
                "error": "Dolos completed without producing pairs.csv.",
            }

        with open(pairs_csv, "r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.DictReader(f)
            rows = list(reader)

        return {"ok": True, "pairs": rows, "output_dir": str(output_dir)}

    except subprocess.TimeoutExpired:
        logger.error("Dolos timed out for language %s.", language)
        return {"ok": False, "error": f"Dolos timed out after 300s ({language})."}
    except Exception as exc:
        logger.error("Dolos run failed (%s): %s", language, exc)
        return {"ok": False, "error": f"Dolos run failed ({language}): {exc}"}


def _resolve_eval_id(file_path_str: str, path_to_eval_id: dict[str, str], known_eval_ids: set[str]) -> str | None:
    """Resolve a Dolos leftFilePath/rightFilePath back to its submission eval_id."""
    if not file_path_str:
        return None
    normalized = file_path_str.replace("\\", "/").lstrip("./")
    if normalized in path_to_eval_id:
        return path_to_eval_id[normalized]

    # Try matching leading folder or suffix against registered manifest paths
    for rel_key, eid in path_to_eval_id.items():
        if normalized.endswith(rel_key) or rel_key.endswith(normalized):
            return eid

    first_part = Path(normalized).parts[0] if Path(normalized).parts else ""
    if first_part in known_eval_ids:
        return first_part
    return None


def _parse_pairs_rows(
    rows: list[dict],
    language: str,
    path_to_eval_id: dict[str, str],
    known_eval_ids: set[str],
) -> list[dict]:
    """
    Parse Dolos `pairs.csv` rows into normalized cross-team comparison evidence.
    Ignores intra-team pairs (same eval_id).
    """
    evidence: list[dict] = []
    for row in rows:
        left_raw = row.get("leftFilePath") or row.get("leftFile") or ""
        right_raw = row.get("rightFilePath") or row.get("rightFile") or ""
        left_eid = _resolve_eval_id(left_raw, path_to_eval_id, known_eval_ids)
        right_eid = _resolve_eval_id(right_raw, path_to_eval_id, known_eval_ids)

        if not left_eid or not right_eid or left_eid == right_eid:
            continue

        try:
            similarity = float(row.get("similarity", 0.0))
        except (TypeError, ValueError):
            continue

        def _opt_int(val):
            try:
                return int(float(val)) if val not in (None, "") else None
            except (TypeError, ValueError):
                return None

        evidence.append({
            "language": language,
            "left_team": left_eid,
            "right_team": right_eid,
            "left_file": left_raw.replace("\\", "/"),
            "right_file": right_raw.replace("\\", "/"),
            "similarity": round(similarity, 4),
            "total_overlap": _opt_int(row.get("totalOverlap")),
            "longest_fragment": _opt_int(row.get("longestFragment")),
        })

    evidence.sort(key=lambda item: item["similarity"], reverse=True)
    return evidence


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def run_plagiarism_check(
    submissions: list[dict],
    threshold: float | None = DEFAULT_SIMILARITY_THRESHOLD,
) -> dict:
    """
    Run Dolos cross-team similarity analysis across all eligible repositories.

    Args:
        submissions: List of dicts, each with:
            - "eval_id":    str (e.g. "TEAM001_lost_and_found")
            - "source_dir": str (path to repository root)
        threshold: Optional similarity threshold in (0, 1]. If None (and
            `BID2BUILD_PLAGIARISM_THRESHOLD` is unset), no threshold is invented
            and no automated penalty flag is applied.
    """
    try:
        configured_threshold = resolve_threshold(threshold)
    except ValueError as exc:
        return {
            "status": "failed",
            "tool": "dolos",
            "threshold": None,
            "threshold_configured": False,
            "flags": {},
            "pairs": [],
            "flagged_pairs": [],
            "flagged_teams": [],
            "error": str(exc),
        }

    dolos_bin = shutil.which("dolos")
    if not dolos_bin:
        logger.warning("Dolos not found in PATH. Plagiarism check unavailable.")
        return {
            "status": "unavailable",
            "tool": "dolos",
            "threshold": configured_threshold,
            "threshold_configured": configured_threshold is not None,
            "flags": {},
            "pairs": [],
            "flagged_pairs": [],
            "flagged_teams": [],
            "unavailable_reason": (
                "Dolos executable not found in PATH. On Windows, @dodona/dolos requires "
                "Visual Studio Build Tools ('Desktop development with C++') to compile "
                "@dodona/dolos-parsers, or run via Docker (ghcr.io/dodona-edu/dolos-cli). "
                "Plagiarism check did not run; no copy penalty applied."
            ),
        }

    eligible: list[dict] = []
    for sub in submissions:
        src = Path(sub.get("source_dir", ""))
        if not src.is_dir():
            logger.warning("Source dir not found for %s: %s", sub.get("eval_id"), src)
            continue
        eligible.append(sub)

    if len(eligible) < 2:
        return {
            "status": "unavailable",
            "tool": "dolos",
            "threshold": configured_threshold,
            "threshold_configured": configured_threshold is not None,
            "flags": {},
            "pairs": [],
            "flagged_pairs": [],
            "flagged_teams": [],
            "unavailable_reason": f"Need at least 2 eligible repositories; found {len(eligible)}.",
        }

    all_pairs: list[dict] = []
    compared_eval_ids: set[str] = set()
    run_errors: list[str] = []
    any_language_ran = False

    with tempfile.TemporaryDirectory(prefix="bid2build_dolos_") as tmp:
        tmp_path = Path(tmp)

        for language, extensions in DOLOS_LANGUAGE_EXTENSIONS.items():
            lang_subs: list[tuple[str, Path, list[Path]]] = []
            for sub in eligible:
                eid = sub["eval_id"]
                src = Path(sub["source_dir"])
                files = _collect_files_for_dolos(src, extensions)
                if len(files) >= MIN_FILES_PER_REPO:
                    lang_subs.append((eid, src, files))

            # Cross-team comparison requires >= 2 distinct teams sharing a language
            if len(lang_subs) < 2:
                continue

            lang_dir = tmp_path / language
            lang_dir.mkdir(parents=True, exist_ok=True)
            manifest_rows: list[dict] = []
            path_to_eval_id: dict[str, str] = {}
            known_eids: set[str] = set()

            for eid, src, files in lang_subs:
                known_eids.add(eid)
                team_dir = lang_dir / eid
                for src_file in files:
                    rel_src = src_file.relative_to(src)
                    dest = team_dir / rel_src
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        dest.write_bytes(src_file.read_bytes())
                        rel_manifest = f"{eid}/{rel_src.as_posix()}"
                        manifest_rows.append({"filename": rel_manifest, "label": eid})
                        path_to_eval_id[rel_manifest] = eid
                    except OSError:
                        continue

            if len(path_to_eval_id) < 2:
                continue

            manifest_csv = lang_dir / "info.csv"
            with open(manifest_csv, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=["filename", "label"])
                writer.writeheader()
                writer.writerows(manifest_rows)

            dolos_out = _run_dolos(manifest_csv, language, lang_dir)
            if not dolos_out.get("ok"):
                run_errors.append(dolos_out.get("error", f"Unknown Dolos error ({language})"))
                continue

            any_language_ran = True
            compared_eval_ids.update(known_eids)
            parsed = _parse_pairs_rows(
                dolos_out.get("pairs", []),
                language=language,
                path_to_eval_id=path_to_eval_id,
                known_eval_ids=known_eids,
            )
            all_pairs.extend(parsed)

    if not any_language_ran:
        reason = (
            "; ".join(run_errors)
            if run_errors
            else "No language group had at least 2 repositories with eligible source files."
        )
        return {
            "status": "unavailable",
            "tool": "dolos",
            "threshold": configured_threshold,
            "threshold_configured": configured_threshold is not None,
            "flags": {},
            "pairs": [],
            "flagged_pairs": [],
            "flagged_teams": [],
            "unavailable_reason": reason,
        }

    all_pairs.sort(key=lambda item: item["similarity"], reverse=True)

    if configured_threshold is None:
        return {
            "status": "success",
            "tool": "dolos",
            "threshold": None,
            "threshold_configured": False,
            "threshold_notice": (
                "No official event plagiarism threshold is configured. "
                "Cross-team similarity pairs were measured, and no automatic "
                "copying flag or penalty was applied."
            ),
            "flags": {},
            "eligible_count": len(eligible),
            "compared_teams": sorted(compared_eval_ids),
            "pairs": all_pairs,
            "flagged_pairs": [],
            "flagged_teams": [],
            "warnings": run_errors,
        }

    flags: dict[str, bool] = {eid: False for eid in compared_eval_ids}
    flagged_pairs: list[dict] = []
    for pair in all_pairs:
        if pair["similarity"] >= configured_threshold:
            flags[pair["left_team"]] = True
            flags[pair["right_team"]] = True
            flagged_pairs.append(pair)

    flagged_teams = sorted(eid for eid, flagged in flags.items() if flagged)

    return {
        "status": "success",
        "tool": "dolos",
        "threshold": configured_threshold,
        "threshold_configured": True,
        "flags": flags,
        "eligible_count": len(eligible),
        "compared_teams": sorted(compared_eval_ids),
        "pairs": all_pairs,
        "flagged_pairs": flagged_pairs,
        "flagged_teams": flagged_teams,
        "warnings": run_errors,
    }
