"""The photo pipeline as backend services: one module per step. Each takes a day folder (or data) in and writes its
results to <day>/out/ (the file cache). No SQLite, no HTTP: the app (jobs.py) and the CLI (cli.py) both call these.

Step order: photos (0) -> placenames (0b) -> route (0c) -> sortout (1) -> faces (2) -> describe (3) -> venue (4), all run
by run_day.run; then script (5), awards (6), export (7). build.build runs the whole sequence the app's build job runs.
"""
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]   # the repo root: .env, shared/*.js
