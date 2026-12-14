"""Live check of your Gemini setup (run inside backend/ with the venv active):
    python -m scripts.smoke_test ["your request text"]"""
import asyncio
import json
import sys

from app.analyzer import run_analysis
from app.config import get_settings
from app.providers import build_provider

SAMPLE = "Hi! We run a small bakery and need a simple website for our shop. Clean look, an order form, ready ASAP. Our logo is ready."


async def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy encoding
    provider = build_provider(get_settings())
    if provider is None or provider.name != "gemini":
        sys.exit("Gemini is not active: set GEMINI_API_KEY in backend/.env (and AI_PROVIDER=auto or gemini).")
    text = " ".join(sys.argv[1:]) or SAMPLE
    result, generation = await run_analysis(text, provider)
    print(f"provider={provider.name} model={provider.model} generation={generation}")
    print(json.dumps(result.model_dump(), indent=2, ensure_ascii=False))
    bad = [c.id for c in result.confirmed if c.evidence not in text]
    print("\nAll confirmed quotes verbatim:", not bad)


asyncio.run(main())
