"""
tools/report_generator.py

Generates per-team HTML and JSON evaluation reports for Bid2Build.

Each report covers:
- Submission metadata (team_id, problem_id, level, repo_url, site_url, submitted_at)
- Per-stage results (repo analysis, website, UI, Lighthouse, topic, visual, AI judge,
  security, plagiarism)
- Official scores broken down by category
- Distinguishes: success / failed / not_tested / unavailable / partial

Output:
  reports/teams/<eval_id>_report.json
  reports/teams/<eval_id>_report.html
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Status badge styling
# ---------------------------------------------------------------------------

STATUS_BADGE = {
    "success":     ("✅", "#2d6a2d", "#e6f4e6"),
    "partial":     ("⚠️", "#7a5c00", "#fdf8e1"),
    "failed":      ("❌", "#8b0000", "#fce8e8"),
    "unavailable": ("⬜", "#555555", "#f0f0f0"),
    "skipped":     ("⏭️",  "#555555", "#f0f0f0"),
    "incomplete":  ("🔶", "#7a4000", "#fff4e0"),
    "not_tested":  ("⬜", "#555555", "#f0f0f0"),
    "running":     ("🔄", "#00447a", "#e6f0fb"),
    "error":       ("💥", "#8b0000", "#fce8e8"),
}


def _badge(status: str) -> str:
    icon, fg, bg = STATUS_BADGE.get(status, ("❓", "#333", "#eee"))
    return (
        f'<span style="background:{bg};color:{fg};padding:2px 8px;'
        f'border-radius:4px;font-weight:bold;font-size:0.85em;">'
        f'{icon} {status.upper()}</span>'
    )


# ---------------------------------------------------------------------------
# Score extraction helpers
# ---------------------------------------------------------------------------

def _get_stage(stages: dict, name: str) -> dict:
    """Return the stage dict or a not_tested placeholder."""
    stage = stages.get(name, {})
    if not stage:
        return {"status": "not_tested"}
    return stage


def _safe_scores(eval_data: dict) -> dict | None:
    """Extract the scores dict from an evaluation state, or None."""
    return eval_data.get("scores")


# ---------------------------------------------------------------------------
# JSON report builder
# ---------------------------------------------------------------------------

def build_json_report(eval_state: dict) -> dict:
    """
    Build the structured JSON report from an evaluation state dict
    (as produced by batch_runner._evaluate_submission).
    """
    submission = eval_state.get("submission", {})
    stages     = eval_state.get("stages", {})
    scores     = eval_state.get("scores")  # populated by scoring engine

    report = {
        "report_version": "1.0",
        "generated_at":   datetime.now(timezone.utc).isoformat(),
        "eval_id":        eval_state.get("eval_id"),
        "overall_status": eval_state.get("overall_status", "unknown"),
        "submission": {
            "team_id":      submission.get("team_id"),
            "problem_id":   submission.get("problem_id"),
            "level":        submission.get("level"),
            "repo_url":     submission.get("repo_url"),
            "site_url":     submission.get("site_url"),
            "submitted_at": submission.get("submitted_at"),
            "unspent_points": submission.get("unspent_points", 0),
        },
        "stages": {
            "repo_analysis": _get_stage(stages, "repo_analysis"),
            "website":       _get_stage(stages, "website"),
            "ui":            _get_stage(stages, "ui"),
            "lighthouse":    _get_stage(stages, "lighthouse"),
            "topic":         _get_stage(stages, "topic"),
            "visual":        _get_stage(stages, "visual"),
            "ai_judge":      _get_stage(stages, "ai_judge"),
            "security":      _get_stage(stages, "security"),
            "plagiarism":    _get_stage(stages, "plagiarism"),
        },
        "scores": scores,
    }

    return report


# ---------------------------------------------------------------------------
# HTML report builder
# ---------------------------------------------------------------------------

def _html_scores_section(scores: dict | None) -> str:
    if not scores:
        return "<p><em>Scores not yet calculated.</em></p>"

    if not scores.get("eligible_for_ranking", False) or not scores.get("app_score"):
        missing = ", ".join(scores.get("missing_components", [])) or "unknown"
        partial = scores.get("partial_scores", {})
        rows = []
        for category, data in partial.items():
            label = category.replace("_", " ").title()
            rows.append(
                f"<tr><td>{label}</td>"
                f"<td style='text-align:right'><strong>{data.get('score', '—')}</strong> / {data.get('max_marks', '—')}</td></tr>"
            )
        rows_html = "\n".join(rows) or "<tr><td colspan='2'><em>No complete categories</em></td></tr>"
        return f"""
