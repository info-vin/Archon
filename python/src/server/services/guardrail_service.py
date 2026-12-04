import re
from typing import NamedTuple

from ..config.logfire_config import get_logger

logger = get_logger(__name__)


class GuardrailResultDTO(NamedTuple):
    is_valid: bool
    error_message: str | None = None


class GuardrailService:
    """
    Service for validating AI inputs and auditing AI outputs.
    Acts as a safety layer to prevent hallucinations, profanity, or policy violations.
    """

    # Basic keyword blocklist (In a real app, this might come from DB or external service)
    FORBIDDEN_KEYWORDS: set[str] = {
        "competitor_x",
        "illegal",
        "confidential",
        "internal_only",
        "password",
        "secret",
        "hack",
        "exploit",
    }

    @classmethod
    def validate_input(cls, text: str) -> GuardrailResultDTO:
        """
        Check if the input text contains any forbidden keywords.
        Returns: GuardrailResultDTO(is_valid, error_message)
        """
        if not text:
            return GuardrailResultDTO(True, None)

        text_lower = text.lower()
        for word in cls.FORBIDDEN_KEYWORDS:
            if word in text_lower:
                logger.warning(f"Guardrail: Input blocked due to forbidden keyword '{word}'")

                # Log to Ethics Table (Fire and forget)
                try:
                    from ..repositories.base_repository import BaseRepository
                    from ..utils import get_supabase_client

                    supabase = get_supabase_client()
                    base_repo = BaseRepository(supabase)
                    base_repo.execute_query(
                        supabase.table("archon_ethics_events").insert( # 合法
                            {
                                "severity": "high",
                                "event_type": "policy_violation",
                                "description": f"Input contained forbidden keyword: {word}",
                                "raw_input": text,
                                "created_at": "now()",
                            }
                        ),
                        error_context="Failed to log ethics event"
                    )
                except Exception as e:
                    logger.error(f"Failed to log ethics event: {e}")

                return GuardrailResultDTO(False, f"Input contains forbidden keyword: {word}")

        return GuardrailResultDTO(True, None)

    @classmethod
    def audit_output(cls, generated_text: str, context_text: str = "") -> GuardrailResultDTO:
        """
        Audit the generated text for quality issues (e.g., hallucinations).
        For Phase 4.5, we implement a basic heuristic check.

        Future: Use a lighter LLM (e.g., gpt-3.5-turbo) to verify facts against context.
        """
        if not generated_text:
            return GuardrailResultDTO(False, "Generated text is empty.")

        # Basic Check: If context is provided, ensure at least some overlap?
        # This is tricky for creative writing.
        # For now, we enforce a length check and ensure no "I am an AI" leakage if tone is professional.

        if "i am an ai language model" in generated_text.lower():
            logger.warning("Guardrail: Output blocked due to AI disclosure leakage")

            # Log to Ethics Table
            try:
                from ..repositories.base_repository import BaseRepository
                from ..utils import get_supabase_client

                supabase = get_supabase_client()
                base_repo = BaseRepository(supabase)
                base_repo.execute_query(
                    supabase.table("archon_ethics_events").insert( # 合法
                        {
                            "severity": "medium",
                            "event_type": "hallucination",
                            "description": "AI Output contained generic disclosure (potential hallucination/leakage)",
                            "raw_input": generated_text[:500],  # Store partial output
                            "created_at": "now()",
                        }
                    ),
                    error_context="Failed to log ethics event"
                )
            except Exception as e:
                logger.error(f"Failed to log ethics event: {e}")

            return GuardrailResultDTO(False, "Output contains generic AI disclosure.")

        return GuardrailResultDTO(True, None)

    @classmethod
    def find_red_flags(cls, text: str, forbidden_terms: str | list[str] | None = None) -> list[str]:
        """Return deduplicated forbidden/internal terms detected in text (case-insensitive)."""
        if not text:
            return []
        if forbidden_terms is None:
            from ..schemas.settings import NotificationConfig

            raw_terms: str | list[str] = NotificationConfig().blog_forbidden_terms
        else:
            raw_terms = forbidden_terms

        terms = (
            [t.strip() for t in raw_terms.split(",") if t.strip()]
            if isinstance(raw_terms, str)
            else [str(t).strip() for t in raw_terms if str(t).strip()]
        )
        text_lower = text.lower()
        found: list[str] = []
        seen: set[str] = set()
        for term in terms:
            key = term.lower()
            if key not in seen and key in text_lower:
                seen.add(key)
                found.append(term)
        return found

    @classmethod
    def find_b2b_quality_issues(
        cls,
        text: str,
        *,
        context_text: str = "",
        forbidden_terms: str | list[str] | None = None,
        max_chars: int | None = None,
    ) -> list[str]:
        """Deterministic B2B quality check: red flags, ungrounded percentages, leaked labels, and length."""
        issues: list[str] = []
        flags = cls.find_red_flags(text, forbidden_terms)
        if flags:
            issues.append(f"禁用詞：{', '.join(flags)}")
        ctx_pcts = {re.sub(r"\s+", "", p) for p in re.findall(r"\d+(?:\.\d+)?\s*%", context_text or "")}
        text_pcts = [
            p for p in re.findall(r"\d+(?:\.\d+)?\s*%", text or "") if re.sub(r"\s+", "", p) not in ctx_pcts
        ]
        if text_pcts:
            issues.append(f"未經來源佐證之百分比：{', '.join(dict.fromkeys(text_pcts))}")
        leaked = [lbl for lbl in ("(Problem)", "(Agitation)", "(Solution)", "(CTA)") if lbl.lower() in (text or "").lower()]
        if leaked:
            issues.append(f"暴露寫作框架標籤：{', '.join(leaked)}")
        if max_chars is not None and len((text or "").strip()) > max_chars:
            issues.append(f"字數超過 {max_chars} 字上限（目前 {len((text or '').strip())} 字）")
        return issues
