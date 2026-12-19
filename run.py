"""Build the standalone Doom checkout against the frozen public developer kit."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PORT = Path(__file__).resolve().parent
URL = "https://github.com/ImperishableNEET/player-two-start-snes-cd.git"
PIN = "6c9d94d87a35273d22a54005b2c2a24b5ddb9e85"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["test", "freedoom", "all"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="snescd-") as tmp:
        kit = Path(tmp)
        def run(*argv):
            subprocess.run(argv, cwd=kit, check=True)
        run("git", "clone", "--no-checkout", "--depth=1", "--branch=v0.3.0", URL, ".")
        if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=kit, text=True).strip() != PIN:
            raise SystemExit("Unexpected developer kit revision")
        run("git", "restore", "--source=HEAD", "--worktree", "--", ".", ":(exclude)doom-check", ":(exclude)build_freedoom.py")
        files = subprocess.check_output(["git", "ls-files", "-z", "--", "."], cwd=PORT)
        for name in files.decode().split("\0"):
            if name:
                target = kit / "doom-check" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(PORT / name, target)
        shutil.copyfile(PORT / "build_freedoom.py", kit / "build_freedoom.py")
        if args.action in ("test", "all"):
            run(sys.executable, "build.py")
            run(sys.executable, "doom-check/build.py", "--rev4", "--accelerate", "--out", "doom-check/rev4")
            run("node", "contract/test-contract.cjs", ".")
        if args.action in ("freedoom", "all"):
            run(sys.executable, "build_freedoom.py", "--out", PORT / "out")

if __name__ == "__main__":
    main()
