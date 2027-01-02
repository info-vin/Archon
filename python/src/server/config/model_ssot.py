"""
Model SSOT (Single Source of Truth) for Archon.
Physically aligns system-wide model identifiers with Google GenAI SDK requirements.
(Updated: 2026-04-21 based on Official Deprecation Docs)
Models optimized for Free Tier compatibility.
"""

SYSTEM_MODELS = {
    # Gemini 3.5 Flash-Lite: Fast Free Tier text & reasoning model (verified 0.68s)
    "DEFAULT_TEXT": "models/gemini-3.5-flash-lite",
    # Gemini 2.5 Flash-Lite: Verified Free Tier model supporting GoogleSearch() grounding
    "GROUNDING_TEXT": "models/gemini-2.5-flash-lite",
    # Gemini 3.5 Flash-Lite: Reasoning & Pro Tasks
    "DEFAULT_PRO": "models/gemini-3.5-flash-lite",
    # Gemini 3.6 Flash: Executive Supervisor Decision Brain (5 RPM / 20 RPD)
    "SUPERVISOR_MODEL": "models/gemini-3.6-flash",
    # Gemini Decision 2: Closed-set classification & routing (200 RPM / 10K RPD, 0 output tokens)
    "DECISION_MODEL": "models/gemini-decision-2",
    # Image Models (Requires Billing for API, MarketingService uses internal fallback)
    "IMAGE_GEN": "models/gemini-3.1-flash-image-preview",
    # TTS Model (verified GA model)
    "TTS_MODEL": "models/gemini-3.8-flash-lite-tts",
    # Legacy Alignment (Kept per User Request - Deprecates July 2026)
    "EMBEDDING": "models/gemini-embedding-001",
    # Tier-2/3 Fallback Models (SSOT for ResilientCompletions)
    "HF_FALLBACK_MODEL": "google/gemma-2-2b-it",
    "OLLAMA_FALLBACK_MODEL": "gemma3",
    "OFFLINE_EMBEDDING": "all-MiniLM-L6-v2",
}

# Default USD pricing per 1M tokens (overridden at runtime by ENV / DB TOKEN_PRICING_JSON)
DEFAULT_TOKEN_PRICING: dict[str, dict[str, float]] = {
    "gpt-4o": {"input": 2.50, "output": 10.00},
    "gpt-4o-mini": {"input": 0.15, "output": 0.60},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40},
    "gemini-3.1-pro-preview": {"input": 1.25, "output": 5.00},
    "gemini-3.1-flash": {"input": 0.10, "output": 0.40},
    "gemini-3.1-flash-lite": {"input": 0.05, "output": 0.20},
    "gemini-3.5-flash": {"input": 1.50, "output": 9.00},
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50},
    "gemini-3.6-flash": {"input": 0.30, "output": 2.50},
    "gemini-decision-1": {"input": 0.10, "output": 0.00},
    "gemini-decision-2": {"input": 0.10, "output": 0.00},
    "gemini-3.8-flash-lite-tts": {"input": 0.10, "output": 0.40},
    "gemini-3.1-flash-tts-preview": {"input": 0.10, "output": 0.40},
    "text-embedding-004": {"input": 0.02, "output": 0.00},
    "ollama": {"input": 0.00, "output": 0.00},
}

DEFAULT_MODEL_LATENCY_MS = 150
DEFAULT_NETWORK_CHECK_IP = "8.8.8.8"

export_TARGET_MODELS = [
    {"key": "DEFAULT_TEXT", "agent": "General Text", "provider": "google"},
    {"key": "SUPERVISOR_MODEL", "agent": "Supervisor (Decision)", "provider": "google"},
    {"key": "IMAGE_GEN", "agent": "Marketing (Imagen)", "provider": "google"},
    {"key": "DEFAULT_PRO", "agent": "Reasoning & Coding", "provider": "google"},
    {"key": "EMBEDDING", "agent": "Knowledge (Embedding)", "provider": "google"},
]

def get_target_models() -> list[dict]:
    """Returns the monitoring target models using current paths."""
    targets = []
    for t in export_TARGET_MODELS:
        targets.append({
            "id": get_model_path(t["key"]).replace("models/", ""),
            "agent": t["agent"],
            "provider": t["provider"]
        })
    return targets


def get_model_path(key: str, default: str = "DEFAULT_TEXT") -> str:
    """Returns the full physical path (e.g. models/...) for a given model key."""
    # Logic: Fallback to dictionary indexing to satisfy MyPy's str return guarantee
    path = SYSTEM_MODELS.get(key) or SYSTEM_MODELS[default]
    return str(path)

def get_active_fallback(key: str, available_models: list[str]) -> str:
    """
    Returns an active fallback model if the default one is not in available_models.
    Prioritizes Free Tier models (flash-lite).
    """
    default_model = SYSTEM_MODELS.get(key) or SYSTEM_MODELS["DEFAULT_TEXT"]
    default_name = default_model.replace("models/", "")

    if default_name in available_models:
        return default_model

    # Fallback logic: Find any available flash-lite model (Free Tier priority)
    for model in available_models:
        if "flash-lite" in model:
            return f"models/{model}"

    # Find any available flash model
    for model in available_models:
        if "flash" in model:
            return f"models/{model}"

    # Fallback to whatever is available
    if available_models:
        return f"models/{available_models[0]}"

    return default_model

MODEL_TIER_DELAYS = {
    "lite": 4.5,
    "pro": 32.0,
    "embedding": 0.5,
}

def get_delay_for_model(model_name: str) -> float:
    """Returns the physical throttling delay required for a specific model."""
    model_lower = model_name.lower()
    if "lite" in model_lower:
        return MODEL_TIER_DELAYS["lite"]
    if "embedding" in model_lower:
        return MODEL_TIER_DELAYS.get("embedding", 0.5)
    return MODEL_TIER_DELAYS["pro"]
