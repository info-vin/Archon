"""Unified HTML/CSS-to-PNG/PDF briefing renderer for Alice (Minimalist Swiss) and Bob (Editorial)."""

from __future__ import annotations

import html
from enum import StrEnum
from typing import NotRequired, TypedDict

from src.server.config.logfire_config import get_logger
from src.server.schemas.settings import NotificationConfig

logger = get_logger(__name__)


class BriefingTheme(StrEnum):
    SWISS = "swiss"
    EDITORIAL = "editorial"


class BriefingColumn(TypedDict):
    index_label: str
    title: str
    body: str
    metric_value: NotRequired[str]
    metric_unit: NotRequired[str]


class BriefingSourceItem(TypedDict):
    label: str
    text: str


class BriefingDeckPayload(TypedDict):
    masthead_left: str
    masthead_right: str
    kicker: str
    headline: str
    subtitle: str
    columns: list[BriefingColumn]
    pull_quote: NotRequired[str]
    paragraphs: NotRequired[list[str]]
    metrics: NotRequired[list[BriefingColumn]]
    sources: NotRequired[list[BriefingSourceItem]]
    footer_left: str
    footer_right: str


class _ThemePalette(TypedDict):
    bg: str
    ink: str
    muted: str
    accent: str
    rule: str
    soft_rule: str
    badge_bg: str


BRIEFING_THEME_PALETTES: dict[BriefingTheme, _ThemePalette] = {
    BriefingTheme.SWISS: {
        "bg": "#FFFFFF",
        "ink": "#0F172A",
        "muted": "#475569",
        "accent": "#2563EB",
        "rule": "#0F172A",
        "soft_rule": "#E2E8F0",
        "badge_bg": "#F1F5F9",
    },
    BriefingTheme.EDITORIAL: {
        "bg": "#FAF8F5",
        "ink": "#1C1917",
        "muted": "#57534E",
        "accent": "#B45309",
        "rule": "#1C1917",
        "soft_rule": "#D6D3D1",
        "badge_bg": "#F5F5F4",
    },
}


def _esc(val: str) -> str:
    return html.escape(val or "", quote=True)


