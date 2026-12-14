"""List the Gemini models your API key can use:  python -m scripts.list_models"""
import sys

from app.config import get_settings


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    key = get_settings().gemini_api_key.strip()
    if not key:
        sys.exit("No GEMINI_API_KEY found in backend/.env or the environment.")
    from google import genai

    for m in genai.Client(api_key=key).models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "generateContent" in actions:
            print((m.name or "").replace("models/", ""))


main()
