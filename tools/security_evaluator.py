"""
tools/security_evaluator.py

Security analysis for Bid2Build student project repositories.

Checks for:
- Hardcoded API keys and secrets (regex-based scan)
- Dangerous code patterns (eval, exec, os.system, etc.)
- Exposed .env files committed to the repo
- Sensitive file patterns (.pem, .key, id_rsa, etc.)

Returns a security score component (0-40) used by score_code_readme().

IMPORTANT:
- Student code is NEVER executed.
- If external tools (Gitleaks, Semgrep) are unavailable, falls back to
  built-in regex scanning and reports which tools are unavailable.
- Never fabricates results; always reports "unavailable" with a reason
  when a check cannot be completed.
"""

import logging
import re
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Regex patterns for common secrets
# ---------------------------------------------------------------------------

SECRET_PATTERNS = [
    # Generic high-entropy assignments
    (re.compile(r'(?i)(api[_-]?key|secret[_-]?key|access[_-]?key)\s*[=:]\s*["\']([A-Za-z0-9/+_\-]{20,})["\']'), "generic_api_key"),
    # AWS access key IDs
    (re.compile(r'(?<![A-Z0-9])AKIA[0-9A-Z]{16}(?![A-Z0-9])'), "aws_access_key_id"),
    # AWS secret access key
    (re.compile(r'(?i)aws[_-]?secret[_-]?access[_-]?key\s*[=:]\s*["\']([A-Za-z0-9/+]{40})["\']'), "aws_secret_key"),
    # GitHub personal access tokens
    (re.compile(r'ghp_[A-Za-z0-9]{36}'), "github_pat"),
    # Google API keys
    (re.compile(r'AIza[0-9A-Za-z_\-]{35}'), "google_api_key"),
    # Stripe live secret keys
    (re.compile(r'sk_live_[0-9a-zA-Z]{24,}'), "stripe_live_secret"),
    # Private key headers
    (re.compile(r'-----BEGIN (?:RSA |EC )?PRIVATE KEY-----'), "private_key_header"),
    # Generic password in code
    (re.compile(r'(?i)password\s*[=:]\s*["\'](?!.*your)[A-Za-z0-9!@#$%^&*]{6,}["\']'), "hardcoded_password"),
]

DANGEROUS_CODE_PATTERNS = [
    (re.compile(r'\beval\s*\('), "eval_usage"),
    (re.compile(r'\bexec\s*\('), "exec_usage"),
    (re.compile(r'\bos\.system\s*\('), "os_system_usage"),
    (re.compile(r'\bsubprocess\.run\s*\(.*shell\s*=\s*True'), "subprocess_shell_true"),
    (re.compile(r'__import__\s*\('), "dynamic_import"),
    (re.compile(r'pickle\.loads?\s*\('), "pickle_load"),
]

SENSITIVE_FILE_PATTERNS = [
    "*.pem", "*.key", "*.pfx", "*.p12", "id_rsa", "id_dsa", "id_ecdsa",
    ".env", "*.secret", "credentials.json", "service-account*.json",
]

# Source file extensions to scan for secrets and dangerous patterns
SOURCE_EXTENSIONS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".php", ".rb", ".java",
    ".go", ".cs", ".cpp", ".c", ".sh", ".bash", ".env", ".yaml", ".yml", ".toml",
}