<p style="color:#8b0000"><strong>⚠️ Incomplete Evaluation — Not Eligible for Ranking</strong> (Missing: {missing})</p>
<table style="width:100%;border-collapse:collapse;margin:12px 0">
  <thead>
    <tr style="background:#f0f0f0">
      <th style="text-align:left;padding:6px 8px">Completed Category (Partial)</th>
      <th style="text-align:right;padding:6px 8px">Score</th>
    </tr>
  </thead>
  <tbody>{rows_html}</tbody>
</table>"""

    app_score = scores.get("app_score", {})
    final     = scores.get("final_score", {})
    breakdown = app_score.get("breakdown", {})

    rows = []
    for category, data in breakdown.items():
        label = category.replace("_", " ").title()
        score = data.get("score", "—")
        max_m = data.get("max_marks", "—")
        rows.append(
            f"<tr><td>{label}</td>"
            f"<td style='text-align:right'><strong>{score}</strong> / {max_m}</td></tr>"
        )

    rows_html = "\n".join(rows)
    total = app_score.get("total_app_score", "—")
    final_score = final.get("final_score", "—")
    unspent_bonus = final.get("unspent_bonus", 0)
    penalty = final.get("penalty", 0)

    return f"""
<table style="width:100%;border-collapse:collapse;margin:12px 0">
  <thead>
    <tr style="background:#f0f0f0">
      <th style="text-align:left;padding:6px 8px">Category</th>
      <th style="text-align:right;padding:6px 8px">Score</th>
    </tr>
  </thead>
  <tbody>
    {rows_html}
    <tr style="border-top:2px solid #ccc">
      <td><strong>App Score</strong></td>
      <td style="text-align:right"><strong>{total} / 100</strong></td>
    </tr>
    <tr>
      <td>Unspent Points Bonus</td>
      <td style="text-align:right">+{unspent_bonus}</td>
    </tr>
    <tr>
      <td>Penalty</td>
      <td style="text-align:right">-{penalty}</td>
    </tr>
    <tr style="background:#e6f4e6">
      <td><strong>Final Score</strong></td>
      <td style="text-align:right"><strong>{final_score}</strong></td>
    </tr>
  </tbody>
