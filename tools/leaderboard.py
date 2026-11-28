"""
tools/leaderboard.py

Generates the official Bid2Build leaderboard.

Ranking rules (from judging guide):
  Final Score = max(app_scores) + floor(unspent_points / 5) - penalty

Tie-breakers (in order):
  1. Higher Design & Approach score
  2. Higher Functionality score
  3. Fewer unspent points used (i.e. lower unspent_points value is better —
     the team that spent more points on features shows more ambition)
  4. Earlier submitted_at

Teams with incomplete evaluations (status != "success" | "partial") are
listed separately and NOT ranked alongside complete teams.

Output:
  reports/leaderboard/leaderboard.csv
  reports/leaderboard/leaderboard.json
  reports/leaderboard/leaderboard.html
"""

import csv
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Rank builder
# ---------------------------------------------------------------------------

def _parse_submitted_at(ts: str | None) -> datetime:
    """Parse ISO 8601 timestamp; return a far-future datetime on failure."""
    if not ts:
        return datetime.max.replace(tzinfo=timezone.utc)
    try:
        # Python 3.7+ handles most ISO 8601 variants
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return datetime.max.replace(tzinfo=timezone.utc)


def _sort_key(entry: dict):
    """
    Multi-key sort tuple for ranking (all ascending — lower = better rank).
    Final score is negated because a higher score is better.
    """
    scores = entry.get("scores", {})
    final  = scores.get("final_score", {})
    app_score = scores.get("app_score", {})
    breakdown = app_score.get("breakdown", {})

    final_score    = -(final.get("final_score", 0) or 0)
    design_score   = -(breakdown.get("design_approach", {}).get("score", 0) or 0)
    func_score     = -(breakdown.get("functionality",   {}).get("score", 0) or 0)
    unspent        =   entry.get("submission", {}).get("unspent_points", 0) or 0
    submitted_at   =   _parse_submitted_at(entry.get("submission", {}).get("submitted_at"))

    return (final_score, design_score, func_score, unspent, submitted_at)


def build_rankings(eval_states: list[dict]) -> dict:
    """
    Rank all evaluated teams.

    Args:
        eval_states: List of evaluation state dicts (from batch_runner),
                     each optionally enriched with eval_state["scores"].

    Returns:
    {
        "generated_at": str,
        "ranked": [
            {
                "rank": int,
                "eval_id": str,
                "team_id": str,
                "problem_id": str,
                "level": str,
                "final_score": float,
                "app_score": float,
                "unspent_bonus": int,
                "penalty": float,
                "scores_breakdown": {...},
                "overall_status": str,
            },
            ...
        ],
        "unranked": [...],   # teams without complete scores
    }
    """
    ranked   = []
    unranked = []

    for state in eval_states:
        submission = state.get("submission", {})
        scores     = state.get("scores")
        status     = state.get("overall_status", "unknown")

        entry = {
            "eval_id":        state.get("eval_id", "unknown"),
            "team_id":        submission.get("team_id", "unknown"),
            "problem_id":     submission.get("problem_id", "unknown"),
            "level":          submission.get("level", "unknown"),
            "overall_status": status,
            "submission":     submission,
            "scores":         scores or {},
        }

        if (
            scores
            and scores.get("eligible_for_ranking") is True
            and scores.get("final_score")
            and status == "success"
        ):
            ranked.append(entry)
        else:
            unranked.append(entry)

    # Sort ranked entries
    ranked.sort(key=_sort_key)

    # Build output rows
    ranked_rows = []
    for position, entry in enumerate(ranked, start=1):
        scores     = entry.get("scores", {})
        final      = scores.get("final_score", {})
        app_score  = scores.get("app_score", {})
        breakdown  = app_score.get("breakdown", {})

        ranked_rows.append({
            "rank":           position,
            "eval_id":        entry["eval_id"],
            "team_id":        entry["team_id"],
            "problem_id":     entry["problem_id"],
            "level":          entry["level"],
            "final_score":    final.get("final_score", 0),
            "app_score":      app_score.get("total_app_score", 0),
            "unspent_bonus":  final.get("unspent_bonus", 0),
            "penalty":        final.get("penalty", 0),
            "scores_breakdown": {
                cat: data.get("score", 0)
                for cat, data in breakdown.items()
            },
            "overall_status": entry["overall_status"],
        })

    unranked_rows = []
    for e in unranked:
        sc = e.get("scores") or {}
        missing = sc.get("missing_components", [])
        reason = (
            f"Incomplete scoring ({', '.join(missing)})"
            if missing
            else "Scores not available or evaluation incomplete."
        )
        unranked_rows.append({
            "eval_id":        e["eval_id"],
            "team_id":        e["team_id"],
            "problem_id":     e["problem_id"],
            "level":          e["level"],
            "overall_status": e["overall_status"],
            "reason":         reason,
        })

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ranked":        ranked_rows,
        "unranked":      unranked_rows,
    }


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------

