"""Strict official company alias extraction and impersonation-safe text matching."""

from __future__ import annotations

import re
from typing import Any

_GENERIC_TOKENS: frozenset[str] = frozenset({
    "總公司", "分公司", "總部", "營運中心", "辦事處", "營業處", "辦事", "營業",
    "公司", "有限公司", "股份有限公司", "企業", "實業", "集團", "國際", "開發",
    "銀行", "商業銀行", "保險", "人壽", "產物", "金控", "證券", "科技", "資訊",
    "台灣", "臺灣", "中華", "全球", "亞洲", "台北", "新北", "台中", "高雄",
    "n/a", "na", "none", "unknown", "未知", "hq",
})
_QUALIFIER_PATTERNS = re.compile(
    r"(?:總公司|分公司|總部|營運中心|辦事處|營業處|廠|處|部|台灣|臺灣|台北|新北|台中|高雄|hq|taiwan)$",
    re.IGNORECASE,
)
_LEGAL_ENTITY_RE = re.compile(
    r"(?:股份有限公司|有限公司|公司|分公司|辦事處|營業處|銀行|人壽|保險|金控|證券|集團|Corp\.?|Inc\.?|Ltd\.?)$",
    re.IGNORECASE,
)
_FOREIGN_PREFIX_RE = re.compile(
    r"^(?:英屬(?:開曼|維京|百慕達)群島|英屬(?:開曼|維京|百慕達)|開曼群島|維京群島|百慕達|塞席爾|模里西斯|薩摩亞|"
    r"盧森堡|新加坡|馬來西亞|加拿大|紐西蘭|澳大利亞|香港|台灣|臺灣|美國|日本|韓國|德國|法國|英國|荷蘭|瑞士|澳洲|瑞典|丹麥|挪威|義大利|西班牙|愛爾蘭|"
    r"美|日|港|韓|德|法|英|荷|瑞|澳|加)商"
)
_BRANCH_SUFFIX_PAT = r"(?:(?:台灣|臺灣|台北|新北|桃園|新竹|台中|臺中|台南|臺南|高雄)?(?:分公司|辦事處|營業處))"
_LEGAL_BRANCH_RE = re.compile(rf"^(?P<core>.+?)(?P<legal>股份有限公司|有限公司)(?P<branch>{_BRANCH_SUFFIX_PAT})?$")
_BRACKET_RE = re.compile(r"[\(（\[【]([^()（）\[\]【】]+)[\)）\]】]")
_LATIN_BRAND_RE = re.compile(r"^[A-Za-z][A-Za-z0-9.&'-]{2,30}$")
_MIXED_LATIN_CJK_RE = re.compile(r"^([A-Za-z][A-Za-z0-9.&' -]{1,35}?)\s*[-–—]?\s+([\u4e00-\u9fff].+)$")
_MIXED_CJK_LATIN_RE = re.compile(r"^([\u4e00-\u9fff][^\s]+)\s*[-–—]?\s+([A-Za-z][A-Za-z0-9.&' -]{1,35})$")
_CJK_VERB_PREFIX_RE = re.compile(
    r"^(?:協助|面對|導入|針對|如何|提供|幫助|服務|內部|作為|透過|整合|推動|優化|打造|建立|落實|解決|支撐|處理|管理|跨|從|讓|以|因|若|如|可|應|須|需|能|會|沒|不)"
)
_ALIAS_SPLIT_RE = re.compile(r"[_|｜/／]+")
_CJK_ENTITY_TAIL_RE = re.compile(
    r"(?:股份有限公司|有限公司|公司|集團|商業銀行|銀行|人壽|產物|產險|壽險|保險|金控|證券|投信|投顧|"
    r"期貨|創投|中學|高中|大學|醫院|廣場|大樓|公園|路|街|站|科技|資訊|企業|實業|國際|開發)"
)
_CJK_STOP_CHARS = r"\s，。、；：！？「」『』（）()\[\]【】|/\n與及和跟的等於已在之為對向將把被遭未無有具並且或但惟皆均仍正就也都"


def _clean_text(raw: str | None) -> str:
    return re.sub(r"[*`]+", "", raw or "").strip()


def _is_generic_alias(token: str) -> bool:
    t = token.strip()
    return len(t) < 2 or t.lower() in _GENERIC_TOKENS


