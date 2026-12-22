import os
import time
from google import genai
from dotenv import load_dotenv

load_dotenv()
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))

# Prioritize low-latency Flash-Lite models for real-time gateway responses
FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
]

# Standard input/output pricing in USD per 1M tokens (as of Dec 2026)
MODEL_PRICING_PER_1M = {
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
    "gemini-3.1-flash-lite": {"input": 0.25, "output": 1.50},
    "gemini-3.6-flash": {"input": 0.75, "output": 3.75},
}


def calculate_cost_usd(
    model_name: str, prompt_tokens: int, output_tokens: int, thought_tokens: int = 0
) -> float:
    """Estimate LLM API call cost in USD from token counts."""
    rates = MODEL_PRICING_PER_1M.get(model_name, {"input": 0.0, "output": 0.0})
    billable_output_tokens = output_tokens + thought_tokens
    cost = (prompt_tokens / 1_000_000) * rates["input"] + (
        billable_output_tokens / 1_000_000
    ) * rates["output"]
    return round(cost, 8)


def route_to_llm(prompt: str) -> dict:
    """Route the sanitized prompt across active fallback models and track usage."""
    errors = []

    for model_name in FALLBACK_MODELS:
        start_time = time.perf_counter()
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
            )
            latency_ms = round((time.perf_counter() - start_time) * 1000, 2)

            usage = getattr(response, "usage_metadata", None)
            prompt_tokens = (getattr(usage, "prompt_token_count", 0) or 0) if usage else 0
            output_tokens = (getattr(usage, "candidates_token_count", 0) or 0) if usage else 0
            thought_tokens = (getattr(usage, "thoughts_token_count", 0) or 0) if usage else 0

            return {
                "response": response.text,
                "model_used": model_name,
                "latency_ms": latency_ms,
                "failover_triggered": model_name != FALLBACK_MODELS[0],
                "prompt_tokens": prompt_tokens,
                "output_tokens": output_tokens + thought_tokens,
                "estimated_cost_usd": calculate_cost_usd(
                    model_name, prompt_tokens, output_tokens, thought_tokens
                ),
            }
        except Exception as e:
            errors.append(f"{model_name}: {e}")
            continue

    raise RuntimeError("All models failed. Errors: " + " | ".join(errors))
