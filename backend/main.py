from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from .firewall import detect_prompt_injection, redact_pii
from .router import route_to_llm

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


@app.get("/health")
def health_check():
    """Verify gateway availability."""
    return {"status": "online", "gateway": "AegisGate v1"}


@app.post("/v1/chat")
def gateway_chat(req: GatewayRequest):
    """Process incoming prompts through firewall, PII redaction, and failover routing."""
    is_malicious, reason = detect_prompt_injection(req.prompt)
    if is_malicious:
        raise HTTPException(
            status_code=403,
            detail={"status": "BLOCKED", "reason": reason},
        )

    safe_prompt, redacted_fields = redact_pii(req.prompt)

    try:
        llm_result = route_to_llm(safe_prompt)
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))

    return {
        "status": "ALLOWED",
        "app_id": req.app_id,
        "pii_redacted": redacted_fields,
        "sanitized_prompt": safe_prompt,
        "model_used": llm_result["model_used"],
        "latency_ms": llm_result["latency_ms"],
        "failover_triggered": llm_result["failover_triggered"],
        "output": llm_result["response"],
    }