# Files / directories to skip
SKIP_DIRS = {
    "node_modules", ".venv", "venv", "__pycache__", ".git",
    "dist", "build", ".next", ".nuxt",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _collect_source_files(repo_dir: Path) -> list[Path]:
    files = []
    for path in repo_dir.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file() and path.suffix.lower() in SOURCE_EXTENSIONS:
            files.append(path)
    return files


def _scan_secrets(repo_dir: Path) -> list[dict]:
    """Regex-based secret scan across all source files."""
    findings = []
    for file_path in _collect_source_files(repo_dir):
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for pattern, label in SECRET_PATTERNS:
            for match in pattern.finditer(text):
                line_num = text[:match.start()].count("\n") + 1
                findings.append({
                    "type": "secret",
                    "label": label,
                    "file": str(file_path.relative_to(repo_dir)),
                    "line": line_num,
                })

    return findings


def _scan_dangerous_patterns(repo_dir: Path) -> list[dict]:
    """Scan source files for dangerous function calls."""
    findings = []
    for file_path in _collect_source_files(repo_dir):
        if file_path.suffix.lower() not in {".py", ".js", ".ts", ".jsx", ".tsx", ".php"}:
            continue
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        for pattern, label in DANGEROUS_CODE_PATTERNS:
            for match in pattern.finditer(text):
                line_num = text[:match.start()].count("\n") + 1
                findings.append({
                    "type": "dangerous_pattern",
                    "label": label,
                    "file": str(file_path.relative_to(repo_dir)),
                    "line": line_num,
                })

    return findings


def _scan_sensitive_files(repo_dir: Path) -> list[dict]:
    """Find sensitive files that should not be committed."""
    findings = []
    for pattern in SENSITIVE_FILE_PATTERNS:
        for file_path in repo_dir.rglob(pattern):
            if any(part in SKIP_DIRS for part in file_path.parts):
                continue
            findings.append({
                "type": "sensitive_file",
                "file": str(file_path.relative_to(repo_dir)),
            })
    return findings


def _try_gitleaks(repo_dir: Path) -> dict | None:
    """
    Attempt to run Gitleaks if installed. Returns parsed result or None.
    Never raises — if Gitleaks is unavailable, returns None.
    """
    if not shutil.which("gitleaks"):
        return None

    try:
        cmd = [
            "gitleaks", "detect",
            "--source", str(repo_dir),
            "--no-git",
            "--exit-code", "0",
            "--report-format", "json",
            "--report-path", "-",
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=60
        )
        findings = json.loads(result.stdout) if result.stdout.strip() else []
        return {
            "tool": "gitleaks",
            "findings_count": len(findings),
            "findings": [
                {
                    "rule": f.get("RuleID"),
                    "file": f.get("File"),
                    "line": f.get("StartLine"),
                }
                for f in findings[:20]
            ],
        }
    except Exception as exc:
        logger.warning("Gitleaks run failed: %s", exc)
        return None


def _try_semgrep(repo_dir: Path) -> dict | None:
    """
    Attempt to run Semgrep if installed. Returns parsed result or None.
    """
    if not shutil.which("semgrep"):
        return None

    try:
        cmd = [
            "semgrep", "--config", "auto",
            "--json",
            "--quiet",
            str(repo_dir),
        ]
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=120
        )
        parsed = json.loads(result.stdout) if result.stdout.strip() else {}
        results = parsed.get("results", [])
        return {
            "tool": "semgrep",
            "findings_count": len(results),
            "findings": [
                {
                    "rule": r.get("check_id"),
                    "file": r.get("path"),
                    "line": r.get("start", {}).get("line"),
                    "severity": r.get("extra", {}).get("severity"),
                }
                for r in results[:20]
            ],
        }
    except Exception as exc:
        logger.warning("Semgrep run failed: %s", exc)
        return None


import json  # noqa: E402  (placed here to avoid circular at module load)


# ---------------------------------------------------------------------------
# Score mapping
# ---------------------------------------------------------------------------

def _compute_security_score(secrets: list, dangerous: list, sensitive_files: list) -> float:
    """
    Map security findings to a score out of 40.

    Scoring logic (40 = clean):
    - Each secret finding:        -12 points
    - Each dangerous pattern:     -4  points
    - Each sensitive file found:  -8  points
    - Minimum score: 0
    """
    deductions = (
        len(secrets)         * 12 +
        len(dangerous)       * 4  +
        len(sensitive_files) * 8
    )
    return max(0.0, 40.0 - deductions)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def evaluate_security(repo_dir: str | Path) -> dict:
    """
    Evaluate the security posture of a downloaded repository.

    Args:
        repo_dir: Path to the root of the downloaded source code.

    Returns a dict suitable for use with score_code_readme():
    {
        "status": "success" | "unavailable" | "failed",
        "security_score_40": float,     # 0-40 for score_code_readme()
        "tools_used": [...],
        "findings": {
            "secrets": [...],
            "dangerous_patterns": [...],
            "sensitive_files": [...],
        },
        "external_tools": {
            "gitleaks": {...} | None,
            "semgrep": {...} | None,
        },
        "error": "..."                  # only on "failed"
    }
    """
    repo_path = Path(repo_dir)
    if not repo_dir or not repo_path.is_dir():
        return {
            "status": "unavailable",
            "security_status": "unavailable",
            "reason": f"Repository directory not found: {repo_dir}",
            "security_score_40": None,
        }

    tools_used = ["regex_scan"]
    findings = {}
    external_tools = {}

    try:
        secrets = _scan_secrets(repo_path)
        dangerous = _scan_dangerous_patterns(repo_path)
        sensitive_files = _scan_sensitive_files(repo_path)

        findings = {
            "secrets": secrets,
            "dangerous_patterns": dangerous,
            "sensitive_files": sensitive_files,
        }

        # Attempt external tools (optional)
        gitleaks_result = _try_gitleaks(repo_path)
        semgrep_result  = _try_semgrep(repo_path)

        external_tools["gitleaks"] = gitleaks_result
        external_tools["semgrep"]  = semgrep_result

        if gitleaks_result:
            tools_used.append("gitleaks")
        if semgrep_result:
            tools_used.append("semgrep")

        security_score = _compute_security_score(secrets, dangerous, sensitive_files)

        return {
            "status": "success",
            "security_status": "success",
            "security_score_40": round(security_score, 2),
            "tools_used": tools_used,
            "findings": findings,
            "external_tools": external_tools,
            "summary": {
                "secrets_found": len(secrets),
                "dangerous_patterns_found": len(dangerous),
                "sensitive_files_found": len(sensitive_files),
            },
        }

    except Exception as exc:
        logger.error("Security evaluation failed: %s", exc)
        return {
            "status": "failed",
            "security_status": "failed",
            "error": str(exc),
            "security_score_40": None,
        }
