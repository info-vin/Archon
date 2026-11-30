# python/src/server/services/llm/hybrid_router.py

import json
import re
import time
from typing import Any, cast

from ...config.logfire_config import get_logger

logger = get_logger(__name__)

class HybridRouter:
    """Routes LLM inference queries between Tier 1 (Cloud) and Tier 3 (Local Ollama)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[str | None, float]] = {}
        self._cache_ttl = 60  # seconds

    def _get_setting_cached(self, key: str, default: str | None = None) -> str | None:
        now = time.time()
        if key in self._cache:
            val, timestamp = self._cache[key]
            if now - timestamp < self._cache_ttl:
                return val

        try:
            from src.server.services.settings_service import SettingsService
            new_val = SettingsService().get_setting(key, default)
            val_str: str | None = str(new_val) if new_val is not None else None
            self._cache[key] = (val_str, now)
            return val_str
        except Exception as e:
            logger.error(f"Failed to fetch setting {key}: {e}")
            return default

    def evaluate_complexity(self, proof_context: str) -> int:
        """Estimates AST complexity / proof size.

        A simple robust heuristic:
        - Word count * 2
        - Occurrences of keywords (theorem, lemma, induction, cases, simp, rw, have, show) * 10
        - Length of hypotheses and goals.
        """
        if not proof_context:
            return 0

        words = proof_context.split()
        score = len(words) * 2

        keywords = ["theorem", "lemma", "induction", "cases", "simp", "rw", "have", "show", "exact", "apply"] # 合法
        for kw in keywords:
            score += proof_context.lower().count(kw) * 10

        return score

    def should_escalate_to_cloud(self, proof_context: str, retry_count: int = 0, threshold: int = 150) -> bool:
        """Determines if the request should be outsourced to cloud (Tier 1)."""
        # Rule 1: Too many retries (K >= 2)
        if retry_count >= 2:
            logger.info(f"Escalation Triggered: retry_count ({retry_count}) >= 2")
            return True

        # Rule 2: Proof complexity threshold exceeded (S >= threshold)
        complexity = self.evaluate_complexity(proof_context)
        if complexity >= threshold:
            logger.info(f"Escalation Triggered: AST complexity ({complexity}) >= {threshold}")
            return True

        # Rule 3: Local hardware is extremely slow (latency_ms > DEFAULT_MODEL_LATENCY_MS * 2)
        from src.server.config.model_ssot import DEFAULT_MODEL_LATENCY_MS
        try:
            latency_str = self._get_setting_cached("local_inference_latency_ms", str(DEFAULT_MODEL_LATENCY_MS))
            if latency_str:
                latency_ms = float(latency_str)
                if latency_ms > DEFAULT_MODEL_LATENCY_MS * 2:
                    logger.info(f"Escalation Triggered: Local inference latency is too high ({latency_ms}ms)")
                    return True
        except Exception as e:
            logger.error(f"Failed to parse local inference latency: {e}")

        return False

    def is_query_simple_and_offline(self, messages: list) -> bool:
        """Determines if a chat query is simple and offline-compatible.

        Rules:
        - Word count < 50
        - Absence of online or complex task keywords (e.g. crawl, search, fetch, live, latest, realtime, google, news, code, 寫程式)
        - The local model must be available in the hardware capability matrix.
        """
        # 1. Check if Ollama has available models dynamically via SettingsService (SSOT)
        is_allowed = False
        try:
            models_setting = self._get_setting_cached("ollama_discovered_models")
            allowed_models_setting = self._get_setting_cached("offline_allowed_models", '["qwen", "gemma"]') # 合法

            allowed_models = []
            if allowed_models_setting:
                allowed_models = json.loads(allowed_models_setting)

            if models_setting:
                models_data = json.loads(models_setting)
                models_list = models_data.get("models", [])
                for m in models_list:
                    model_name = m.get("name", "").lower()
                    if any(allowed.lower() in model_name for allowed in allowed_models):
                        is_allowed = True
                        break
        except Exception as e:
            logger.error(f"Failed to check dynamic Ollama capabilities: {e}")

        # If no local model is available, we cannot route to Tier 3
        if not is_allowed:
            return False

        # 2. Extract last user message
        last_user_content = ""
        for m in reversed(messages):
            if isinstance(m, dict):
                role = m.get("role", "")
                content = m.get("content", "") or ""
            else:
                role = getattr(m, "role", "")
                content = getattr(m, "content", "") or ""
            if role == "user":
                last_user_content = content
                break

        if not last_user_content:
            return False

        # 3. Check word count (Simple if < limit)
        words = last_user_content.split()
        word_limit = int(self._get_setting_cached("offline_word_limit", "50") or "50")
        if len(words) >= word_limit:
            return False

        # 4. Check offline keywords
        keywords_str = self._get_setting_cached("online_keywords", '["crawl", "search", "fetch", "live", "latest", "realtime", "google", "news", "code", "寫程式", "程式碼"]')
        online_keywords = json.loads(keywords_str or "[]")
        for kw in online_keywords:
            if kw in last_user_content.lower():
                return False

        return True

hybrid_router = HybridRouter()


def _extract_reasoning_strings(value: Any) -> list[str]:
    """Convert reasoning payload fragments into plain-text strings."""
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, list | tuple | set):
        collected = []
        for item in value:
            collected.extend(_extract_reasoning_strings(item))
        return collected
    if isinstance(value, dict):
        candidates = []
        for key in ("text", "summary", "content", "message", "value", "parts"):
            if value.get(key):
                candidates.extend(_extract_reasoning_strings(value[key]))
        return candidates
    for attr in ("text", "summary", "content", "value"):
        if hasattr(value, attr):
            attr_val = getattr(value, attr)
            if attr_val:
                return _extract_reasoning_strings(attr_val)
    return []


def extract_message_text(choice: Any) -> tuple[str, str, bool]:
    """Extract primary content and reasoning text from a chat completion choice."""
    if not choice:
        return "", "", False
    message = choice.get("message") if isinstance(choice, dict) else getattr(choice, "message", None)
    if not message:
        return "", "", False

    raw_content = message.get("content") if isinstance(message, dict) else getattr(message, "content", "")
    content_text = raw_content.strip() if isinstance(raw_content, str) else ""

    reasoning_fragments = []
    for attr in ("reasoning", "reasoning_details", "reasoning_content"):
        val = message.get(attr) if isinstance(message, dict) else getattr(message, attr, None)
        if val:
            reasoning_fragments.extend(_extract_reasoning_strings(val))

    reasoning_text = "\n".join(f for f in reasoning_fragments if f).strip()

    if content_text and not reasoning_text:
        indicators = ["okay, let's see", "let me think", "analyzing", "breaking this down", "step by step"]
        if any(ind in content_text.lower() for ind in indicators):
            reasoning_text = content_text
            extracted = extract_json_from_reasoning(content_text)
            content_text = extracted if extracted else ""

    if not content_text and reasoning_text:
        content_text = reasoning_text
    return content_text, reasoning_text, bool(reasoning_text)


def extract_json_from_reasoning(reasoning_text: str, context_code: str = "", language: str = "") -> str:
    """Extract JSON content from reasoning text, with synthesis fallback."""
    if not reasoning_text:
        return ""
    json_block_pattern = r"```(?:json)?\s*(\{.*?\})\s*```"
    json_matches = re.findall(json_block_pattern, reasoning_text, re.DOTALL | re.IGNORECASE)
    for match in json_matches:
        try:
            json.loads(match.strip())
            return cast(str, match.strip())
        except Exception:
            continue

    json_pattern = r"\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
    json_matches = re.findall(json_pattern, reasoning_text, re.DOTALL)
    for match in json_matches:
        try:
            parsed = json.loads(match.strip())
            if isinstance(parsed, dict) and any(key in parsed for key in ["example_name", "summary", "name", "title"]):  # 合法
                return cast(str, match.strip())
        except Exception:
            continue
    return synthesize_json_from_reasoning(reasoning_text, context_code, language)


def synthesize_json_from_reasoning(reasoning_text: str, context_code: str = "", language: str = "") -> str:
    """Full-scale original synthesis logic with action and tech patterns."""
    if not reasoning_text and not context_code:
        return ""
    text_lower = reasoning_text.lower() if reasoning_text else ""
    code_lower = context_code.lower() if context_code else ""
    combined = f"{text_lower} {code_lower}"

    action_patterns = [
        (r"\b(?:parse|parsing|parsed)\b", "Parse"),
        (r"\b(?:create|creating|created)\b", "Create"),
        (r"\b(?:analyze|analyzing|analyzed)\b", "Analyze"),
        (r"\b(?:extract|extracting|extracted)\b", "Extract"),
        (r"\b(?:generate|generating|generated)\b", "Generate"),
        (r"\b(?:process|processing|processed)\b", "Process"),
        (r"\b(?:load|loading|loaded)\b", "Load"),
        (r"\b(?:handle|handling|handled)\b", "Handle"),
        (r"\b(?:manage|managing|managed)\b", "Manage"),
        (r"\b(?:build|building|built)\b", "Build"),
        (r"\b(?:define|defining|defined)\b", "Define"),
        (r"\b(?:implement|implementing|implemented)\b", "Implement"),
        (r"\b(?:fetch|fetching|fetched)\b", "Fetch"),
        (r"\b(?:connect|connecting|connected)\b", "Connect"),
        (r"\b(?:validate|validating|validated)\b", "Validate"),
    ]
    tech_patterns = [
        (r"\bjson\b", "JSON"),
        (r"\bapi\b", "API"),
        (r"\bfile\b", "File"),
        (r"\bdata\b", "Data"),
        (r"\bcode\b", "Code"),
        (r"\btext\b", "Text"),
        (r"\bcontent\b", "Content"),
        (r"\bresponse\b", "Response"),
        (r"\brequest\b", "Request"),
        (r"\bconfig\b", "Config"),
        (r"\bllm\b", "LLM"),
        (r"\bmodel\b", "Model"),
        (r"\bexample\b", "Example"),
        (r"\bcontext\b", "Context"),
        (r"\basync\b", "Async"),
        (r"\bfunction\b", "Function"),
        (r"\bclass\b", "Class"),
        (r"\bprint\b", "Output"),
        (r"\breturn\b", "Return"),
    ]

    detected_actions = [a for p, a in action_patterns if re.search(p, combined)]
    detected_techs = [t for p, t in tech_patterns if re.search(p, combined)]

    if detected_actions and detected_techs:
        name = f"{detected_actions[0]} {detected_techs[0]}"
    elif detected_actions:
        name = f"{detected_actions[0]} Code"
    elif detected_techs:
        name = f"Handle {detected_techs[0]}"
    else:
        name = "Code Processing"

    words = name.split()
    if len(words) > 4:
        name = " ".join(words[:4])

    lines = [raw_line.strip() for raw_line in reasoning_text.split("\n") if len(raw_line.strip()) > 10]
    if lines:
        first = lines[0][:100] + "..." if len(lines[0]) > 100 else lines[0]
        action_name = detected_actions[0].lower() if detected_actions else "processing"
        summary = f"Code example showing {action_name} operations. {first}"
    else:
        summary = f"Code example demonstrating {name.lower()} functionality."

    if len(summary) > 300:
        summary = summary[:297] + "..."

    return json.dumps({"example_name": name, "summary": summary})
