"""Start BriefReady (website + API on ONE address) and open it in your browser.

    python run_dev.py            # normal start
    python run_dev.py --mock     # force demo mode (no Gemini, no key needed)
    python run_dev.py --no-browser
Stop with Ctrl+C.
"""
import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = ROOT / "backend"
ENV_FILE = BACKEND / ".env"


def free_port(start: int = 8000) -> int:
    for port in range(start, start + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:  # nothing is listening there
                return port
    raise SystemExit("No free port found between 8000 and 8019. Close other programs and try again.")


def read_env(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name].strip()
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            m = re.match(rf"\s*{name}\s*=\s*([^#\s]*)", line)
            if m:
                return m.group(1).strip()
    return ""


def save_key(key: str) -> None:
    text = ENV_FILE.read_text(encoding="utf-8") if ENV_FILE.exists() else ""
    if re.search(r"^GEMINI_API_KEY=.*$", text, re.M):
        text = re.sub(r"^GEMINI_API_KEY=.*$", lambda _: f"GEMINI_API_KEY={key}", text, flags=re.M)
    else:
        text += f"\nGEMINI_API_KEY={key}\n"
    ENV_FILE.write_text(text, encoding="utf-8")


def ensure_env() -> None:
    if not ENV_FILE.exists():
        ENV_FILE.write_text((BACKEND / ".env.example").read_text(encoding="utf-8"), encoding="utf-8")
        print("Created backend\\.env")
    if not read_env("GEMINI_API_KEY") and sys.stdin.isatty():
        print("\nNo Gemini API key found. Get a free key at https://aistudio.google.com/apikey")
        key = input("Paste your key here and press Enter (or just press Enter for DEMO mode): ").strip()
        if key:
            save_key(key)
            print("Key saved to backend\\.env (keep that file private).")


def wait_until_ready(port: int, proc: subprocess.Popen) -> dict | None:
    for _ in range(60):
        if proc.poll() is not None:
            return None
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
                data = json.load(r)
                if data.get("app") == "BriefReady":
                    return data
        except Exception:
            pass
        time.sleep(0.5)
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", action="store_true", help="demo mode, no Gemini")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()

    try:
        import fastapi, google.genai, pydantic_settings, uvicorn  # noqa: F401
    except ImportError as exc:
        print(f"A required package is missing ({exc.name}). Run:  pip install -r backend/requirements.txt")
        return 1

    ensure_env()
    env = os.environ.copy()
    if a.mock:
        env["AI_PROVIDER"] = "mock"
    port = free_port(a.port)
    if port != a.port:
        print(f"Port {a.port} is busy, using {port} instead.")

    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=BACKEND, env=env)
    health = wait_until_ready(port, proc)
    if health is None:
        print("\nThe server did not start. Read the error message above, then see README.md > Troubleshooting.")
        proc.terminate()
        return 1

    url = f"http://localhost:{port}"
    mode = "Gemini AI" if health["provider"] == "gemini" else "DEMO MODE (rule-based, not real AI)"
    print(f"\n  BriefReady is running:  {url}\n  Analysis mode: {mode}\n  API docs: {url}/docs\n  Press Ctrl+C to stop.\n")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        proc.wait()
    except KeyboardInterrupt:
        pass
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
