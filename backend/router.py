import os
import time
from google import genai
from dotenv import load_dotenv

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

FALLBACK_MODELS = [
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]


def route_to_llm(prompt: str) -> dict:
    """Route the sanitized prompt across active fallback models and measure latency."""
    errors = []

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
            errors.append(f"{model_name}: {e}")
            continue

    raise RuntimeError("All models failed. Errors: " + " | ".join(errors))
