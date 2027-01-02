"""Structured JSON schema, strict parser, and redacted diagnostics for ALICE_LEAD_JUDGE."""

from __future__ import annotations

import json
import math
import re
from enum import StrEnum
from typing import Any, Literal

from google.genai import types
from pydantic import BaseModel, Field


class LeadRoleLevel(StrEnum):
    ARCHITECT_LEAD = "architect_lead"
    IC_EXECUTOR = "ic_executor"
    UNKNOWN = "unknown"


class LeadTechDepth(StrEnum):
    SYSTEM_ARCHITECTURE = "system_architecture"
    SHALLOW_GLUE = "shallow_glue"
    UNKNOWN = "unknown"


class LeadJudgeOutputSchema(BaseModel):
    """Gemini structured output schema matching ALICE_LEAD_JUDGE_DEFAULT prompt contract."""

    category: Literal["A", "B", "C", "X"]  # 合法
    confidence: float
    role_level: LeadRoleLevel
    tech_depth: LeadTechDepth
    reason: str


class LeadJudgeResult(BaseModel):
    """Structured Layer-2 LLM classification result with non-compensatory rubric dimensions."""

    category: Literal["A", "B", "C", "X"] = "X"  # 合法
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""
    role_level: LeadRoleLevel = LeadRoleLevel.UNKNOWN
    tech_depth: LeadTechDepth = LeadTechDepth.UNKNOWN
    veto_reason: str | None = None
    is_technical_failure: bool = False
    error_code: str | None = None
    error_detail: str | None = None
    diagnostics: dict[str, Any] | None = None
    has_unknown_side_effect: bool = False

    @property
    def effective_veto_reason(self) -> str | None:
        if self.veto_reason:
            return self.veto_reason
        if self.role_level == LeadRoleLevel.IC_EXECUTOR:
            return f"role_level:{LeadRoleLevel.IC_EXECUTOR.value}"
        if self.tech_depth == LeadTechDepth.SHALLOW_GLUE:
            return f"tech_depth:{LeadTechDepth.SHALLOW_GLUE.value}"
        return None

    @property
    def is_qualified(self) -> bool:
        return self.category in ("A", "B") and self.effective_veto_reason is None


def build_alice_lead_judge_config() -> types.GenerateContentConfig:
    """Build dedicated Gemini JSON MIME + structured schema config for ALICE_LEAD_JUDGE."""
    return types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=LeadJudgeOutputSchema,
    )


def _normalize_finish_reason(raw_reason: Any) -> str:
    if raw_reason is None:
        return "unknown"
    name = getattr(raw_reason, "name", None)
    if isinstance(name, str) and name.strip():
        return name.strip()
    val = getattr(raw_reason, "value", None)
    if isinstance(val, str) and val.strip():
        return val.strip()
    text = str(raw_reason).strip()
    return text[:48] if text else "unknown"


def _safe_nonneg_int(val: Any) -> int | None:
    return val if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else None


def extract_response_diagnostics(response: Any, raw_text: str | None) -> dict[str, Any]:
    """Extract redacted structural metadata from a Gemini response without echoing raw model text."""
    candidates = getattr(response, "candidates", None) if response is not None else None
    cand_list = list(candidates) if isinstance(candidates, (list, tuple)) else []
    finish_reason = _normalize_finish_reason(getattr(cand_list[0], "finish_reason", None)) if cand_list else "unknown"
    meta = getattr(response, "usage_metadata", None) if response is not None else None
    text = raw_text if isinstance(raw_text, str) else ""
    stripped = text.strip()
    return {
        "finish_reason": finish_reason,
        "candidate_count": len(cand_list),
        "raw_len": len(text),
        "stripped_len": len(stripped),
        "has_fence": "```" in text,
        "starts_with_brace": stripped.startswith("{"),
        "ends_with_brace": stripped.endswith("}"),
        "input_tokens": _safe_nonneg_int(getattr(meta, "prompt_token_count", None)) if meta is not None else None,
        "output_tokens": _safe_nonneg_int(getattr(meta, "candidates_token_count", None)) if meta is not None else None,
    }


def _sanitize_parser_msg(msg: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_ .:/()-]", "", str(msg or "")).strip()
    return cleaned[:80] if cleaned else "decode_error"


def format_safe_error_detail(error_code: str, diagnostics: dict[str, Any] | None = None) -> str:
    """Render a compact, redacted diagnostic summary safe for lead_receipt_items.error_detail."""
    diag = diagnostics or {}
    parts: list[str] = [f"code={error_code}"]
    if diag.get("finish_reason") is not None:
        parts.append(f"finish_reason={diag['finish_reason']}")
    if diag.get("raw_len") is not None:
        parts.append(f"raw_len={diag['raw_len']}")
    if diag.get("starts_with_brace") is not None:
        parts.append(f"starts_brace={str(bool(diag['starts_with_brace'])).lower()}")
    if diag.get("ends_with_brace") is not None:
        parts.append(f"ends_brace={str(bool(diag['ends_with_brace'])).lower()}")
    if diag.get("has_fence") is not None:
        parts.append(f"fence={str(bool(diag['has_fence'])).lower()}")
    if diag.get("parse_error"):
        parts.append(f"parse_error={_sanitize_parser_msg(str(diag['parse_error']))}")
    if diag.get("parse_pos") is not None:
        parts.append(f"pos={diag['parse_pos']}")
    if diag.get("parse_lineno") is not None and diag.get("parse_colno") is not None:
        parts.append(f"line={diag['parse_lineno']} col={diag['parse_colno']}")
    if diag.get("output_tokens") is not None:
        parts.append(f"out_tokens={diag['output_tokens']}")
    return " ".join(parts)[:300]


