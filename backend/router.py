import os
import time
from google import genai
from dotenv import load_dotenv

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

FALLBACK_MODELS = [
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]


def route_to_llm(prompt: str) -> dict:
    """Route the sanitized prompt across fallback models and measure latency."""
    last_error = None

    for model_name in FALLBACK_MODELS:
        start_time = time.perf_counter()
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            latency_ms = round((time.perf_counter() - start_time) * 1000, 2)
            return {
                "response": response.text,
                "model_used": model_name,
                "latency_ms": latency_ms,
                "failover_triggered": model_name != FALLBACK_MODELS[0],
            }
        except Exception as e:
            last_error = str(e)
            continue

    raise RuntimeError(f"All models failed. Last error: {last_error}")
