"""The pipeline's helpers, reused as they are: puts <repo>/pipeline on sys.path and re-exports what the app needs.

Backend modules must not share a name with a pipeline module (photos, route, script, ...), or one hides the other.
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PIPELINE = REPO / "pipeline"
if str(PIPELINE) not in sys.path:
    sys.path.append(str(PIPELINE))

from export import people_palette  # noqa: E402,F401
from photos import read_exif  # noqa: E402,F401

# the build (jobs.py): the pipeline's steps, and the paid-call guard
import awards  # noqa: E402,F401
import export  # noqa: E402,F401
import gemini  # noqa: E402,F401
import photos  # noqa: E402,F401
import run_day  # noqa: E402,F401
import script  # noqa: E402,F401
import sortout  # noqa: E402,F401
