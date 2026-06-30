"""JakeTheSnake — First-run setup. Run once after cloning."""
import os
import sys
import subprocess
import shutil
from pathlib import Path

BASE = Path(__file__).resolve().parent


def step(msg):
    print(f"\n  [{msg}]")


def check_python():
    v = sys.version_info
    if v.major < 3 or (v.major == 3 and v.minor < 10):
        print("ERROR: Python 3.10+ required")
        sys.exit(1)
    print(f"  Python {v.major}.{v.minor}.{v.micro} OK")


def install_packages():
    req = BASE / "requirements.txt"
    if not req.exists():
        print("  No requirements.txt found, skipping")
        return
    print("  Installing Python packages...")
    r = subprocess.run(
        [sys.executable, "-m", "pip", "install", "-r", str(req)],
        capture_output=True, text=True,
    )
    if r.returncode == 0:
        print("  Packages installed")
    else:
        print(f"  pip install failed:\n{r.stderr[:500]}")
        sys.exit(1)


def install_playwright():
    print("  Installing Playwright Chromium browser (~150MB)...")
    r = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "chromium"],
        capture_output=True, text=True, timeout=300,
    )
    if r.returncode == 0:
        print("  Playwright Chromium installed")
    else:
        print(f"  Playwright install failed:\n{(r.stderr or r.stdout)[:300]}")
        print("  Run manually: playwright install chromium")


def create_dotenv():
    env_file = BASE / ".env"
    if env_file.exists():
        print("  .env already exists, skipping")
        return
    env_example = BASE / ".env.example"
    src = env_example if env_example.exists() else None
    if src:
        shutil.copy2(src, env_file)
        print(f"  Created .env from {src.name}")
    else:
        print("  No .env or .env.example found")
        print("  Create .env manually (see .env in the repo)")


def create_dirs():
    for d in ["logs"]:
        p = BASE / d
        p.mkdir(exist_ok=True)
        print(f"  Created {d}/")


def check_shortcut():
    desktop = Path(os.environ.get("USERPROFILE", "")) / "OneDrive" / "Desktop"
    shortcut = desktop / "JakeTheSnake.lnk"
    if shortcut.exists():
        print("  Desktop shortcut found")
    else:
        print("  No desktop shortcut — run JakeTheSnake.cmd directly")


def main():
    print("=" * 56)
    print("  JakeTheSnake — First Run Setup")
    print("=" * 56)

    step("Python version")
    check_python()

    step("Installing packages")
    install_packages()

    step("Playwright browser")
    install_playwright()

    step("Environment file")
    create_dotenv()

    step("Directories")
    create_dirs()

    step("Shortcut")
    check_shortcut()

    print("\n" + "=" * 56)
    print("  Setup complete!")
    print()
    print("  To start:  double-click JakeTheSnake.cmd")
    print("  Or run:    python run.py")
    print("=" * 56)


if __name__ == "__main__":
    main()