def _write_csv(rankings: dict, out_dir: Path) -> Path:
    csv_path = out_dir / "leaderboard.csv"
    fieldnames = [
        "rank", "team_id", "problem_id", "level",
        "final_score", "app_score", "unspent_bonus", "penalty",
        "design_approach", "functionality", "topic_specific",
        "innovation", "code_readme", "overall_status",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rankings["ranked"]:
            flat = {
                "rank":           row["rank"],
                "team_id":        row["team_id"],
                "problem_id":     row["problem_id"],
                "level":          row["level"],
                "final_score":    row["final_score"],
                "app_score":      row["app_score"],
                "unspent_bonus":  row["unspent_bonus"],
                "penalty":        row["penalty"],
                "overall_status": row["overall_status"],
            }
            flat.update(row.get("scores_breakdown", {}))
            writer.writerow(flat)
    return csv_path


def _write_html(rankings: dict, out_dir: Path) -> Path:
    html_path = out_dir / "leaderboard.html"
    generated = rankings.get("generated_at", "—")

    ranked   = rankings.get("ranked",   [])
    unranked = rankings.get("unranked", [])

    def medal(rank: int) -> str:
        return {1: "🥇", 2: "🥈", 3: "🥉"}.get(rank, str(rank))

    ranked_rows = "".join(
        f"""<tr>
          <td style="text-align:center;font-size:1.2em">{medal(r['rank'])}</td>
          <td><strong>{r['team_id']}</strong></td>
          <td>{r['problem_id']}</td>
          <td>{r['level'].upper()}</td>
          <td style="text-align:right"><strong>{r['final_score']}</strong></td>
          <td style="text-align:right">{r['app_score']}</td>
          <td style="text-align:right">+{r['unspent_bonus']}</td>
          <td style="text-align:right">-{r['penalty']}</td>
          <td style="font-size:0.8em">{r['overall_status']}</td>
        </tr>"""
        for r in ranked
    )

    unranked_rows = "".join(
        f"""<tr style="color:#888">
          <td>—</td>
          <td>{r['team_id']}</td>
          <td>{r['problem_id']}</td>
          <td>{r['level'].upper()}</td>
          <td colspan="4" style="font-style:italic">{r['reason']}</td>
          <td>{r['overall_status']}</td>
        </tr>"""
        for r in unranked
    )

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Bid2Build — Leaderboard</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 1000px; margin: 40px auto;
            padding: 0 20px; color: #222; }}
    h1   {{ color: #1a1a2e; border-bottom: 2px solid #e0e0e0; padding-bottom: 8px; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 16px; }}
    th, td {{ border: 1px solid #ddd; padding: 8px 10px; }}
    th {{ background: #f0f0f0; text-align: left; }}
    tr:nth-child(even) {{ background: #fafafa; }}
    tr:hover {{ background: #f0f4ff; }}
    footer {{ margin-top: 32px; color: #888; font-size: 0.8em; border-top: 1px solid #eee;
              padding-top: 8px; }}
  </style>
</head>
<body>
  <h1>🏆 Bid2Build Leaderboard</h1>
  <p style="color:#666">Generated: {generated}</p>

  <table>
    <thead>
      <tr>
        <th>#</th>
        <th>Team</th>
        <th>Problem</th>
        <th>Level</th>
        <th style="text-align:right">Final Score</th>
        <th style="text-align:right">App Score</th>
        <th style="text-align:right">Unspent Bonus</th>
        <th style="text-align:right">Penalty</th>
        <th>Status</th>
      </tr>
    </thead>
    <tbody>
      {ranked_rows}
      {unranked_rows}
    </tbody>
  </table>

  <footer>Bid2Build AI Automated Judging</footer>
</body>
</html>"""

    html_path.write_text(html, encoding="utf-8")
    return html_path


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_leaderboard(
    eval_states: list[dict],
    output_dir: str | Path = "reports/leaderboard",
) -> dict:
    """
    Build and write the leaderboard from a list of evaluated team states.

    Args:
        eval_states: List of evaluation state dicts (from batch_runner),
                     each enriched with eval_state["scores"] by scoring engine.
        output_dir:  Directory to write leaderboard files into.

    Returns:
    {
        "status": "success" | "failed",
        "json_path": str,
        "csv_path": str,
        "html_path": str,
        "ranked_count": int,
        "unranked_count": int,
        "error": "..."
    }
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    try:
        rankings = build_rankings(eval_states)

        json_path = out / "leaderboard.json"
        json_path.write_text(
            json.dumps(rankings, indent=2, default=str),
            encoding="utf-8",
        )

        csv_path  = _write_csv(rankings, out)
        html_path = _write_html(rankings, out)

        logger.info(
            "Leaderboard written — ranked: %d, unranked: %d",
            len(rankings["ranked"]), len(rankings["unranked"]),
        )

        return {
            "status":         "success",
            "json_path":      str(json_path),
            "csv_path":       str(csv_path),
            "html_path":      str(html_path),
            "ranked_count":   len(rankings["ranked"]),
            "unranked_count": len(rankings["unranked"]),
        }

    except Exception as exc:
        logger.error("Leaderboard generation failed: %s", exc)
        return {
            "status": "failed",
            "error":  str(exc),
        }