def _tech_fail_result(
    reason: str,
    error_code: str,
    *,
    diagnostics: dict[str, Any] | None = None,
) -> LeadJudgeResult:
    safe_diag = dict(diagnostics) if isinstance(diagnostics, dict) else {}
    return LeadJudgeResult(
        category="X",
        confidence=0.0,
        reason=reason,
        is_technical_failure=True,
        error_code=error_code,
        error_detail=format_safe_error_detail(error_code, safe_diag),
        diagnostics=safe_diag or None,
    )


def _base_text_diagnostics(raw: str | None, response_diagnostics: dict[str, Any] | None) -> dict[str, Any]:
    text = raw if isinstance(raw, str) else ""
    stripped = text.strip()
    diag: dict[str, Any] = {
        "raw_len": len(text),
        "stripped_len": len(stripped),
        "has_fence": "```" in text,
        "starts_with_brace": stripped.startswith("{"),
        "ends_with_brace": stripped.endswith("}"),
    }
    if isinstance(response_diagnostics, dict):
        diag.update(response_diagnostics)
    return diag


def parse_judge_response(
    raw: str | None,
    *,
    response_diagnostics: dict[str, Any] | None = None,
) -> LeadJudgeResult:
    """Parse structured JSON output from ALICE_LEAD_JUDGE with redacted technical diagnostics."""
    diag = _base_text_diagnostics(raw, response_diagnostics)
    if not raw or not raw.strip():
        return _tech_fail_result("Empty judge response", "judge_empty_response", diagnostics=diag)

    text = raw.strip()
    fence_match = re.fullmatch(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    candidate = fence_match.group(1) if fence_match else text
    if not candidate.startswith("{"):
        return _tech_fail_result("Unparseable non-object judge output", "judge_non_object_json", diagnostics=diag)

    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        diag.update(
            parse_error=_sanitize_parser_msg(exc.msg),
            parse_pos=exc.pos,
            parse_lineno=exc.lineno,
            parse_colno=exc.colno,
        )
        return _tech_fail_result("Unparseable invalid JSON judge output", "judge_invalid_json", diagnostics=diag)
    except Exception as exc:
        diag["parse_error"] = type(exc).__name__
        return _tech_fail_result("Unparseable invalid JSON judge output", "judge_invalid_json", diagnostics=diag)

    if not isinstance(data, dict):
        return _tech_fail_result("Unparseable non-object JSON judge output", "judge_non_object_json", diagnostics=diag)

    raw_cat = data.get("category")
    cat = str(raw_cat).strip().upper() if raw_cat is not None else ""
    if not cat:
        return _tech_fail_result("Missing judge category", "judge_missing_category", diagnostics=diag)
    if cat not in ("A", "B", "C", "X"):
        return _tech_fail_result("Unknown judge category", "judge_unknown_category", diagnostics=diag)

    role_raw = str(data.get("role_level", LeadRoleLevel.UNKNOWN.value)).strip().lower()
    try:
        role_level = LeadRoleLevel(role_raw)
    except ValueError:
        role_level = LeadRoleLevel.UNKNOWN
    depth_raw = str(data.get("tech_depth", LeadTechDepth.UNKNOWN.value)).strip().lower()
    try:
        tech_depth = LeadTechDepth(depth_raw)
    except ValueError:
        tech_depth = LeadTechDepth.UNKNOWN

    raw_conf_val = data.get("confidence", 0.0)
    if isinstance(raw_conf_val, bool):
        return _tech_fail_result("Invalid bool confidence", "judge_invalid_confidence", diagnostics=diag)
    try:
        raw_conf = float(raw_conf_val)
    except (TypeError, ValueError):
        return _tech_fail_result("Non-numeric confidence", "judge_invalid_confidence", diagnostics=diag)
    if not math.isfinite(raw_conf) or not (0.0 <= raw_conf <= 1.0):
        return _tech_fail_result("Out-of-range or non-finite confidence", "judge_invalid_confidence", diagnostics=diag)

    reason = str(data.get("reason") or "").strip() or "No reason provided"
    veto_reason: str | None = None
    if role_level == LeadRoleLevel.IC_EXECUTOR:
        veto_reason = f"role_level:{LeadRoleLevel.IC_EXECUTOR.value}"
    elif tech_depth == LeadTechDepth.SHALLOW_GLUE:
        veto_reason = f"tech_depth:{LeadTechDepth.SHALLOW_GLUE.value}"
    return LeadJudgeResult(
        category=cat,  # type: ignore[arg-type]
        confidence=raw_conf,
        reason=reason,
        role_level=role_level,
        tech_depth=tech_depth,
        veto_reason=veto_reason,
        is_technical_failure=False,
    )
