import os
from typing import Optional, List, Dict, Any
from google import genai
from google.genai import types
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSIONS = 768
DEFAULT_SIMILARITY_THRESHOLD = float(os.getenv("CACHE_SIMILARITY_THRESHOLD", "0.90"))

_genai_client: Optional[genai.Client] = None
_supabase_client: Optional[Client] = None


def _get_genai_client() -> genai.Client:
    global _genai_client
    if _genai_client is None:
        _genai_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"))
    return _genai_client


def get_supabase_client() -> Optional[Client]:
    """Initialize Supabase client lazily; returns None if credentials are absent."""
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client

    url = os.getenv("SUPABASE_URL")
    key = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not url or not key:
        return None

    _supabase_client = create_client(url, key)
    return _supabase_client


def generate_embedding(text: str) -> Optional[List[float]]:
    """Generate a normalized 768-dim embedding using Gemini Embedding 2."""
    try:
        client = _get_genai_client()
        result = client.models.embed_content(
            model=EMBEDDING_MODEL,
            contents=text,
            config=types.EmbedContentConfig(output_dimensionality=EMBEDDING_DIMENSIONS),
        )
        return list(result.embeddings[0].values)
    except Exception as e:
        print(f"[AegisGate Cache] Embedding failed (failing open): {e}")
        return None


def lookup_semantic_cache(
    embedding: List[float],
    app_id: str,
    threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
) -> Optional[Dict[str, Any]]:
    """Search Supabase pgvector for a semantically matching cached response."""
    sb = get_supabase_client()
    if sb is None:
        return None

    try:
        result = sb.rpc(
            "match_semantic_cache",
            {
                "query_embedding": embedding,
                "p_app_id": app_id,
                "match_threshold": threshold,
                "match_count": 1,
            },
        ).execute()
        rows = result.data or []
        return rows[0] if rows else None
    except Exception as e:
        print(f"[AegisGate Cache] Lookup failed (failing open): {e}")
        return None


def store_semantic_cache(
    app_id: str,
    sanitized_prompt: str,
    embedding: List[float],
    response_text: str,
    model_used: str,
    estimated_cost_usd: float,
) -> None:
    """Persist a sanitized prompt/response pair and its embedding in Supabase."""
    sb = get_supabase_client()
    if sb is None:
        return

    try:
        sb.table("semantic_cache").insert(
            {
                "app_id": app_id,
                "prompt_text": sanitized_prompt,
                "embedding": embedding,
                "response_text": response_text,
                "model_used": model_used,
                "estimated_cost_usd": estimated_cost_usd,
            }
        ).execute()
    except Exception as e:
        print(f"[AegisGate Cache] Store failed: {e}")


def increment_cache_hit(cache_id: int) -> None:
    """Atomically increment hit_count for a matched cache entry."""
    sb = get_supabase_client()
    if sb is None:
        return

    try:
        sb.rpc("increment_cache_hit", {"cache_id": cache_id}).execute()
    except Exception as e:
        print(f"[AegisGate Cache] Hit counter update failed: {e}")


def log_gateway_event(payload: Dict[str, Any]) -> None:
    """Record a telemetry row in Supabase without interrupting request serving."""
    sb = get_supabase_client()
    if sb is None:
        return

    try:
        sb.table("gateway_logs").insert(payload).execute()
    except Exception as e:
        print(f"[AegisGate Telemetry] Log insert failed: {e}")


def get_gateway_stats(app_id: Optional[str] = None) -> Dict[str, Any]:
    """Aggregate live gateway observability metrics from telemetry logs."""
    sb = get_supabase_client()
    if sb is None:
        return {"connected": False, "error": "Supabase credentials not configured"}

    try:
        query = sb.table("gateway_logs").select(
            "status, pii_redacted, latency_ms, estimated_cost_usd, estimated_cost_saved_usd, cache_hit"
        )
        if app_id:
            query = query.eq("app_id", app_id)

        rows = query.execute().data or []
        total = len(rows)
        cache_hits = sum(1 for r in rows if r.get("cache_hit"))
        allowed_llm = sum(1 for r in rows if r.get("status") == "ALLOWED")
        blocked = sum(1 for r in rows if r.get("status") == "BLOCKED")
        errors = sum(1 for r in rows if r.get("status") == "ERROR")
        pii_events = sum(1 for r in rows if r.get("pii_redacted"))

        eligible_requests = cache_hits + allowed_llm
        hit_rate = round((cache_hits / eligible_requests) * 100, 2) if eligible_requests else 0.0

        avg_latency = (
            round(sum(float(r.get("latency_ms") or 0) for r in rows) / total, 2) if total else 0.0
        )
        cache_latencies = [float(r.get("latency_ms") or 0) for r in rows if r.get("cache_hit")]
        llm_latencies = [float(r.get("latency_ms") or 0) for r in rows if r.get("status") == "ALLOWED"]

        return {
            "connected": True,
            "total_requests": total,
            "llm_requests": allowed_llm,
            "cache_hits": cache_hits,
            "cache_hit_rate_pct": hit_rate,
            "blocked_attacks": blocked,
            "errors": errors,
            "pii_redaction_events": pii_events,
            "avg_latency_ms": avg_latency,
            "avg_cache_latency_ms": round(sum(cache_latencies) / len(cache_latencies), 2)
            if cache_latencies
            else 0.0,
            "avg_llm_latency_ms": round(sum(llm_latencies) / len(llm_latencies), 2)
            if llm_latencies
            else 0.0,
            "total_cost_usd": round(sum(float(r.get("estimated_cost_usd") or 0) for r in rows), 8),
            "total_cost_saved_usd": round(
                sum(float(r.get("estimated_cost_saved_usd") or 0) for r in rows), 8
            ),
        }
    except Exception as e:
        return {"connected": False, "error": str(e)}


def get_recent_logs(limit: int = 20, app_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Fetch the most recent telemetry and security audit logs."""
    sb = get_supabase_client()
    if sb is None:
        return []

    try:
        query = (
            sb.table("gateway_logs")
            .select(
                "id, created_at, app_id, status, pii_redacted, sanitized_prompt, "
                "model_used, latency_ms, estimated_cost_usd, estimated_cost_saved_usd, "
                "cache_hit, similarity_score, failover_triggered, reason"
            )
            .order("created_at", desc=True)
            .limit(min(max(limit, 1), 100))
        )
        if app_id:
            query = query.eq("app_id", app_id)

        return query.execute().data or []
    except Exception as e:
        print(f"[AegisGate Telemetry] Log fetch failed: {e}")
        return []
