# Bid2Build AI — Automated Hackathon Judging Platform

Bid2Build AI is a fully automated judging system for the Bid2Build student hackathon. It evaluates team submissions using repository analysis, website testing, Lighthouse auditing, AI visual design scoring, topic-specific feature detection, security analysis, and official scoring formulas — producing per-team HTML reports and a ranked leaderboard with no human input required.

---

## Quick Start

```powershell
# 1. Install Python dependencies
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
playwright install chromium

# 2. Install Node / Lighthouse
npm install -g lighthouse

# 3. Start Ollama and pull the vision model
ollama pull qwen3-vl:4b-instruct

# 4. Validate your submissions CSV
python main.py --mode validate --input input/submissions.csv

# 5. Run the full judging pipeline
python main.py --mode judge --input input/submissions.csv
```

Reports are written to `reports/teams/`. The leaderboard is at `reports/leaderboard/leaderboard.html`.

---

## CLI Reference

| Command | Description |
|---|---|
| `python main.py` | Interactive AI agent (original mode) |
| `python main.py --mode validate --input FILE` | Validate CSV; print errors; exit 1 if any invalid |
| `python main.py --mode judge --input FILE` | Full batch evaluation + reports + leaderboard |
| `python main.py --mode leaderboard` | Rebuild leaderboard from existing result files |
| `python main.py --mode report --team TEAM001` | Regenerate HTML report for one team |

Optional flags: `--output DIR` (default: `reports`), `--input FILE` (default: `input/submissions.csv`).

---

## Submissions CSV Format

