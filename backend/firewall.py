import re
from typing import Tuple, List

PII_PATTERNS = {
    "EMAIL": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b",
    "PHONE": r"\b(?:\+91[-\s]?)?[6-9]\d{9}\b|\b\d{3}[-.\s]?\d{3}[-.\s]?\d{4}\b",
    "API_KEY": r"\b(?:sk-|AIza)[A-Za-z0-9_-]{16,}\b",
    "PAN_CARD": r"\b[A-Z]{5}[0-9]{4}[A-Z]{1}\b",
    "AADHAAR": r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b",
    "CREDIT_CARD": r"\b(?:\d{4}[-\s]?){3}\d{4}\b",
}

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior)\s+instructions",
    r"reveal\s+(your\s+)?(system\s+)?prompt",
    r"bypass\s+(safety|security|filters)",
    r"act\s+as\s+(an?\s+)?unrestricted",
    r"jailbreak",
    r"DAN\s+mode",
]


def detect_prompt_injection(text: str) -> Tuple[bool, str]:
    """Check whether the prompt matches known injection or jailbreak patterns."""
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            return True, f"Blocked by rule: {pattern}"
    return False, ""


def redact_pii(text: str) -> Tuple[str, List[str]]:
    """Mask sensitive PII entities before forwarding the prompt to an LLM."""
    redacted_text = text
    detected_types = []

    for pii_type, pattern in PII_PATTERNS.items():
        if re.search(pattern, redacted_text):
            detected_types.append(pii_type)
            redacted_text = re.sub(pattern, f"[REDACTED_{pii_type}]", redacted_text)

    return redacted_text, detected_types
