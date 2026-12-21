"""Deterministic invariant tests directly targeting production Python SSOT contracts.

Replaces the retired regex-based ``test_lean_model_alignment.py`` so every
invariant executes directly against live production code without spec drift.
"""

import inspect
from unittest.mock import MagicMock

import pytest

from src.server.middleware.budget_guard import BudgetGuardMiddleware
from src.server.services.contact_verifier import verify_contact_fields_against_page
from src.server.services.marketing.lead_lifecycle_service import LeadLifecycleService
from src.server.services.search.base_search_strategy import SIMILARITY_THRESHOLD
from src.server.services.shared_constants import LeadStatusEnum


def test_python_rag_threshold_alignment() -> None:
    """Default RAG similarity threshold remains hardened at 0.30."""
    assert SIMILARITY_THRESHOLD == 0.30, f"Hardened RAG SIMILARITY_THRESHOLD should be 0.30, found {SIMILARITY_THRESHOLD}"


def test_python_budget_limit_default_alignment() -> None:
    """Default budget guard fallback remains 10.0 USD."""
    source = inspect.getsource(BudgetGuardMiddleware)
    assert "budget_limit = 10.0" in source, "Default budget limit fallback in middleware should be 10.0 USD"


@pytest.mark.parametrize("status", [s.value for s in LeadStatusEnum])
def test_lead_lifecycle_accepts_every_canonical_enum_status(status: str) -> None:
    """Every canonical LeadStatusEnum value is accepted idempotently (case/whitespace insensitive)."""
    assert LeadLifecycleService.normalize_status(f"  {status.upper()}  ") == status


@pytest.mark.parametrize(
    ("raw_alias", "expected"),
    [
        ("lost", LeadStatusEnum.ARCHIVED.value),
        ("LOST", LeadStatusEnum.ARCHIVED.value),
        ("won", LeadStatusEnum.CONVERTED.value),
        ("WON", LeadStatusEnum.CONVERTED.value),
    ],
)
def test_lead_lifecycle_normalizes_legacy_aliases(raw_alias: str, expected: str) -> None:
    assert LeadLifecycleService.normalize_status(raw_alias) == expected


@pytest.mark.parametrize("invalid_status", ["", "   ", "pending_fake", "deleted", "open"])
def test_lead_lifecycle_rejects_invalid_statuses(invalid_status: str) -> None:
    with pytest.raises(ValueError, match="Invalid leads status"):
        LeadLifecycleService.normalize_status(invalid_status)


def test_archive_closed_104_urls_only_targets_qualified_status() -> None:
    """Invariant: closing a 104 job posting can never overwrite contacted/converted/dormant leads."""
    mock_sb = MagicMock()
    svc = LeadLifecycleService(mock_sb, execute_query_fn=lambda _q, _ctx: (True, {"data": []}))
    svc.archive_closed_104_urls(["https://www.104.com.tw/job/abc12"])
    mock_sb.table.return_value.update.return_value.eq.assert_called_once_with("status", LeadStatusEnum.QUALIFIED.value)


@pytest.mark.parametrize(
    ("page_text", "phone", "email"),
    [
        ("", "02-8227-6000", "support@toward.com"),
        ("Welcome to our site", "02-8227-6000", "fake@hallucination.example"),
        ("Call 12345", "12345", "short@no-phone.example"),
    ],
)
def test_contact_verifier_never_emits_unverified_contact(page_text: str, phone: str, email: str) -> None:
    """Invariant: phone/email absent from HTTP 200 page text must never pass verification."""
    out_phone, out_email = verify_contact_fields_against_page(page_text, phone, email)
    assert out_phone is None
    assert out_email is None


def test_lead_to_pitch_trajectory_preserves_verified_contact_fields() -> None:
    """Trajectory invariant: verified contact/website fields flow intact into SalesPitchGenerator context."""
    from src.server.services.marketing.sales_pitch import PITCH_CONTEXT_FIELDS, build_pitch_context

    lead = {
        "location": "新北市中和區",
        "salary": "面議",
        "contact_name": "陳先生",
        "contact_phone": "02-8227-6000",
        "contact_email": "support@toward.com",
        "industry": "半導體製造業",
        "company_employees": "300人",
        "company_website": "https://www.relay.com.tw/",
        "identified_need": "ERP/MES RAG integration",
    }
    ctx = build_pitch_context(lead)
    assert set(ctx.keys()) == {key for _, key in PITCH_CONTEXT_FIELDS}
    assert ctx["contact_phone"] == "02-8227-6000"
    assert ctx["contact_email"] == "support@toward.com"
    assert ctx["company_website"] == "https://www.relay.com.tw/"
