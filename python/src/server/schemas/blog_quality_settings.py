"""SSOT configuration for B2B blog quality scoring and approval gating."""

from pydantic import BaseModel, Field


class BlogQualityConfig(BaseModel):
    """Configurable thresholds, weights, and signal vocabularies for B2B blog quality gates."""

    blog_min_send_score: int = Field(default=85, alias="BLOG_MIN_SEND_SCORE")
    blog_max_ungrounded_score: int = Field(default=88, alias="BLOG_MAX_UNGROUNDED_SCORE")
    blog_stub_min_length: int = Field(default=100, alias="BLOG_STUB_MIN_LENGTH")
    blog_min_length: int = Field(default=550, alias="BLOG_MIN_LENGTH")
    blog_max_rewrite_attempts: int = Field(default=1, alias="BLOG_MAX_REWRITE_ATTEMPTS")
    blog_focus_lead_limit: int = Field(default=1, alias="BLOG_FOCUS_LEAD_LIMIT")
    blog_candidate_fallback_limit: int = Field(default=3, alias="BLOG_CANDIDATE_FALLBACK_LIMIT")
    blog_enable_search_grounding: bool = Field(default=True, alias="BLOG_ENABLE_SEARCH_GROUNDING")
    blog_min_arch_hits: int = Field(default=2, alias="BLOG_MIN_ARCH_HITS")
    blog_min_editorial_hits: int = Field(default=3, alias="BLOG_MIN_EDITORIAL_HITS")
    blog_min_negative_hits: int = Field(default=1, alias="BLOG_MIN_NEGATIVE_HITS")
    blog_min_evidence_hits: int = Field(default=2, alias="BLOG_MIN_EVIDENCE_HITS")
    blog_score_stub: int = Field(default=30, alias="BLOG_SCORE_STUB")
    blog_score_short_base: int = Field(default=35, alias="BLOG_SCORE_SHORT_BASE")
    blog_score_short_scale: int = Field(default=15, alias="BLOG_SCORE_SHORT_SCALE")
    blog_score_base: int = Field(default=50, alias="BLOG_SCORE_BASE")
    blog_score_arch_bonus: int = Field(default=15, alias="BLOG_SCORE_ARCH_BONUS")
    blog_score_negative_bonus: int = Field(default=15, alias="BLOG_SCORE_NEGATIVE_BONUS")
    blog_score_grounding_bonus: int = Field(default=8, alias="BLOG_SCORE_GROUNDING_BONUS")
    blog_score_evidence_bonus: int = Field(default=12, alias="BLOG_SCORE_EVIDENCE_BONUS")
    blog_score_violation_penalty: int = Field(default=15, alias="BLOG_SCORE_VIOLATION_PENALTY")
    blog_metric_pattern: str = Field(
        default=r"\d+(?:\.\d+)?\s*(?:%|倍|次|小時|分鐘|天|萬|ms|s)",
        alias="BLOG_METRIC_PATTERN",
    )
    blog_arch_terms: str = Field(
        default=(
            "不汰換,權限隔離,稽核軌跡,人工覆核,異常攔截,只讀,漸進導入,PoC,"
            "API 閘道,中介層,Webhook,事件驅動,冪等,DLQ,RAG,Schema,SSOT,單一事實,降級,Fallback,佇列,稽核,快取"
        ),
        alias="BLOG_ARCH_TERMS",
    )
    blog_enable_eeat_judge: bool = Field(default=True, alias="BLOG_ENABLE_EEAT_JUDGE")
    blog_eeat_weight_expertise: float = Field(default=0.30, alias="BLOG_EEAT_WEIGHT_EXPERTISE")
    blog_eeat_weight_trust: float = Field(default=0.25, alias="BLOG_EEAT_WEIGHT_TRUST")
    blog_eeat_weight_experience: float = Field(default=0.20, alias="BLOG_EEAT_WEIGHT_EXPERIENCE")
    blog_eeat_weight_actionability: float = Field(default=0.15, alias="BLOG_EEAT_WEIGHT_ACTIONABILITY")
    blog_eeat_weight_authority: float = Field(default=0.10, alias="BLOG_EEAT_WEIGHT_AUTHORITY")
    blog_template_leak_terms: str = Field(
        default="負面邊界條件,注意負面邊界,負面邊界：,(Problem),(Agitation),(Solution),(CTA)",
        alias="BLOG_TEMPLATE_LEAK_TERMS",
    )
    blog_negative_boundary_terms: str = Field(
        default="不該,不適合,不建議,不需要,代價,限制,先別,切勿,不要急著,不應,不宜,不適用,暫緩導入",
        alias="BLOG_NEGATIVE_BOUNDARY_TERMS",
    )
    blog_evidence_terms: str = Field(
        default="實測,案例,上線,紀錄,數據",
        alias="BLOG_EVIDENCE_TERMS",
    )
    blog_bluf_markers: str = Field(
        default="重點結論,BLUF,核心結論",
        alias="BLOG_BLUF_MARKERS",
    )
    blog_takeaway_markers: str = Field(
        default="Key Takeaways,核心重點摘要,重點摘要",
        alias="BLOG_TAKEAWAY_MARKERS",
    )
    blog_attribution_markers: str = Field(
        default="撰稿,數據查核,統計方法,資料來源",
        alias="BLOG_ATTRIBUTION_MARKERS",
    )

    @staticmethod
    def split_terms(raw_terms: str) -> list[str]:
        """Split comma-separated configurable vocabulary into normalized non-empty terms."""
        return [term.strip() for term in (raw_terms or "").split(",") if term.strip()]

    def arch_term_list(self) -> list[str]:
        return self.split_terms(self.blog_arch_terms)

    def negative_boundary_list(self) -> list[str]:
        return self.split_terms(self.blog_negative_boundary_terms)

    def evidence_term_list(self) -> list[str]:
        return self.split_terms(self.blog_evidence_terms)

    def template_leak_list(self) -> list[str]:
        return self.split_terms(self.blog_template_leak_terms)

    def bluf_marker_list(self) -> list[str]:
        return self.split_terms(self.blog_bluf_markers)

    def takeaway_marker_list(self) -> list[str]:
        return self.split_terms(self.blog_takeaway_markers)

    def attribution_marker_list(self) -> list[str]:
        return self.split_terms(self.blog_attribution_markers)

    def compute_eeat_score(self, scores: dict[str, object]) -> int:
        """Compute weighted 0-100 E-E-A-T score from 1-5 dimension ratings."""
        weights = (
            ("expertise", self.blog_eeat_weight_expertise),
            ("trust", self.blog_eeat_weight_trust),
            ("experience", self.blog_eeat_weight_experience),
            ("actionability", self.blog_eeat_weight_actionability),
            ("authority", self.blog_eeat_weight_authority),
        )
        total_w = sum(w for _, w in weights) or 1.0
        weighted = 0.0
        for key, weight in weights:
            raw = scores.get(key, 3)
            val = float(raw) if isinstance(raw, int | float | str) else 3.0
            clamped = max(1.0, min(5.0, val))
            weighted += (clamped / 5.0) * 100.0 * weight
        return max(0, min(100, round(weighted / total_w)))