The CSV must have these exact columns (order doesn't matter):

| Column | Type | Description |
|---|---|---|
| `team_id` | string | Alphanumeric, 1–40 chars (a-z, A-Z, 0-9, `_`, `-`) |
| `level` | string | `easy` or `hard` |
| `problem_id` | string | Must match a file in `topic_configs/<problem_id>.json` |
| `repo_url` | string | Public GitHub URL (`https://github.com/owner/repo`) |
| `site_url` | string | Publicly accessible HTTP/HTTPS URL |
| `submitted_at` | string | ISO 8601 timestamp (`2026-12-01T09:00:00Z`) |
| `unspent_points` | integer | Non-negative integer |

Duplicate `(team_id, problem_id)` pairs are rejected.

**Example:**

```csv
team_id,level,problem_id,repo_url,site_url,submitted_at,unspent_points
TEAM001,easy,lost_and_found,https://github.com/owner/repo,https://team001.example.com,2026-12-01T09:00:00Z,10
```

---

## Scoring Formulas

All formulas are taken directly from the official Bid2Build Judging Guide (Automated, No Human Judging).

### Mark Distribution

| Category | Easy | Hard |
|---|---|---|
| Design & Approach | 25 | 15 |
| Functionality | 40 | 60 |
| Topic-Specific | 15 | 10 |
| Innovation | 10 | 10 |
| Code & README | 10 | 5 |
| **Total** | **100** | **100** |

### Category Formulas

| Category | Formula |
|---|---|
| **Functionality** | `max_marks × (tests_passed / total_tests)` |
| **Topic-Specific** | `max_marks × (features_found / 5)` |
| **Code & README** | `max_marks × (readme_sections[0–40] + project_structure[0–20] + security[0–40]) / 100` |
| **Design & Approach** | `max_marks × (40% × understanding[0–10]/10 + 30% × ui[0–10]/10 + 30% × lighthouse_avg/100)` |
| **Innovation** | `max_marks × (ai_innovation[0–10] / 10)`, halved if Dolos flags copying |
| **Final Score** | `max(app_scores) + floor(unspent_points / 5) − penalty` |

> **Lighthouse component** uses the average of **mobile** Accessibility and Best Practices — not Performance or SEO.

> **Final score is not capped at 100.** Unspent points bonus can push it above 100.

### AI Judging
Three independent Ollama runs are required. The **median** of each score is taken separately. If fewer than 3 runs succeed, the status is marked `incomplete` — no score is invented.

---

## Module Reference

```
tools/
  ai_judge.py           — 3-run AI judging (understanding, UI, innovation)
  batch_runner.py       — Sequential multi-submission runner with checkpoints
  code_inspector.py     — Source-level code quality inspection
  github_analyzer.py    — GitHub metadata analysis
  leaderboard.py        — Leaderboard builder (CSV + JSON + HTML)
  lighthouse_evaluator.py — Lighthouse CLI wrapper (Windows-safe)
  plagiarism_evaluator.py — Dolos-based cross-team plagiarism detection
  readme_evaluator.py   — 5-dimension README scoring via Ollama
  report_generator.py   — Per-team JSON + HTML report generator
  repository_downloader.py — GitHub ZIP download to workspace/
  scoring_engine.py     — Official scoring formulas (all validated)
  security_evaluator.py — Regex + optional Gitleaks/Semgrep scan
  source_analyzer.py    — Dependency and code structure analysis
  submission_analyzer.py — Coordinates repo download + analysis
  submission_loader.py  — CSV loader with full validation
  topic_evaluator.py    — Playwright-based topic feature detection
  ui_evaluator.py       — 5-dimension browser UI checks
  unified_evaluator.py  — Coordinates website + UI + Lighthouse + visual
  visual_evaluator.py   — Qwen3-VL screenshot visual design scoring
  website_evaluator.py  — Playwright desktop + mobile page evaluation
```

---

## Topic Configurations

Each `problem_id` must have a matching JSON file in `topic_configs/`:

```json
{
  "problem_id": "lost_and_found",
  "features": [
    {
      "name": "Report Found Item Form",
      "selector": "[data-testid='report-form']",
      "type": "exists"
    }
  ]
}
```

Currently available: `topic_configs/lost_and_found.json`

---

## Plagiarism Detection

Plagiarism detection uses **Dolos** (`@dodona/dolos`, static AST Winnowing analysis via `dolos run --output-format csv`). Student code is **never executed**.

**Install Dolos (requires C++ Build Tools on Windows):**
```powershell
npm install -g @dodona/dolos
```
*(Note: On Windows, `@dodona/dolos-parsers` compiles native Tree-sitter bindings via `node-gyp`, which requires Visual Studio with the "Desktop development with C++" workload, or running via the official Docker image `ghcr.io/dodona-edu/dolos-cli:latest`.)*

**Similarity threshold:** Configurable via `--plagiarism-threshold FLOAT` or `BID2BUILD_PLAGIARISM_THRESHOLD` in `(0, 1]`. No official event threshold is hardcoded or invented — when unset, any measured similarity pairs are recorded without applying automatic copy penalties.

If Dolos is unavailable, `plagiarism_evaluator` returns `status: "unavailable"` (and `flagged: None` in team reports — never `flagged: False`), and no scores are penalised.

---

## Security Analysis

The security evaluator (`tools/security_evaluator.py`) runs **without executing student code** and checks for:

- Hardcoded API keys and secrets (regex patterns)
- Dangerous function calls (`eval`, `exec`, `os.system`, `pickle.loads`, etc.)
- Sensitive files committed to the repository (`.pem`, `id_rsa`, `.env`, etc.)

**Optional external tools** (automatically used if installed):
- [Gitleaks](https://github.com/gitleaks/gitleaks): `winget install gitleaks`
- [Semgrep](https://semgrep.dev): `pip install semgrep`

Security score (0–40) feeds into the Code & README formula.

---

## Checkpoint & Resume

Each submission's stage results are checkpointed to `reports/checkpoints/<eval_id>.json` after every stage. If a run is interrupted, restart the same command and already-completed stages will be skipped automatically.

Checkpoints are invalidated if any submission input changes (`repo_url`, `site_url`, `problem_id`, `level`).

---

## Output Structure

```
reports/
  batch_summary.json             — Overall run summary
  checkpoints/
    <eval_id>.json               — Stage-level checkpoint files
  teams/
    <eval_id>.json               — Full evaluation state
    <eval_id>_report.json        — Structured report
    <eval_id>_report.html        — Human-readable HTML report
  leaderboard/
    leaderboard.json
    leaderboard.csv
    leaderboard.html             — Ranked leaderboard
  screenshots/
    <eval_id>/                   — Per-team desktop + mobile screenshots
logs/
  batch.log                      — Batch-level log
  <eval_id>.log                  — Per-team stage log
```

---

## System Requirements

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.11+ | Tested on 3.14.6 |
| Node.js | 18+ | For Lighthouse |
| Lighthouse | 13.6.0+ | `npm install -g lighthouse` |
| Ollama | Latest | `ollama pull qwen3-vl:4b-instruct` |
| Playwright | Latest | `playwright install chromium` |
| Dolos | Optional | `npm install -g @dodona/dolos` |
| Gitleaks | Optional | For enhanced secret scanning |
| Semgrep | Optional | For SAST security analysis |

Minimum RAM: 8 GB (4 GB VRAM for Qwen3-VL on GTX 1650 or equivalent).

---

## Known Limitations

1. **Localhost-only website evaluation during development.** External URLs with HTTPS are not evaluated until proper sandboxing is in place.
2. **Sequential AI judging only.** Parallel Ollama calls are not used to avoid GPU memory exhaustion on 4 GB VRAM.
3. **Dolos cross-team comparison** requires at least 2 eligible repositories with detectable source files.
4. **Lighthouse runs desktop mode by default.** The official scoring formula requires mobile Accessibility and Best Practices — ensure the mobile flag is configured for final judging.
5. **Final score is not capped at 100.** Unspent points bonus intentionally can exceed 100 per the official rules.