def extract_company_aliases(raw_company: str | None) -> list[str]:
    """Extract strict, non-arbitrary aliases from a lead's official company_name."""
    cleaned = _clean_text(raw_company)
    if not cleaned or cleaned.lower() in _GENERIC_TOKENS:
        return []
    extra_brackets: list[str] = []

    def _strip_bracket(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if inner and not _QUALIFIER_PATTERNS.search(inner) and (
            _LEGAL_ENTITY_RE.search(inner) or _LATIN_BRAND_RE.fullmatch(inner)
        ):
            extra_brackets.append(inner)
        return ""

    stripped = _BRACKET_RE.sub(_strip_bracket, cleaned).strip()
    raw_segments = [seg.strip() for seg in _ALIAS_SPLIT_RE.split(stripped) if seg.strip()] + extra_brackets
    expanded_segments: list[str] = []
    for seg in raw_segments:
        expanded_segments.append(seg)
        if m_lc := _MIXED_LATIN_CJK_RE.match(seg):
            expanded_segments.extend([m_lc.group(1).strip(), m_lc.group(2).strip()])
        elif m_cl := _MIXED_CJK_LATIN_RE.match(seg):
            expanded_segments.extend([m_cl.group(1).strip(), m_cl.group(2).strip()])

    aliases: list[str] = []
    seen: set[str] = set()

    def _add(candidate: str) -> None:
        c = candidate.strip(" -–—,:;：；()（）[]【】")
        if not c or _is_generic_alias(c) or c.lower() in seen:
            return
        seen.add(c.lower())
        aliases.append(c)

    for seg in expanded_segments:
        _add(seg)
        no_prefix = _FOREIGN_PREFIX_RE.sub("", seg).strip()
        work = no_prefix if (no_prefix and no_prefix != seg and len(no_prefix) >= 3) else seg
        if work != seg:
            _add(work)
        base = work
        if m_lb := _LEGAL_BRANCH_RE.match(work):
            core, legal, branch = m_lb.group("core").strip(), m_lb.group("legal"), m_lb.group("branch") or ""
            _add(core)
            if branch:
                _add(f"{core}{legal}")
                _add(f"{core}{branch}")
            base = core
        elif work.endswith("公司") and len(work) >= 4:
            no_branch = re.sub(rf"{_BRANCH_SUFFIX_PAT}$", "", work).strip()
            if no_branch != work and len(no_branch) >= 2:
                base = no_branch
                _add(base)
            else:
                base = work[:-2].strip()
                _add(base)
        if (base.endswith("人壽保險") or base.endswith("產物保險")) and len(base) >= 6:
            _add(base[:-2])
    return aliases


def canonical_company_key(raw_company: str | None) -> str:
    """Return a canonical deduplication key for counting distinct companies."""
    aliases = extract_company_aliases(raw_company)
    if not aliases:
        return _clean_text(raw_company).lower()
    forms = [
        re.sub(
            r"\s+",
            "",
            re.sub(rf"(?:股份有限公司|有限公司){_BRANCH_SUFFIX_PAT}?$", "", _FOREIGN_PREFIX_RE.sub("", a)).strip().lower(),
        )
        for a in aliases
    ]
    non_empty = [f for f in forms if f]
    return max(non_empty, key=len) if non_empty else aliases[0].lower()


def count_unique_companies(rows: list[dict[str, Any]]) -> int | None:
    """Count distinct companies across lead rows; returns None if ANY row lacks company_name."""
    if not rows:
        return 0
    keys: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        raw = row.get("company_name")
        if not isinstance(raw, str) or not raw.strip():
            return None
        keys.add(canonical_company_key(raw))
    return len(keys)


def _alias_matches_text(alias: str, text: str, *, group_aliases: list[str] | None = None) -> bool:
    """Match an alias with ASCII word boundaries and CJK compound-entity impersonation protection."""
    if not alias or not text:
        return False
    if re.fullmatch(r"[A-Za-z0-9 .&-]+", alias):
        return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])", text, re.IGNORECASE))

    allowed = {a.lower() for a in (group_aliases or [alias])}
    start = 0
    while (idx := text.find(alias, start)) != -1:
        before_char = text[idx - 1] if idx > 0 else ""
        if before_char in ("非", "假", "偽", "冒"):
            start = idx + 1
            continue
        after = text[idx + len(alias) : idx + len(alias) + 16]
        run_match = re.match(rf"([^{_CJK_STOP_CHARS}]+)", after)
        if run_match:
            tail = run_match.group(1)
            entity_match = _CJK_ENTITY_TAIL_RE.search(tail)
            if entity_match and entity_match.start() <= 3 and not _CJK_VERB_PREFIX_RE.match(tail):
                extended = alias + tail[: entity_match.end()]
                if extended.lower() not in allowed:
                    start = idx + 1
                    continue
        return True
    return False


def extract_lead_company_groups(context_text: str) -> list[list[str]]:
    """Extract per-lead alias groups from report context text."""
    cleaned = _clean_text(context_text)
    groups: list[list[str]] = []
    seen_keys: set[str] = set()

    def _register(raw_company: str) -> None:
        aliases = extract_company_aliases(raw_company)
        key = canonical_company_key(raw_company)
        if aliases and key not in seen_keys:
            seen_keys.add(key)
            groups.append(aliases)

    for line in cleaned.splitlines():
        if m := re.match(r"^\s*-\s+(.+?)\s+\([^()]+\)\s*->\s*", line):
            _register(m.group(1))
        elif m := re.match(r"^\s*-\s+(.+?)\s+\(產業\s*:", line):
            _register(m.group(1))
        elif m := re.match(r"^\s*Target Company:\s*([^.\n]+)", line):
            _register(m.group(1))
        elif line.startswith(("Verified Pool Companies:", "Pool Companies:")):
            for item in line.split(":", 1)[1].split(";;"):
                if item.strip():
                    _register(item.strip())
    if not groups:
        pat = rf"-\s*([^\n]+?(?:股份有限公司|有限公司|公司){_BRANCH_SUFFIX_PAT}?[\)）]?)"
        for raw_name in re.findall(pat, cleaned):
            _register(raw_name)
    return groups


def extract_short_company_names(context_text: str) -> list[str]:
    """Return deduplicated valid company aliases parsed from context_text."""
    flat: list[str] = []
    seen: set[str] = set()
    for grp in extract_lead_company_groups(context_text):
        for alias in grp:
            if alias.lower() not in seen:
                seen.add(alias.lower())
                flat.append(alias)
    return flat


def report_mentions_listed_company(report_text: str, context_text: str) -> bool:
    """Return True iff report_text cites at least one company from context_text using strict alias matching."""
    text = _clean_text(report_text)
    groups = extract_lead_company_groups(context_text)
    return (not groups) or any(_alias_matches_text(alias, text, group_aliases=grp) for grp in groups for alias in grp)
