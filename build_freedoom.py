"""Build the public Phase 1 disc and its matching browser player."""
import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--out", type=Path, default=ROOT / "out")
args = parser.parse_args()
out = args.out.resolve()
subprocess.run([sys.executable, str(ROOT / "doom-check/build.py"),
    "--iwad", str(ROOT / "doom-check/vendor/freedoom/freedoom1.wad"),
    "--rev4", "--accelerate", "--e1m1", "--e1m1-sound", "--e1m1-music",
    "--title-music", "--full-freedoom-scores", "--buffered-cd-audio", "--compact-geometry",
    "--schedule-delays", "--wide-display", "--campaign-stability", "--stack-kib", "16",
    "--boot-headers", "--out", str(out)], cwd=ROOT, check=True)
subprocess.run([sys.executable, str(ROOT / "doom-check/public_player.py"),
    str(out / "Freedoom.html")], cwd=ROOT, check=True)
