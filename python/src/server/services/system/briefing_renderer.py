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
    BMC = "bmc"


class BriefingColumn(TypedDict):
    index_label: str
    title: str
    body: str
    metric_value: NotRequired[str]
    metric_unit: NotRequired[str]


class BriefingSourceItem(TypedDict):
    label: str
    text: str


class BmcBlock(TypedDict):
    tag: str
    title: str
    items: list[str]


class BriefingDeckPayload(TypedDict):
    masthead_left: str
    masthead_right: str
    kicker: str
    headline: str
    subtitle: str
    columns: list[BriefingColumn]
    scqa_situation: NotRequired[str]
    scqa_complication: NotRequired[str]
    pull_quote: NotRequired[str]
    paragraphs: NotRequired[list[str]]
    metrics: NotRequired[list[BriefingColumn]]
    sidebar_callouts: NotRequired[list[BriefingColumn]]
    bmc_blocks: NotRequired[dict[str, BmcBlock]]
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
    BriefingTheme.BMC: {
        "bg": "#FAF8F5",
        "ink": "#1C1917",
        "muted": "#57534E",
        "accent": "#B45309",
        "rule": "#1C1917",
        "soft_rule": "#D6D3D1",
        "badge_bg": "#FFFBEB",
    },
}


def _esc(val: str) -> str:
    return html.escape(val or "", quote=True)