def _render_swiss_body(payload: BriefingDeckPayload, p: _ThemePalette, font: str, w: int, h: int) -> str:
    cols_html = []
    for col in payload.get("columns", [])[:3]:
        metric_block = ""
        if col.get("metric_value"):
            unit = f"<span>{_esc(col.get('metric_unit', ''))}</span>" if col.get("metric_unit") else ""
            metric_block = f'<div class="metric-highlight">{_esc(col["metric_value"])}{unit}</div>'
        cols_html.append(
            f'<div class="col">'
            f'<div class="col-num">{_esc(col["index_label"])}</div>'
            f'<div class="col-title">{_esc(col["title"])}</div>'
            f'<div class="col-body">{_esc(col["body"])}</div>'
            f"{metric_block}"
            f"</div>"
        )
    sources = payload.get("sources", [])
    ref_text = _esc(sources[0]["text"]) if sources else _esc(payload["footer_left"])
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8" /><style>
  @page {{ size: {w}px {h}px; margin: 0; }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: {w}px; height: {h}px; background: {p['bg']}; color: {p['ink']};
    font-family: {font}; padding: 48px 56px 40px 56px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .top-bar {{
    display: flex; justify-content: space-between; align-items: center;
    padding-bottom: 16px; border-bottom: 1px solid {p['rule']};
    font-size: 12px; letter-spacing: 0.14em; text-transform: uppercase; color: {p['muted']}; font-weight: 600;
  }}
  .brand {{ color: {p['ink']}; }}
  .dot {{ display: inline-block; width: 7px; height: 7px; background: {p['accent']}; margin-right: 8px; vertical-align: middle; }}
  .hero {{ margin: 22px 0; }}
  .kicker {{ font-size: 13px; font-weight: 600; color: {p['accent']}; letter-spacing: 0.04em; margin-bottom: 10px; }}
  h1 {{ font-size: 34px; line-height: 1.24; font-weight: 700; letter-spacing: -0.02em; color: {p['ink']}; max-width: 1000px; }}
  .subtitle {{ margin-top: 10px; font-size: 15.5px; line-height: 1.5; color: {p['muted']}; max-width: 920px; }}
  .grid-3 {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 28px; border-top: 1px solid {p['soft_rule']}; padding-top: 22px; flex: 1; }}
  .col {{ display: flex; flex-direction: column; }}
  .col-num {{ font-size: 12px; font-weight: 700; color: {p['accent']}; letter-spacing: 0.1em; margin-bottom: 8px; }}
  .col-title {{ font-size: 18px; font-weight: 700; color: {p['ink']}; margin-bottom: 10px; }}
  .col-body {{ font-size: 14px; line-height: 1.65; color: #334155; }}
  .metric-highlight {{ margin-top: auto; padding-top: 12px; border-top: 1px solid {p['badge_bg']}; font-size: 22px; font-weight: 700; color: {p['ink']}; }}
  .metric-highlight span {{ font-size: 12px; font-weight: 500; color: #64748B; margin-left: 6px; }}
  .footer {{ display: flex; justify-content: space-between; align-items: center; padding-top: 16px; border-top: 1px solid {p['soft_rule']}; font-size: 12.5px; color: {p['muted']}; }}
  .citation {{ display: flex; align-items: center; gap: 8px; }}
  .badge {{ background: {p['badge_bg']}; color: {p['ink']}; padding: 3px 8px; font-size: 11px; font-weight: 600; letter-spacing: 0.04em; }}
  .cta {{ font-weight: 600; color: {p['ink']}; }}
</style></head><body>
  <div class="top-bar"><div class="brand"><span class="dot"></span>{_esc(payload['masthead_left'])}</div><div>{_esc(payload['masthead_right'])}</div></div>
  <div class="hero"><div class="kicker">{_esc(payload['kicker'])}</div><h1>{_esc(payload['headline'])}</h1><p class="subtitle">{_esc(payload['subtitle'])}</p></div>
  <div class="grid-3">{''.join(cols_html)}</div>
  <div class="footer"><div class="citation"><span class="badge">MARKET REF</span><span>{ref_text}</span></div><div class="cta">{_esc(payload['footer_right'])}</div></div>
</body></html>"""


def _render_editorial_body(payload: BriefingDeckPayload, p: _ThemePalette, font: str, w: int, h: int) -> str:
    quote = f'<div class="pull-quote">{_esc(payload.get("pull_quote", ""))}</div>' if payload.get("pull_quote") else ""
    paras = "".join(f'<p class="story-p">{_esc(para)}</p>' for para in payload.get("paragraphs", [])[:2])
    stats = "".join(
        f'<div><div class="stat-num">{_esc(m.get("metric_value", ""))}</div>'
        f'<div class="stat-label">{_esc(m["title"])}</div></div>'
        for m in payload.get("metrics", [])[:2]
    )
    srcs = "".join(
        f'<div class="source-item"><span class="source-idx">{_esc(s["label"])}</span>{_esc(s["text"])}</div>'
        for s in payload.get("sources", [])[:3]
    )
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8" /><style>
  @page {{ size: {w}px {h}px; margin: 0; }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    width: {w}px; height: {h}px; background: {p['bg']}; color: {p['ink']};
    font-family: {font}; padding: 44px 56px 38px 56px;
    display: flex; flex-direction: column; justify-content: space-between;
  }}
  .masthead {{ display: flex; justify-content: space-between; align-items: baseline; border-bottom: 2px solid {p['rule']}; padding-bottom: 12px; }}
  .masthead-title {{ font-size: 13px; font-weight: 700; letter-spacing: 0.18em; text-transform: uppercase; }}
  .masthead-issue {{ font-size: 12px; color: #78716C; letter-spacing: 0.08em; }}
  .headline-block {{ margin: 18px 0; }}
  .kicker {{ font-size: 12px; font-weight: 700; letter-spacing: 0.12em; color: {p['accent']}; text-transform: uppercase; margin-bottom: 8px; }}
  h1 {{ font-size: 34px; line-height: 1.24; font-weight: 700; letter-spacing: -0.01em; }}
  .deck {{ margin-top: 10px; font-size: 15.5px; line-height: 1.5; color: {p['muted']}; }}
  .columns {{ display: grid; grid-template-columns: 1.45fr 1fr; gap: 44px; border-top: 1px solid {p['soft_rule']}; padding-top: 22px; flex: 1; }}
  .lead-story {{ display: flex; flex-direction: column; gap: 14px; }}
  .pull-quote {{ border-left: 3px solid {p['accent']}; padding-left: 18px; font-size: 19px; line-height: 1.45; font-weight: 600; }}
  .story-p {{ font-size: 14.5px; line-height: 1.7; color: #44403C; }}
  .sidebar {{ border-left: 1px solid {p['soft_rule']}; padding-left: 32px; display: flex; flex-direction: column; justify-content: space-between; }}
  .stat-row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; padding-bottom: 16px; border-bottom: 1px solid #E7E5E4; }}
  .stat-num {{ font-size: 30px; font-weight: 700; color: {p['accent']}; line-height: 1.15; }}
  .stat-label {{ margin-top: 4px; font-size: 12px; color: {p['muted']}; line-height: 1.45; }}
  .sources-title {{ font-size: 11px; font-weight: 700; letter-spacing: 0.12em; color: #78716C; text-transform: uppercase; margin-bottom: 8px; }}
  .source-item {{ font-size: 12.5px; line-height: 1.55; color: #44403C; margin-bottom: 6px; }}
  .source-idx {{ color: {p['accent']}; font-weight: 700; margin-right: 6px; }}
  .footer {{ display: flex; justify-content: space-between; border-top: 1px solid {p['soft_rule']}; padding-top: 12px; font-size: 12px; color: #78716C; }}
</style></head><body>
  <div class="masthead"><div class="masthead-title">{_esc(payload['masthead_left'])}</div><div class="masthead-issue">{_esc(payload['masthead_right'])}</div></div>
  <div class="headline-block"><div class="kicker">{_esc(payload['kicker'])}</div><h1>{_esc(payload['headline'])}</h1><p class="deck">{_esc(payload['subtitle'])}</p></div>
  <div class="columns"><div class="lead-story">{quote}{paras}</div><div class="sidebar"><div class="stat-row">{stats}</div><div><div class="sources-title">GROUNDED SOURCES（來源追溯）</div>{srcs}</div></div></div>
  <div class="footer"><div>{_esc(payload['footer_left'])}</div><div>{_esc(payload['footer_right'])}</div></div>
</body></html>"""


def render_briefing_html(
    payload: BriefingDeckPayload,
    theme: BriefingTheme,
    config: NotificationConfig | None = None,
) -> str:
    """Render deterministic HTML for either Minimalist Swiss (Alice) or Editorial (Bob) briefing deck."""
    cfg = config or NotificationConfig()
    palette = BRIEFING_THEME_PALETTES[theme]
    font, w, h = cfg.briefing_font_family, cfg.briefing_viewport_width, cfg.briefing_viewport_height
    if theme == BriefingTheme.SWISS:
        return _render_swiss_body(payload, palette, font, w, h)
    return _render_editorial_body(payload, palette, font, w, h)


async def render_html_pages_to_pngs(
    html_pages: list[str],
    *,
    width: int,
    height: int,
    device_scale: int = 1,
) -> list[bytes]:
    """DRY Playwright Chromium batch HTML-to-PNG renderer shared by briefing cards and promo videos."""
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=device_scale,
            )
            page = await context.new_page()
            results: list[bytes] = []
            for html_str in html_pages:
                await page.set_content(html_str, wait_until="load")
                results.append(await page.screenshot(type="png", full_page=False))
            return results
        finally:
            await browser.close()


async def render_briefing_assets(
    payload: BriefingDeckPayload,
    theme: BriefingTheme,
    config: NotificationConfig | None = None,
) -> tuple[bytes, bytes]:
    """Render both @2x PNG preview bytes and vector PDF bytes in one headless Chromium pass."""
    from playwright.async_api import async_playwright

    cfg = config or NotificationConfig()
    html_str = render_briefing_html(payload, theme, config=cfg)
    w, h = cfg.briefing_viewport_width, cfg.briefing_viewport_height
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            context = await browser.new_context(
                viewport={"width": w, "height": h},
                device_scale_factor=cfg.briefing_device_scale,
            )
            page = await context.new_page()
            await page.set_content(html_str, wait_until="load")
            png_bytes = await page.screenshot(full_page=False)
            pdf_bytes = await page.pdf(width=f"{w}px", height=f"{h}px", print_background=True)
            return png_bytes, pdf_bytes
        finally:
            await browser.close()