</table>"""


def _html_stage_row(name: str, stage: dict) -> str:
    status = stage.get("status", "not_tested")
    error  = stage.get("error", "")
    reason = stage.get("reason", "")
    badge  = _badge(status)

    details = ""
    result  = stage.get("result", {})
    if isinstance(result, dict) and result:
        snippets = []
        for key, val in list(result.items())[:8]:
            if key in ("status", "screenshots"):
                continue
            if isinstance(val, (str, int, float, bool)):
                snippets.append(f"<code>{key}</code>: {val}")
            elif key in ("desktop", "mobile") and isinstance(val, dict) and "scores" in val:
                sc = val.get("scores") or {}
                snippets.append(f"<code>{key}</code> ({val.get('status')}): {sc}")
        if snippets:
            details = " &nbsp;|&nbsp; ".join(snippets[:6])
    else:
        snippets = []
        for key in ("flagged", "threshold"):
            if key in stage:
                snippets.append(f"<code>{key}</code>: {stage[key]}")
        if snippets:
            details = " &nbsp;|&nbsp; ".join(snippets)

    if reason:
        details += f' <span style="color:#555">{reason[:160]}</span>'
    if error:
        details += f' <span style="color:red"><code>{error[:120]}</code></span>'

    label = name.replace("_", " ").title()
    return f"""<tr>
      <td style="padding:6px 8px;font-weight:500">{label}</td>
      <td style="padding:6px 8px">{badge}</td>
      <td style="padding:6px 8px;font-size:0.85em;color:#444">{details}</td>
    </tr>"""


def build_html_report(report: dict) -> str:
    """Generate a self-contained HTML report from the JSON report dict."""

    sub    = report.get("submission", {})
    stages = report.get("stages", {})
    scores = report.get("scores")

    team_id    = sub.get("team_id", "Unknown")
    problem_id = sub.get("problem_id", "Unknown")
    level      = sub.get("level", "Unknown").upper()
    repo_url   = sub.get("repo_url", "#")
    site_url   = sub.get("site_url", "#")
    submitted  = sub.get("submitted_at", "—")
    unspent    = sub.get("unspent_points", 0)
    overall    = report.get("overall_status", "unknown")
    generated  = report.get("generated_at", "—")

    stage_rows = "\n".join(
        _html_stage_row(name, stage)
        for name, stage in stages.items()
    )

    scores_html = _html_scores_section(scores)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Bid2Build — {team_id} / {problem_id}</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 900px; margin: 40px auto;
            padding: 0 20px; color: #222; line-height: 1.6; }}
    h1   {{ color: #1a1a2e; border-bottom: 2px solid #e0e0e0; padding-bottom: 8px; }}
    h2   {{ color: #333; margin-top: 28px; }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{ border: 1px solid #ddd; padding: 6px 10px; }}
    th {{ background: #f5f5f5; }}
    .meta-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px 24px;
                  background: #fafafa; border: 1px solid #e0e0e0;
                  border-radius: 6px; padding: 14px; margin-bottom: 20px; }}
    .meta-label {{ color: #666; font-size: 0.85em; }}
    .meta-value {{ font-weight: 500; word-break: break-all; }}
    footer {{ margin-top: 40px; color: #888; font-size: 0.8em; border-top: 1px solid #eee;
              padding-top: 10px; }}
  </style>
</head>
<body>
  <h1>🏗️ Bid2Build Evaluation Report</h1>

  <div class="meta-grid">
    <div>
      <div class="meta-label">Team ID</div>
      <div class="meta-value">{team_id}</div>
    </div>
    <div>
      <div class="meta-label">Problem ID</div>
      <div class="meta-value">{problem_id}</div>
    </div>
    <div>
      <div class="meta-label">Level</div>
      <div class="meta-value">{level}</div>
    </div>
    <div>
      <div class="meta-label">Overall Status</div>
      <div class="meta-value">{_badge(overall)}</div>
    </div>
    <div>
      <div class="meta-label">Submitted At</div>
      <div class="meta-value">{submitted}</div>
    </div>
    <div>
      <div class="meta-label">Unspent Points</div>
      <div class="meta-value">{unspent}</div>
    </div>
    <div>
      <div class="meta-label">Repository</div>
      <div class="meta-value"><a href="{repo_url}" target="_blank">{repo_url}</a></div>
    </div>
    <div>
      <div class="meta-label">Site URL</div>
      <div class="meta-value"><a href="{site_url}" target="_blank">{site_url}</a></div>
    </div>
  </div>

  <h2>📊 Scores</h2>
  {scores_html}

  <h2>🔬 Evaluation Stages</h2>
  <table>
    <thead>
      <tr style="background:#f5f5f5">
        <th style="text-align:left">Stage</th>
        <th style="text-align:left">Status</th>
        <th style="text-align:left">Details</th>
      </tr>
    </thead>
    <tbody>
      {stage_rows}
    </tbody>
  </table>

  <footer>Generated by Bid2Build AI · {generated}</footer>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_report(eval_state: dict, output_dir: str | Path = "reports/teams") -> dict:
    """
    Generate both JSON and HTML reports for one evaluation.

    Args:
        eval_state:  The state dict returned by batch_runner._evaluate_submission,
                     optionally enriched with eval_state["scores"] by the scoring engine.
        output_dir:  Directory to write reports into.

    Returns:
    {
        "status": "success" | "failed",
        "json_path": str,
        "html_path": str,
        "error": "..."
    }
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    eval_id = eval_state.get("eval_id", "unknown")

    try:
        report = build_json_report(eval_state)

        json_path = out / f"{eval_id}_report.json"
        json_path.write_text(
            json.dumps(report, indent=2, default=str),
            encoding="utf-8",
        )

        html_content = build_html_report(report)
        html_path = out / f"{eval_id}_report.html"
        html_path.write_text(html_content, encoding="utf-8")

        logger.info("Reports written: %s, %s", json_path, html_path)
        return {
            "status": "success",
            "json_path": str(json_path),
            "html_path": str(html_path),
        }

    except Exception as exc:
        logger.error("Report generation failed for %s: %s", eval_id, exc)
        return {
            "status": "failed",
            "error": str(exc),
        }