def _render_swiss_body(payload: BriefingDeckPayload, p: _ThemePalette, font: str, w: int, h: int) -> str:
    cols_html = []
    for idx, col in enumerate(payload.get("columns", [])[:3]):
        metric_block = ""
        if col.get("metric_value"):
            unit = f'<div class="kpi-sub">{_esc(col.get("metric_unit", ""))}</div>' if col.get("metric_unit") else ""
            kpi_cls = "kpi-box blue" if idx == 1 else "kpi-box"
            metric_block = f'<div class="{kpi_cls}"><div class="kpi-val">{_esc(col["metric_value"])}</div>{unit}</div>'
        body_html = "".join(
            f'<div class="pt">{_esc(line)}</div>' for line in (col["body"] or "").splitlines() if line.strip()
        )
        cols_html.append(
            f'<div class="col">'
            f'<div class="col-head"><div class="big-num">0{idx + 1}</div><div class="col-tag">{_esc(col["index_label"])}</div></div>'
            f'<div class="col-title">{_esc(col["title"])}</div>'
            f"{body_html}{metric_block}</div>"
        )
    sit = _esc(payload.get("scqa_situation") or payload.get("subtitle") or "")
    comp = _esc(payload.get("scqa_complication") or "缺乏外圍整合標準，PoC 難轉為可稽核 MVP。")
    sources = payload.get("sources") or []
    src_badge = f'<span class="pill">{_esc(sources[0]["label"])}</span>' if sources else ""
    src_text = _esc(sources[0]["text"]) if sources else _esc(payload["footer_left"])
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8" /><style>
  @page {{ size: {w}px {h}px; margin: 0; }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ width: {w}px; height: {h}px; background: {p['bg']}; color: {p['ink']}; font-family: {font}; display: flex; flex-direction: column; }}
  .hero-band {{ background: {p['ink']}; color: #FFFFFF; padding: 24px 48px 20px 48px; border-bottom: 5px solid {p['accent']}; }}
  .top-meta {{ display: flex; justify-content: space-between; font-size: 11px; letter-spacing: 0.14em; color: #94A3B8; font-weight: 600; margin-bottom: 10px; }}
  .brand {{ color: #FFFFFF; }}
  .dot {{ display: inline-block; width: 8px; height: 8px; background: {p['accent']}; margin-right: 8px; vertical-align: middle; }}
  .kicker {{ font-size: 12px; font-weight: 700; color: #60A5FA; letter-spacing: 0.06em; margin-bottom: 6px; }}
  h1 {{ font-size: 29px; line-height: 1.24; font-weight: 800; color: #FFFFFF; }}
  .scqa-strip {{ display: grid; grid-template-columns: 1fr 1fr; gap: 20px; background: {p['badge_bg']}; padding: 12px 48px; border-bottom: 2px solid {p['ink']}; }}
  .scqa-cell {{ font-size: 13px; line-height: 1.48; color: #1E293B; }}
  .pill {{ display: inline-block; background: {p['ink']}; color: #FFFFFF; font-size: 10.5px; font-weight: 700; padding: 2px 7px; margin-right: 8px; }}
  .pill.red {{ background: #DC2626; }}
  .main-grid {{ flex: 1; display: grid; grid-template-columns: repeat(3, 1fr); padding: 0 48px; }}
  .col {{ padding: 18px 22px 14px 22px; border-right: 1px solid #CBD5E1; display: flex; flex-direction: column; }}
  .col:first-child {{ padding-left: 0; }}
  .col:last-child {{ border-right: none; padding-right: 0; }}
  .col-head {{ display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 6px; }}
  .big-num {{ font-size: 32px; font-weight: 800; color: {p['accent']}; line-height: 1; }}
  .col-tag {{ font-size: 10.5px; font-weight: 700; letter-spacing: 0.1em; color: #64748B; }}
  .col-title {{ font-size: 17px; font-weight: 800; color: {p['ink']}; margin-bottom: 10px; padding-bottom: 6px; border-bottom: 2px solid {p['ink']}; }}
  .pt {{ font-size: 13px; line-height: 1.55; color: #334155; margin-bottom: 8px; }}
  .kpi-box {{ margin-top: auto; background: #F8FAFC; border-left: 4px solid {p['ink']}; padding: 7px 11px; }}
  .kpi-box.blue {{ border-left-color: {p['accent']}; background: #EFF6FF; }}
  .kpi-val {{ font-size: 20px; font-weight: 800; color: {p['ink']}; line-height: 1.15; }}
  .kpi-sub {{ font-size: 11px; color: {p['muted']}; margin-top: 2px; font-weight: 600; }}
  .footer {{ background: #F8FAFC; border-top: 2px solid {p['ink']}; padding: 11px 48px; display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: {p['muted']}; }}
  .cta {{ background: {p['accent']}; color: #FFFFFF; font-weight: 700; padding: 5px 12px; font-size: 12px; }}
</style></head><body>
  <div class="hero-band"><div class="top-meta"><div class="brand"><span class="dot"></span>{_esc(payload['masthead_left'])}</div><div>{_esc(payload['masthead_right'])}</div></div><div class="kicker">{_esc(payload['kicker'])}</div><h1>{_esc(payload['headline'])}</h1></div>
  <div class="scqa-strip"><div class="scqa-cell"><span class="pill">S 現況</span>{sit}</div><div class="scqa-cell"><span class="pill red">C 衝突</span>{comp}</div></div>
  <div class="main-grid">{''.join(cols_html)}</div>
  <div class="footer"><div>{src_badge}<span>{src_text}</span></div><div class="cta">{_esc(payload['footer_right'])}</div></div>
</body></html>"""


def _render_editorial_body(payload: BriefingDeckPayload, p: _ThemePalette, font: str, w: int, h: int) -> str:
    quote = f'<div class="pull-quote">{_esc(payload.get("pull_quote", ""))}</div>' if payload.get("pull_quote") else ""
    paras = "".join(f'<p class="story-p">{_esc(para)}</p>' for para in payload.get("paragraphs", [])[:3])
    stats = "".join(
        f'<div><div class="stat-num">{_esc(m.get("metric_value", ""))}</div>'
        f'<div class="stat-label">{_esc(m["title"])}</div></div>'
        for m in payload.get("metrics", [])[:2]
    )
    callouts = "".join(
        f'<div class="callout-box"><div class="callout-kicker">{_esc(c["index_label"])} · {_esc(c["title"])}</div>'
        f'<div class="callout-body">{_esc(c["body"])}</div></div>'
        for c in payload.get("sidebar_callouts", [])[:2]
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
  .stat-num {{ font-size: 22px; font-weight: 700; color: {p['accent']}; line-height: 1.25; word-break: keep-all; }}
  .stat-label {{ margin-top: 4px; font-size: 12px; color: {p['muted']}; line-height: 1.45; }}
  .sources-title {{ font-size: 11px; font-weight: 700; letter-spacing: 0.12em; color: #78716C; text-transform: uppercase; margin-bottom: 8px; }}
  .callout-group {{ display: flex; flex-direction: column; gap: 10px; margin: 12px 0; }}
  .callout-box {{ background: {p['badge_bg']}; border-left: 3px solid {p['accent']}; padding: 10px 12px; }}
  .callout-kicker {{ font-size: 11px; font-weight: 700; letter-spacing: 0.08em; color: {p['accent']}; margin-bottom: 4px; }}
  .callout-body {{ font-size: 12.5px; line-height: 1.5; color: {p['ink']}; }}
  .source-item {{ font-size: 12.5px; line-height: 1.55; color: #44403C; margin-bottom: 6px; }}
  .source-idx {{ color: {p['accent']}; font-weight: 700; margin-right: 6px; }}
  .footer {{ display: flex; justify-content: space-between; border-top: 1px solid {p['soft_rule']}; padding-top: 12px; font-size: 12px; color: #78716C; }}
</style></head><body>
  <div class="masthead"><div class="masthead-title">{_esc(payload['masthead_left'])}</div><div class="masthead-issue">{_esc(payload['masthead_right'])}</div></div>
  <div class="headline-block"><div class="kicker">{_esc(payload['kicker'])}</div><h1>{_esc(payload['headline'])}</h1><p class="deck">{_esc(payload['subtitle'])}</p></div>
  <div class="columns"><div class="lead-story">{quote}{paras}</div><div class="sidebar"><div class="stat-row">{stats}</div><div class="callout-group">{callouts}</div><div><div class="sources-title">GROUNDED SOURCES（來源追溯）</div>{srcs}</div></div></div>
  <div class="footer"><div>{_esc(payload['footer_left'])}</div><div>{_esc(payload['footer_right'])}</div></div>
</body></html>"""


def _render_bmc_body(payload: BriefingDeckPayload, p: _ThemePalette, font: str, w: int, h: int) -> str:
    blocks = payload.get("bmc_blocks") or {}
    order = ("kp", "ka", "kr", "vp", "cr", "ch", "cs", "cost", "rev")
    cells = []
    for key in order:
        blk = blocks.get(key, {"tag": key.upper(), "title": "", "items": []})
        extra = " vp" if key == "vp" else (" sub" if key in ("cost", "rev") else "")
        items_html = "".join(f'<div class="item">• {_esc(it)}</div>' for it in blk.get("items", [])[:3])
        cells.append(
            f'<div class="box {key}{extra}"><div class="tag">{_esc(blk["tag"])}</div>'
            f'<div class="title">{_esc(blk["title"])}</div>{items_html}</div>'
        )
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8" /><style>
  @page {{ size: {w}px {h}px; margin: 0; }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ width: {w}px; height: {h}px; background: {p['bg']}; color: {p['ink']}; font-family: {font}; padding: 24px 32px 20px 32px; display: flex; flex-direction: column; gap: 10px; }}
  .hdr {{ display: flex; justify-content: space-between; align-items: baseline; border-bottom: 2px solid {p['rule']}; padding-bottom: 8px; }}
  .hdr-l {{ font-size: 17px; font-weight: 800; }}
  .hdr-l span {{ color: {p['accent']}; margin-right: 8px; font-size: 12px; letter-spacing: 0.08em; }}
  .hdr-r {{ font-size: 11.5px; color: {p['muted']}; }}
  .canvas {{ flex: 1; display: grid; grid-template-columns: 1fr 1fr 1.15fr 1fr 1fr; grid-template-rows: 1fr 1fr 0.72fr; gap: 7px; }}
  .box {{ background: #FFFFFF; border: 1px solid {p['soft_rule']}; padding: 9px 11px; display: flex; flex-direction: column; gap: 4px; }}
  .box.vp {{ background: {p['badge_bg']}; border: 1.5px solid {p['accent']}; }}
  .box.sub {{ background: #F5F5F4; }}
  .kp {{ grid-column: 1; grid-row: 1 / 3; }} .ka {{ grid-column: 2; grid-row: 1; }} .kr {{ grid-column: 2; grid-row: 2; }}
  .vp {{ grid-column: 3; grid-row: 1 / 3; }} .cr {{ grid-column: 4; grid-row: 1; }} .ch {{ grid-column: 4; grid-row: 2; }}
  .cs {{ grid-column: 5; grid-row: 1 / 3; }} .cost {{ grid-column: 1 / 3; grid-row: 3; }} .rev {{ grid-column: 3 / 6; grid-row: 3; }}
  .tag {{ font-size: 10px; font-weight: 700; color: {p['accent']}; letter-spacing: 0.05em; }}
  .title {{ font-size: 13px; font-weight: 700; color: {p['ink']}; border-bottom: 1px solid #E7E5E4; padding-bottom: 3px; }}
  .item {{ font-size: 11.2px; line-height: 1.42; color: #44403C; }}
  .ftr {{ display: flex; justify-content: space-between; font-size: 11px; color: #78716C; }}
</style></head><body>
  <div class="hdr"><div class="hdr-l"><span>{_esc(payload['masthead_left'])}</span>{_esc(payload['headline'])}</div><div class="hdr-r">{_esc(payload['masthead_right'])}</div></div>
  <div class="canvas">{''.join(cells)}</div>
  <div class="ftr"><div>{_esc(payload['footer_left'])}</div><div>{_esc(payload['footer_right'])}</div></div>
</body></html>"""


def render_briefing_html(
    payload: BriefingDeckPayload,
    theme: BriefingTheme,
    config: NotificationConfig | None = None,
) -> str:
    """Render deterministic HTML for Swiss (1-on-1), Editorial (Industry Note), or BMC (Internal) briefing."""
    cfg = config or NotificationConfig()
    palette = BRIEFING_THEME_PALETTES[theme]
    font, w, h = cfg.briefing_font_family, cfg.briefing_viewport_width, cfg.briefing_viewport_height
    if theme == BriefingTheme.SWISS:
        return _render_swiss_body(payload, palette, font, w, h)
    if theme == BriefingTheme.BMC:
        return _render_bmc_body(payload, palette, font, w, h)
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
