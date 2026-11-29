"""Context extraction from code-search rows."""

from src.server.services.search.result_formatters import extract_code_context


def test_extract_code_context_reads_metadata_and_content() -> None:
    source = "def ping():\n    return 1\n"
    context = extract_code_context(
        {
            "metadata": {
                "language": "python",
                "framework": "fastapi",
                "file_path": "src/app.py",
                "line_start": 10,
                "line_end": 20,
            },
            "content": source,
        }
    )
    assert context["language"] == "python"
    assert context["framework"] == "fastapi"
    assert context["file_path"] == "src/app.py"
    assert context["line_range"] == "10-20"
    assert context["content_length"] == len(source)
    assert context["line_count"] == 3


def test_literal_backslash_n_is_one_line() -> None:
    source = "def ping():\\n    return 1"
    assert "\n" not in source
    context = extract_code_context({"content": source})
    assert context["line_count"] == 1
    assert context["content_length"] == len(source)


def test_extract_code_context_ignores_missing_metadata() -> None:
    assert extract_code_context({}) == {}
    assert extract_code_context({"metadata": "nope", "content": ""}) == {}
    partial = extract_code_context({"metadata": {"language": "go"}, "content": "package main"})
    assert partial["language"] == "go"
    assert "line_range" not in partial
    assert partial["line_count"] == 1
