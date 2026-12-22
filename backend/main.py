import time
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .firewall import detect_prompt_injection, redact_pii
from .router import route_to_llm
from .cache import (
    DEFAULT_SIMILARITY_THRESHOLD,
    generate_embedding,
    get_gateway_stats,
    get_recent_logs,
    get_supabase_client,
    increment_cache_hit,
    log_gateway_event,
    lookup_semantic_cache,
    store_semantic_cache,
)

app = FastAPI(title="AegisGate - Enterprise AI Gateway")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class GatewayRequest(BaseModel):
    prompt: str
    app_id: str = "default-client"
    bypass_cache: bool = False
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD


@app.get("/")
def root():
    """Return gateway metadata and available endpoints."""
    return {
        "service": "AegisGate - Enterprise AI Gateway",
        "version": "2.1",
        "status": "online",
        "endpoints": {
            "health": "/health",
            "chat": "/v1/chat",
            "stats": "/v1/stats",
            "logs": "/v1/logs",
            "docs": "/docs",
        },
    }


@app.get("/health")
def health_check():
    """Verify gateway and database connectivity."""
    return {
        "status": "online",
        "gateway": "AegisGate v2",
        "supabase_configured": get_supabase_client() is not None,
    }


@app.get("/v1/stats")
def gateway_stats(app_id: Optional[str] = Query(default=None)):
    """Return aggregated observability, security, and cache-savings metrics."""
    return get_gateway_stats(app_id=app_id)


@app.get("/v1/logs")
def gateway_logs(
    limit: int = Query(default=20, ge=1, le=100),
    app_id: Optional[str] = Query(default=None),
):
    """Return recent telemetry and security audit logs."""
    return {"logs": get_recent_logs(limit=limit, app_id=app_id)}


@app.post("/v1/chat")
def gateway_chat(req: GatewayRequest):
    """Run incoming prompts through firewall, redaction, semantic cache, and LLM routing."""
    req_start = time.perf_counter()

    # 1. Prompt injection check
    is_malicious, reason = detect_prompt_injection(req.prompt)
    if is_malicious:
        latency_ms = round((time.perf_counter() - req_start) * 1000, 2)
        log_gateway_event(
            {
                "app_id": req.app_id,
                "status": "BLOCKED",
                "latency_ms": latency_ms,
                "cache_hit": False,
                "reason": reason,
            }
        )
        raise HTTPException(
            status_code=403,
            detail={"status": "BLOCKED", "reason": reason},
        )

    # 2. PII redaction (always executes before embedding/caching/routing)
    safe_prompt, redacted_fields = redact_pii(req.prompt)

    # 3. Semantic cache lookup
    embedding = None
    if get_supabase_client() is not None and not req.bypass_cache:
        embedding = generate_embedding(safe_prompt)
        if embedding is not None:
            hit = lookup_semantic_cache(
                embedding=embedding,
                app_id=req.app_id,
                threshold=req.similarity_threshold,
            )
            if hit:
                latency_ms = round((time.perf_counter() - req_start) * 1000, 2)
                cost_saved = float(hit.get("estimated_cost_usd") or 0.0)
                similarity = round(float(hit.get("similarity") or 0.0), 4)
                increment_cache_hit(hit["id"])
                log_gateway_event(
                    {
                        "app_id": req.app_id,
                        "status": "CACHE_HIT",
                        "pii_redacted": redacted_fields,
                        "sanitized_prompt": safe_prompt,
                        "model_used": hit.get("model_used"),
                        "latency_ms": latency_ms,
                        "estimated_cost_usd": 0.0,
                        "estimated_cost_saved_usd": cost_saved,
                        "cache_hit": True,
                        "similarity_score": similarity,
                    }
                )
                return {
                    "status": "CACHE_HIT",
                    "app_id": req.app_id,
                    "pii_redacted": redacted_fields,
                    "sanitized_prompt": safe_prompt,
                    "cache_hit": True,
                    "similarity_score": similarity,
                    "model_used": hit.get("model_used"),
                    "latency_ms": latency_ms,
                    "estimated_cost_usd": 0.0,
                    "estimated_cost_saved_usd": cost_saved,
                    "failover_triggered": False,
                    "output": hit.get("response_text"),
                }

    # 4. Route to LLM with automatic failover
    try:
        llm_result = route_to_llm(safe_prompt)
    except RuntimeError as e:
        latency_ms = round((time.perf_counter() - req_start) * 1000, 2)
        log_gateway_event(
            {
                "app_id": req.app_id,
                "status": "ERROR",
                "pii_redacted": redacted_fields,
                "sanitized_prompt": safe_prompt,
                "latency_ms": latency_ms,
                "cache_hit": False,
                "reason": str(e),
            }
        )
        raise HTTPException(status_code=503, detail=str(e))

    total_latency_ms = round((time.perf_counter() - req_start) * 1000, 2)

    # 5. Store sanitized prompt/response in semantic cache & log telemetry
    if embedding is not None and not req.bypass_cache:
        store_semantic_cache(
            app_id=req.app_id,
            sanitized_prompt=safe_prompt,
            embedding=embedding,
            response_text=llm_result["response"],
            model_used=llm_result["model_used"],
            estimated_cost_usd=llm_result["estimated_cost_usd"],
        )

    log_gateway_event(
        {
            "app_id": req.app_id,
            "status": "ALLOWED",
            "pii_redacted": redacted_fields,
            "sanitized_prompt": safe_prompt,
            "model_used": llm_result["model_used"],
            "latency_ms": total_latency_ms,
            "prompt_tokens": llm_result["prompt_tokens"],
            "output_tokens": llm_result["output_tokens"],
            "estimated_cost_usd": llm_result["estimated_cost_usd"],
            "estimated_cost_saved_usd": 0.0,
            "cache_hit": False,
            "failover_triggered": llm_result["failover_triggered"],
        }
    )

    return {
        "status": "ALLOWED",
        "app_id": req.app_id,
        "pii_redacted": redacted_fields,
        "sanitized_prompt": safe_prompt,
        "cache_hit": False,
        "model_used": llm_result["model_used"],
        "latency_ms": total_latency_ms,
        "llm_latency_ms": llm_result["latency_ms"],
        "prompt_tokens": llm_result["prompt_tokens"],
        "output_tokens": llm_result["output_tokens"],
        "estimated_cost_usd": llm_result["estimated_cost_usd"],
        "failover_triggered": llm_result["failover_triggered"],
        "output": llm_result["response"],
    }