EEAT_JUDGE_SYSTEM_PROMPT = (
    "You are a strict Taiwan B2B Marketing & E-E-A-T Editor. Score 1-5 (5=best, NO verbosity bias) on: "
    "expertise (real business bottleneck depth), trust (honest substantive adoption trade-offs & when-not-to-adopt conditions, not heading-only labels, no hard sell), "
    "experience (grounded in target company context; max 3 if lacking concrete metrics or real case evidence; NEVER attribute unrelated reference case studies as target company facts), "
    "actionability (plain executive ROI without fabricated maintenance percentages, NO backend jargon), "
    "authority (faithful to context without fabricating stats/percentages; max 3 if no verifiable proof/numbers in context). "
    'Return JSON only: {"expertise":1-5,"trust":1-5,"experience":1-5,"actionability":1-5,"authority":1-5,"weaknesses":["..."]}'
)


import re as _re  # noqa: E402

_HEADING_RE = _re.compile(r"^\s*#{1,6}\s+(.+)$")
_TABLE_SEP_RE = _re.compile(r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$")
_STANDALONE_LABEL_RE = _re.compile(r"^\s*(?:[-*•]\s*)?(?:\*\*|__)?[^:\n]{1,36}(?:\*\*|__)?\s*[：:]?\s*$")
_DISMISSIVE_NEG_RE = _re.compile(
    r"(?:沒有|無|並無|毫無|不存在)\s*(?:任何)?\s*(?:不適用|限制|代價|暫緩)|"
    r"(?:無需|不需|不必|不用)\s*暫緩|"
    r"(?:建議|應該)?立即全面導入"
)
_PLACEHOLDER_BODY_RE = _re.compile(
    r"^(?:無|略|暫無|待補充|待確認|見上文|如上|同上|none|n/?a|tbd|null|-+|—+)$",
    _re.IGNORECASE,
)
_BOUNDARY_CONDITION_RE = _re.compile(
    r"(?:若|當|如果|倘若|低於|少於|不足|小於|缺乏|尚未|未達|未建立|過低|過高|改版|過渡|"
    r"人工|維持|先別|暫緩|緩步|不宜|不該|不適合|不建議|不需要|不需|不應|切勿|避免|代價|限制|負擔|風險|成本|開銷)"
)
_MEANINGFUL_CHAR_RE = _re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")
_RANGE_PCT_RE = _re.compile(r"\d+(?:\.\d+)?\s*[-–—~～至到]\s*\d+(?:\.\d+)?\s*%")
_SINGLE_PCT_RE = _re.compile(r"\d+(?:\.\d+)?\s*%")
_ADVISORY_OR_REF_RE = _re.compile(
    r"(?:建議|應當|應該|應以|應先|應避免|可考慮|可評估|可透過|可採|可暫緩|若|如|如果|倘若|"
    r"當.{0,12}時|面對.{0,16}時|針對.{0,16}時|假設|模擬|情境模擬|參考案例|過往案例|同業案例|工程案例|非目標企業|舉例|範例|如何)"
)
_ASSERTIVE_COMPANY_FACT_RE = _re.compile(
    r"(?:採用|已採用|導入|已導入|改用|上線|已上線|建置|已建置|實測|透過.{1,20}(?:降低|減少|下降|歸零|提升|改善|縮短)|"
    r"維運.{0,10}系統|使用.{0,12}(?:架構|中介層|閘道|佇列|系統)|實現了|達成|完成.{0,8}整合)"
)
_CASE_CLAIM_RE = _re.compile(r"(?:實測案例|實測紀錄|上線紀錄|專案案例|案例上線|實測顯示|實測結果)")
_REF_CASE_LABEL_RE = _re.compile(r"(?:參考案例|過往案例|同業案例|工程參考|工程案例|情境模擬|示範案例|案例參考|範例)")


def _strip_md_noise(text: str) -> str:
    cleaned = _re.sub(r"[`*_~>|#\[\]()（）]", " ", text or "")
    return _re.sub(r"\s+", " ", cleaned).strip()


def _meaningful_len(text: str) -> int:
    return len(_MEANINGFUL_CHAR_RE.findall(text))


def _is_substantive_clause(text: str, *, min_chars: int) -> bool:
    cleaned = _strip_md_noise(text)
    if not cleaned or _PLACEHOLDER_BODY_RE.fullmatch(cleaned) or _DISMISSIVE_NEG_RE.search(cleaned):
        return False
    return _meaningful_len(cleaned) >= min_chars


def count_substantive_negative_boundary_hits(content: str, terms: list[str]) -> int:
    """Count distinct negative-boundary terms backed by substantive explanation (rejects bare headings/placeholders)."""
    if not content or not terms:
        return 0
    lines = content.splitlines()
    lower_terms = [(t, t.lower()) for t in terms if t and t.strip()]
    matched_terms: set[str] = set()

    def _collect_section_body(start_idx: int) -> str:
        chunks: list[str] = []
        for nxt in lines[start_idx + 1 :]:
            s = nxt.strip()
            if not s:
                if chunks:
                    break
                continue
            if _HEADING_RE.match(s):
                break
            if _TABLE_SEP_RE.match(s):
                continue
            if not chunks and _PLACEHOLDER_BODY_RE.fullmatch(_strip_md_noise(s)):
                return ""
            chunks.append(s)
            if len(chunks) >= 6:
                break
        return " ".join(chunks)

    for idx, raw_line in enumerate(lines):
        stripped = raw_line.strip()
        if not stripped or _TABLE_SEP_RE.match(stripped):
            continue
        line_lower = stripped.lower()
        line_hits = [orig for orig, low in lower_terms if low in line_lower]
        if not line_hits:
            continue

        # 1. Markdown heading containing a negative-boundary term: require substantive conditional body underneath
        if _HEADING_RE.match(stripped):
            body = _collect_section_body(idx)
            if _is_substantive_clause(body, min_chars=12) and _BOUNDARY_CONDITION_RE.search(body):
                matched_terms.update(line_hits)
            continue

        # 2. Markdown table header row (followed by separator): require substantive data cell in table
        if "|" in stripped and idx + 1 < len(lines) and _TABLE_SEP_RE.match(lines[idx + 1]):
            header_cells = [c.strip().lower() for c in stripped.strip("|").split("|")]
            for orig, low in lower_terms:
                if low not in line_lower:
                    continue
                col_indices = [ci for ci, cell in enumerate(header_cells) if low in cell]
                for data_line in lines[idx + 2 :]:
                    ds = data_line.strip()
                    if not ds or "|" not in ds or _HEADING_RE.match(ds):
                        break
                    cells = [c.strip() for c in ds.strip("|").split("|")]
                    target_cells = [cells[ci] for ci in col_indices if ci < len(cells)] if col_indices else cells
                    if any(_is_substantive_clause(c, min_chars=10) for c in target_cells):
                        matched_terms.add(orig)
                        break
            continue

        # 3. Standalone label line (e.g. "**不適用時機：**"): require substantive text on following lines
        if _STANDALONE_LABEL_RE.match(stripped):
            remainder = stripped
            for _, low in lower_terms:
                remainder = _re.sub(_re.escape(low), "", remainder, flags=_re.IGNORECASE)
            if _meaningful_len(_strip_md_noise(remainder)) < 8:
                body = _collect_section_body(idx)
                if _is_substantive_clause(body, min_chars=12) and _BOUNDARY_CONDITION_RE.search(body):
                    matched_terms.update(line_hits)
                continue

        # 4. Regular prose / bullet / table data row: reject dismissive claims and require substantive explanation
        if _DISMISSIVE_NEG_RE.search(stripped):
            continue
        cleaned_line = _strip_md_noise(stripped)
        for orig, low in lower_terms:
            if low not in line_lower:
                continue
            without_term = _re.sub(_re.escape(low), "", cleaned_line, flags=_re.IGNORECASE)
            if _is_substantive_clause(without_term, min_chars=8):
                matched_terms.add(orig)

    return len(matched_terms)


def _norm_range_pct(raw: str) -> str:
    compact = _re.sub(r"\s+", "", raw)
    return _re.sub(r"[-–—~～至到]", "-", compact)


def find_ungrounded_percentages(text: str, context_text: str) -> list[str]:
    """Return ungrounded range percentages (e.g. 5-10%) and standalone percentages missing from context."""
    ctx = context_text or ""
    body = text or ""
    ctx_ranges = {_norm_range_pct(m.group(0)) for m in _RANGE_PCT_RE.finditer(ctx)}
    ctx_singles = {_re.sub(r"\s+", "", m.group(0)) for m in _SINGLE_PCT_RE.finditer(ctx)}

    flagged: list[str] = []
    range_spans: list[tuple[int, int]] = []
    for m in _RANGE_PCT_RE.finditer(body):
        range_spans.append((m.start(), m.end()))
        if _norm_range_pct(m.group(0)) not in ctx_ranges:
            flagged.append(m.group(0).strip())

    for m in _SINGLE_PCT_RE.finditer(body):
        if any(s <= m.start() and m.end() <= e for s, e in range_spans):
            continue
        if _re.sub(r"\s+", "", m.group(0)) not in ctx_singles:
            flagged.append(m.group(0).strip())

    return list(dict.fromkeys(flagged))


def find_ungrounded_company_fact_issues(
    title: str,
    content: str,
    *,
    context_text: str = "",
    target_company_aliases: list[str] | None = None,
    has_target_company_evidence: bool | None = None,
) -> list[str]:
    """Hard-gate ungrounded target-company factual claims & unlabelled case assertions when target evidence is absent."""
    effective_has_ev = has_target_company_evidence
    if effective_has_ev is None and "[證據邊界註記]" in (context_text or ""):
        effective_has_ev = False
    if effective_has_ev is not False:
        return []

    from ..services.report_facts import _alias_matches_text, extract_short_company_names

    aliases = [a.strip() for a in (target_company_aliases or []) if isinstance(a, str) and a.strip()]
    if not aliases and context_text:
        aliases = extract_short_company_names(context_text)

    issues: list[str] = []
    full = f"{(title or '').strip()}\n{(content or '').strip()}"
    sentences = [s.strip() for s in _re.split(r"[。\n；;!?！？]+", full) if s.strip()]
    found_company_fact = False
    found_unlabelled_case = False
    for sent in sentences:
        if (
            not found_company_fact
            and aliases
            and any(_alias_matches_text(alias, sent, group_aliases=aliases) for alias in aliases)
            and _ASSERTIVE_COMPANY_FACT_RE.search(sent)
            and not _ADVISORY_OR_REF_RE.search(sent)
        ):
            found_company_fact = True
            issues.append("未佐證企業事實：缺乏目標企業直接證據，禁止將目標企業導入／實測寫作既定事實")
        if (
            not found_unlabelled_case
            and _CASE_CLAIM_RE.search(sent)
            and not _REF_CASE_LABEL_RE.search(sent)
        ):
            found_unlabelled_case = True
            issues.append("未標註參考案例：缺乏目標企業直接證據時，引用實測／案例須明標為參考案例")
    return issues


def extract_lead_rag_query_and_website(task_desc: str) -> tuple[str, str]:
    """Extract factual entity/pain-point lines for RAG and optional website URL, stripping prompt boilerplate."""
    fact_lines: list[str] = []
    website_url = ""
    for raw_line in (task_desc or "").splitlines():
        line = raw_line.strip()
        if line.startswith("- **") or line.startswith(("職缺:", "痛點需求:", "官網/連結:")):
            fact_lines.append(line)
        if line.startswith("官網/連結:") and not website_url:
            candidate = line.split(":", 1)[1].strip()
            if candidate.startswith("http"):
                website_url = candidate
    return ("\n".join(fact_lines)[:300] if fact_lines else (task_desc or "")[:300]), website_url
