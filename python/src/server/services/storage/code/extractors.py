"""
Logic for extracting code blocks from markdown content using regex and pattern matching.
"""

import re
from typing import Any

from src.server.config.logfire_config import search_logger

# Evaluation Indicators
_DOC_INDICATORS = [
    ("this ", "that ", "these ", "those ", "the "),
    ("is ", "are ", "was ", "were ", "will ", "would "),
    ("to ", "from ", "with ", "for ", "and ", "or "),
    "for example:",
    "note:",
    "warning:",
    "important:",
    "description:",
    "usage:",
    "parameters:",
    "returns:",
    ". ",
    "? ",
    "! ",
]

_DOC_INDICATOR_WORDS = [w for ind in _DOC_INDICATORS if isinstance(ind, tuple) for w in ind]
_DOC_INDICATOR_STRINGS = [ind for ind in _DOC_INDICATORS if isinstance(ind, str)]

_CODE_PATTERNS = [
    "=",
    "(",
    ")",
    "{",
    "}",
    "[",
    "]",
    ";",
    "function",
    "def",
    "class",
    "import",
    "export",
    "const",
    "let",
    "var",
    "return",
    "if",
    "for",
    "->",
    "=>",
    "==",
    "!=",
    "<=",
    ">=",
]

_DIAGRAM_INDICATORS = [
    "┌",
    "┐",
    "└",
    "┘",
    "│",
    "─",
    "├",
    "┤",
    "┬",
    "┴",
    "┼",
    "+-+",
    "|_|",
    "___",
    "...",
    "→",
    "←",
    "↑",
    "↓",
    "⟶",
    "⟵",
]


def _load_code_extraction_params(
    min_length: int | None,
) -> tuple[int, int, bool, float, int, bool, int]:
    try:
        from src.server.schemas.settings import CodeExtractionConfig
        from src.server.services.settings_service import SettingsService
        from src.server.utils import get_supabase_client

        settings_service = SettingsService(get_supabase_client())
        config = CodeExtractionConfig.model_validate(settings_service.get_all_settings())
        resolved_min = config.min_code_block_length if min_length is None else min_length
        return (
            resolved_min,
            config.max_code_block_length,
            config.enable_prose_filtering,
            config.max_prose_ratio,
            config.min_code_indicators,
            config.enable_diagram_filtering,
            config.context_window_size,
        )
    except Exception as e:
        search_logger.warning(f"Failed to get code extraction settings: {e}, using defaults")
        return (250 if min_length is None else min_length, 5000, True, 0.15, 3, True, 1000)


def _split_code_section(code_section: str) -> tuple[str, str]:
    lines = code_section.split("\n", 1)
    if len(lines) > 1:
        first_line = lines[0].strip()
        if first_line and " " not in first_line and len(first_line) < 20:
            return first_line.lower(), lines[1]
    return "", code_section


def _is_diagram_block(non_empty_lines: list[str], code_content: str, code_pattern_count: int) -> bool:
    special_char_lines = 0
    for line in non_empty_lines[:10]:
        if line:
            special_chars = sum(1 for c in line if not c.isalnum() and not c.isspace())
            if special_chars / len(line) > 0.7:
                special_char_lines += 1
    diagram_indicator_count = sum(1 for ind in _DIAGRAM_INDICATORS if ind in code_content)
    return (special_char_lines >= 3 or diagram_indicator_count >= 5) and code_pattern_count < 5


def _should_skip_untyped_block(
    code_content: str,
    enable_prose_filtering: bool,
    max_prose_ratio: float,
    min_code_indicators: int,
    enable_diagram_filtering: bool,
) -> bool:
    non_empty_lines = [line for line in code_content.split("\n") if line.strip()]
    code_lower = code_content.lower()

    if enable_prose_filtering:
        doc_score = sum(1 for w in _DOC_INDICATOR_WORDS if w in code_lower) + sum(
            2 for s in _DOC_INDICATOR_STRINGS if s in code_lower
        )
        words = code_content.split()
        if words and (doc_score / len(words)) > max_prose_ratio:
            return True

    code_pattern_count = sum(1 for p in _CODE_PATTERNS if p in code_content)
    if code_pattern_count < min_code_indicators and len(non_empty_lines) > 5:
        return True

    if enable_diagram_filtering and _is_diagram_block(non_empty_lines, code_content, code_pattern_count):
        return True
    return False


def _extract_raw_code_blocks(markdown_content: str, min_length: int | None = None) -> list[dict[str, Any]]:
    """Core extraction engine logic."""
    (
        resolved_min,
        max_length,
        enable_prose_filtering,
        max_prose_ratio,
        min_code_indicators,
        enable_diagram_filtering,
        context_window_size,
    ) = _load_code_extraction_params(min_length)

    content = markdown_content.strip()
    if content.startswith("```"):
        first_line = content.split("\n")[0] if "\n" in content else content[:10]
        if re.match(r"^```[A-Z]`$", first_line):
            inner_content = content[5:-3] if content.endswith("```") else content[5:]
            return extract_code_blocks_logic(inner_content, resolved_min)

    parts = markdown_content.split("```")
    backtick_positions: list[int] = []
    if len(parts) > 1:
        current_pos = 0
        for part in parts[:-1]:
            current_pos += len(part)
            backtick_positions.append(current_pos)
            current_pos += 3

    code_blocks: list[dict[str, Any]] = []
    for i in range(0, len(backtick_positions) - 1, 2):
        start_pos, end_pos = backtick_positions[i], backtick_positions[i + 1]
        language, code_content = _split_code_section(markdown_content[start_pos + 3 : end_pos])
        if len(code_content) < resolved_min or len(code_content) > max_length:
            continue

        if (not language or language in ("text", "plaintext", "txt")) and _should_skip_untyped_block(  # 合法
            code_content,
            enable_prose_filtering,
            max_prose_ratio,
            min_code_indicators,
            enable_diagram_filtering,
        ):
            continue

        context_before = markdown_content[max(0, start_pos - context_window_size) : start_pos].strip()
        context_after = markdown_content[
            end_pos + 3 : min(len(markdown_content), end_pos + 3 + context_window_size)
        ].strip()
        stripped_code = code_content.strip()
        code_blocks.append(
            {
                "code": stripped_code,
                "language": language,
                "context_before": context_before,
                "context_after": context_after,
                "full_context": f"{context_before}\n\n{stripped_code}\n\n{context_after}",
            }
        )

    return code_blocks


def extract_code_blocks_logic(markdown_content: str, min_length: int | None = None) -> list[dict[str, Any]]:
    """Extracts and deduplicates code blocks from markdown content."""
    from .persistence import deduplicate_code_blocks

    raw_blocks = _extract_raw_code_blocks(markdown_content, min_length)
    if not raw_blocks:
        return []
    return deduplicate_code_blocks(raw_blocks)
