"""B2B vertical promo video & YouTube Shorts generator (Hook -> Problem -> Agitation -> Solution/Trade-off -> CTA)."""

from __future__ import annotations

import asyncio
import html
import io
import shutil
import tempfile
import uuid
import wave
from pathlib import Path
from typing import Any, TypedDict

from src.server.config.logfire_config import get_logger
from src.server.config.model_ssot import SYSTEM_MODELS
from src.server.schemas.settings import NotificationConfig
from src.server.services.prompt_service import prompt_service
from src.server.services.text_to_speech_service import TextToSpeechService
from src.server.services.token_usage_service import TokenUsageService
from src.server.utils import safe_json_loads

from .briefing_renderer import BRIEFING_THEME_PALETTES, BriefingTheme, render_html_pages_to_pngs

logger = get_logger(__name__)

_SWISS = BRIEFING_THEME_PALETTES[BriefingTheme.SWISS]
_EDITORIAL = BRIEFING_THEME_PALETTES[BriefingTheme.EDITORIAL]

_SEGMENT_PALETTES = [
    {"bg": "#090D16", "card_bg": "rgba(15, 23, 42, 0.85)", "card_border": "rgba(239, 68, 68, 0.35)", "grid": "rgba(255, 255, 255, 0.045)", "glow": "rgba(239, 68, 68, 0.22)", "ink": "#F8FAFC", "muted": "#94A3B8", "accent": "#EF4444", "pill_bg": "rgba(239, 68, 68, 0.16)"},
    {"bg": "#16110D", "card_bg": "rgba(28, 25, 23, 0.88)", "card_border": "rgba(245, 158, 11, 0.38)", "grid": "rgba(255, 255, 255, 0.04)", "glow": "rgba(245, 158, 11, 0.20)", "ink": _EDITORIAL["bg"], "muted": "#A8A29E", "accent": "#F59E0B", "pill_bg": "rgba(245, 158, 11, 0.16)"},
    {"bg": "#F8FAFC", "card_bg": _SWISS["bg"], "card_border": "rgba(37, 99, 235, 0.28)", "grid": "rgba(15, 23, 42, 0.04)", "glow": "rgba(37, 99, 235, 0.14)", "ink": _SWISS["ink"], "muted": _SWISS["muted"], "accent": _SWISS["accent"], "pill_bg": "#EFF6FF"},
    {"bg": "#0B1320", "card_bg": "rgba(15, 23, 42, 0.90)", "card_border": "rgba(16, 185, 129, 0.35)", "grid": "rgba(255, 255, 255, 0.04)", "glow": "rgba(16, 185, 129, 0.18)", "ink": "#F8FAFC", "muted": "#94A3B8", "accent": "#10B981", "pill_bg": "rgba(16, 185, 129, 0.16)"},
    {"bg": _EDITORIAL["bg"], "card_bg": _SWISS["bg"], "card_border": "rgba(180, 83, 9, 0.30)", "grid": "rgba(28, 25, 23, 0.04)", "glow": "rgba(180, 83, 9, 0.14)", "ink": _EDITORIAL["ink"], "muted": _EDITORIAL["muted"], "accent": _EDITORIAL["accent"], "pill_bg": "#FEF3C7"},
]


class PromoVideoResult(TypedDict):
    video_bytes: bytes
    hd_video_bytes: bytes | None
    voiceover: str
    yt_title: str
    yt_description: str
    yt_tags: list[str]
    tts_duration_sec: float
    llm_input_tokens: int
    llm_output_tokens: int
    video_size_bytes: int


def _render_headline_html(raw_headline: str, highlight: str) -> str:
    escaped = html.escape(raw_headline.strip()).replace("\n", "<br>")
    hl = html.escape(highlight.strip())
    if hl and hl in escaped:
        return escaped.replace(hl, f'<span class="hl">{hl}</span>', 1)
    return escaped


def _build_widget_html(
    step: int, beat: dict[str, Any], palette: dict[str, str], config: NotificationConfig, total_beats: int = 5
) -> str:
    left = html.escape(str(beat.get("widget_left") or "產線設備"))
    mid = html.escape(str(beat.get("widget_mid") or "人工處理"))
    right = html.escape(str(beat.get("widget_right") or "ERP 系統"))
    if step >= total_beats - 1:
        cta_label = html.escape(str(beat.get("cta_label") or beat.get("widget_mid") or config.promo_video_default_cta_label))
        return f'<div class="cta-btn" style="background:{palette["accent"]}">{cta_label}</div>'
    if step == 0:
        return (
            '<div class="mini-card">'
            '<div class="mini-row"><span class="dot red"></span>'
            f'<span class="mono">{left}</span>'
            f'<span class="badge-err">{mid}</span></div>'
            '<div class="mini-bars"><div class="bar-line w80"></div>'
            '<div class="bar-line w60 err"></div></div></div>'
        )
    if step == 1:
        return (
            '<div class="mini-card flow">'
            f'<div class="node">{left}</div>'
            f'<div class="connector broken">✕ {mid}</div>'
            f'<div class="node">{right}</div></div>'
        )
    return (
        '<div class="mini-card flow ok">'
        f'<div class="node ok">{left}</div>'
        f'<div class="connector ok">⚡ {mid} ▶</div>'
        f'<div class="node ok">{right}</div></div>'
    )


def build_promo_beat_html(step: int, beat: dict[str, Any], config: NotificationConfig, total_beats: int = 5) -> str:
    """Build a 9:16 storyboard beat HTML document with top progress bar and safe-zone caption."""
    p = _SEGMENT_PALETTES[step % len(_SEGMENT_PALETTES)]
    segs = "".join(
        f'<div class="seg" style="background:{_SEGMENT_PALETTES[i % len(_SEGMENT_PALETTES)]["accent"] if i <= step else p["muted"] + "33"}"></div>'
        for i in range(total_beats)
    )
    headline_html = _render_headline_html(str(beat.get("headline") or ""), str(beat.get("highlight") or ""))
    widget_html = _build_widget_html(step, beat, p, config, total_beats=total_beats)
    return f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8" /><style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {config.promo_video_width}px; height: {config.promo_video_height}px;
    background: {p["bg"]}; color: {p["ink"]}; font-family: {config.briefing_font_family}; overflow: hidden;
  }}
  .canvas {{
    width: 100%; height: 100%; padding: 86px 84px 230px 84px;
    display: flex; flex-direction: column; justify-content: space-between;
    background-image:
      radial-gradient(circle at 86% 18%, {p["glow"]} 0%, transparent 48%),
      linear-gradient(to right, {p["grid"]} 1px, transparent 1px),
      linear-gradient(to bottom, {p["grid"]} 1px, transparent 1px);
    background-size: 100% 100%, 56px 56px, 56px 56px;
  }}
  .top-bar {{ display: flex; flex-direction: column; gap: 34px; }}
  .progress-track {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; width: 100%; }}
  .seg {{ height: 8px; border-radius: 999px; }}
  .tag {{
    align-self: flex-start; padding: 15px 28px; border-radius: 999px;
    background: {p["pill_bg"]}; color: {p["accent"]}; font-size: 28px; font-weight: 800; letter-spacing: 0.1em;
  }}
  .hero {{ display: flex; flex-direction: column; gap: 48px; }}
  .headline {{ font-size: 90px; line-height: 1.18; font-weight: 900; letter-spacing: -0.02em; }}
  .headline .hl {{
    color: {p["accent"]}; background: {p["pill_bg"]}; padding: 2px 16px; border-radius: 16px; display: inline-block;
  }}
  .metric-box {{ border-left: 10px solid {p["accent"]}; padding: 8px 0 8px 38px; }}
  .metric-val {{ font-size: 108px; line-height: 1.05; font-weight: 900; color: {p["accent"]}; }}
  .metric-label {{ margin-top: 14px; font-size: 36px; line-height: 1.35; color: {p["muted"]}; font-weight: 600; }}
  .mini-card {{
    background: {p["card_bg"]}; border: 2px solid {p["card_border"]}; border-radius: 26px;
    padding: 32px 34px; box-shadow: 0 20px 50px rgba(0,0,0,0.12);
  }}
  .mini-row {{ display: flex; align-items: center; gap: 16px; margin-bottom: 24px; }}
  .dot.red {{ width: 16px; height: 16px; border-radius: 50%; background: #EF4444; flex-shrink: 0; }}
  .mono {{ font-size: 26px; font-weight: 600; color: {p["muted"]}; flex: 1; }}
  .badge-err {{
    font-size: 24px; font-weight: 800; color: #FCA5A5; background: rgba(239,68,68,0.22);
    padding: 8px 18px; border-radius: 999px;
  }}
  .mini-bars {{ display: flex; flex-direction: column; gap: 14px; }}
  .bar-line {{ height: 14px; border-radius: 999px; background: rgba(148,163,184,0.22); }}
  .bar-line.w80 {{ width: 82%; }}
  .bar-line.w60.err {{ width: 58%; background: rgba(239,68,68,0.65); }}
  .mini-card.flow {{ display: flex; align-items: center; justify-content: space-between; gap: 14px; }}
  .node {{
    padding: 20px 24px; border-radius: 18px; background: rgba(255,255,255,0.06);
    border: 2px solid rgba(255,255,255,0.14); font-size: 28px; font-weight: 800; color: {p["ink"]}; white-space: nowrap;
  }}
  .node.ok {{ background: #F1F5F9; border-color: #CBD5E1; }}
  .connector {{ font-size: 23px; font-weight: 800; padding: 12px 16px; border-radius: 999px; white-space: nowrap; }}
  .connector.broken {{ color: #FBBF24; background: rgba(245,158,11,0.16); border: 1px dashed rgba(245,158,11,0.55); }}
  .connector.ok {{ color: #2563EB; background: #DBEAFE; }}
  .cta-btn {{
    color: #FFFFFF; font-size: 38px; font-weight: 800; text-align: center;
    padding: 30px 40px; border-radius: 22px; box-shadow: 0 18px 40px rgba(180,83,9,0.28);
  }}
  .caption-pill {{
    background: {p["card_bg"]}; border: 1.5px solid {p["card_border"]}; border-radius: 22px;
    padding: 28px 34px; font-size: 40px; line-height: 1.4; font-weight: 700; color: {p["ink"]}; text-align: center;
  }}
</style></head>
<body><div class="canvas">
  <div class="top-bar"><div class="progress-track">{segs}</div><div class="tag">{html.escape(str(beat.get("tag") or ""))}</div></div>
  <div class="hero">
    <div class="headline">{headline_html}</div>
    <div class="metric-box">
      <div class="metric-val">{html.escape(str(beat.get("metric") or ""))}</div>
      <div class="metric-label">{html.escape(str(beat.get("metric_label") or ""))}</div>
    </div>
    {widget_html}
  </div>
  <div class="caption-pill">{html.escape(str(beat.get("caption") or ""))}</div>
</div></body></html>"""


async def distill_promo_script(title: str, content: str, config: NotificationConfig) -> tuple[dict[str, Any], int, int]:
    """Distill an article into an N-beat B2B Shorts script strictly capped by SSOT."""
    from google import genai
    from google.genai import types

    from src.server.services.llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

    keys = await get_gemini_api_keys()
    if not keys:
        raise RuntimeError("Missing Gemini API key for promo video script generation")

    expected_beats = max(1, len([x for x in config.promo_video_beat_durations.split(",") if x.strip()]))
    sys_prompt = prompt_service.get_prompt("BOB_PROMO_VIDEO_SCRIPT")
    model = SYSTEM_MODELS["DEFAULT_TEXT"].split("/")[-1]
    resp = await generate_content_with_fallback(
        model=model,
        contents=(
            f"Title: {title}\nMax voiceover chars: {config.promo_video_max_tts_chars}\n"
            f"Beats required: {expected_beats}\n\nArticle:\n{content[:config.promo_video_source_max_chars]}"
        ),
        config=types.GenerateContentConfig(
            system_instruction=sys_prompt,
            response_mime_type="application/json",
        ),
        candidate_keys=keys,
        client_cls=genai.Client,
        context_label="PromoVideoService.distill",
    )
    usage = getattr(resp, "usage_metadata", None)
    in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
    out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
    await TokenUsageService.log_usage(
        request_id=f"promo-llm-{uuid.uuid4().hex[:8]}",
        model=model,
        provider="google",
        input_tokens=in_tok,
        output_tokens=out_tok,
        context_type="promo_video_script",
    )
    parsed = safe_json_loads(resp.text or "{}")
    beats = parsed.get("beats") if isinstance(parsed, dict) else None
    voiceover = str((parsed or {}).get("voiceover") or "").strip()
    if not isinstance(beats, list) or len(beats) != expected_beats or not voiceover:
        raise ValueError(f"LLM promo script did not return valid {expected_beats}-beat JSON with voiceover")
    if len(voiceover) > config.promo_video_max_tts_chars:
        voiceover = voiceover[: config.promo_video_max_tts_chars]
    yt_title = str((parsed or {}).get("yt_title") or f"{title[:75]} #Shorts").strip()
    yt_desc = str((parsed or {}).get("yt_description") or f"{voiceover}\n\n#Shorts #AI落地 #B2B顧問").strip()
    raw_tags = (parsed or {}).get("yt_tags")
    yt_tags = [str(t).strip().lstrip("#") for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else ["AI落地", "B2B顧問", "Shorts"]
    return {
        "voiceover": voiceover,
        "beats": beats,
        "yt_title": yt_title,
        "yt_description": yt_desc,
        "yt_tags": yt_tags,
    }, in_tok, out_tok


async def _run_ffmpeg_encode(
    png_paths: list[Path],
    wav_path: Path,
    out_mp4: Path,
    filters: list[str],
    cfg: NotificationConfig,
    *,
    crf: int,
    maxrate: str,
    bufsize: str,
) -> bytes:
    """Run ffmpeg H.264/AAC encoding with specified quality profile and return MP4 bytes."""
    args = ["-y", *[arg for p_path in png_paths for arg in ("-i", str(p_path))], "-i", str(wav_path)]
    args.extend(
        [
            "-filter_complex", ";".join(filters), "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", str(crf),
            "-maxrate", maxrate, "-bufsize", bufsize,
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", cfg.promo_video_audio_bitrate,
            "-t", str(cfg.promo_video_duration_sec), "-movflags", "+faststart", str(out_mp4),
        ]
    )
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {stderr.decode('utf-8', 'ignore')[-500:]}")
    return out_mp4.read_bytes()


async def generate_promo_video(
    title: str,
    content: str,
    config: NotificationConfig | None = None,
    *,
    include_youtube_hd: bool = False,
) -> PromoVideoResult:
    """Generate a 9:16 H.264 MP4 B2B Shorts video (plus optional HD YouTube track) from an article."""
    cfg = config or NotificationConfig()
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg binary is required on PATH to encode promo MP4 videos")

    script, in_tok, out_tok = await distill_promo_script(title, content, cfg)
    ok, audio_res = await TextToSpeechService.generate_audio(script["voiceover"], voice_name=cfg.promo_video_voice)
    if not ok or not isinstance(audio_res, bytes):
        raise RuntimeError(f"TTS generation failed for promo video: {audio_res!r}")

    with wave.open(io.BytesIO(audio_res), "rb") as wf:
        tts_duration = wf.getnframes() / float(wf.getframerate())

    with tempfile.TemporaryDirectory(prefix="archon_promo_") as tmp:
        tmp_dir = Path(tmp)
        wav_path = tmp_dir / "voice.wav"
        wav_path.write_bytes(audio_res)

        total_beats = len(script["beats"])
        html_pages = [build_promo_beat_html(idx, beat, cfg, total_beats=total_beats) for idx, beat in enumerate(script["beats"])]
        png_bytes_list = await render_html_pages_to_pngs(
            html_pages,
            width=cfg.promo_video_width,
            height=cfg.promo_video_height,
            device_scale=1,
        )
        png_paths: list[Path] = []
        for idx, png_bytes in enumerate(png_bytes_list):
            png_path = tmp_dir / f"beat_{idx}.png"
            png_path.write_bytes(png_bytes)
            png_paths.append(png_path)

        durations = [float(x.strip()) for x in cfg.promo_video_beat_durations.split(",") if x.strip()]
        if len(durations) != total_beats:
            raise ValueError(f"PROMO_VIDEO_BEAT_DURATIONS must have {total_beats} values, got {cfg.promo_video_beat_durations}")
        fps, w, h, xfade_dur = cfg.promo_video_fps, cfg.promo_video_width, cfg.promo_video_height, cfg.promo_video_transition_sec
        filters = [
            (
                f"[{i}:v]scale={w}:{h},zoompan=z='min(zoom+0.0005,1.05)':d={int(dur * fps)}:"
                f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps},format=yuv420p,setsar=1[v{i}]"
            )
            for i, dur in enumerate(durations)
        ]
        transitions = [t.strip() for t in cfg.promo_video_transitions.split(",") if t.strip()]
        if len(transitions) != total_beats - 1:
            raise ValueError(f"PROMO_VIDEO_TRANSITIONS must have {total_beats - 1} values, got {cfg.promo_video_transitions}")
        cum = 0.0
        prev = "v0"
        for i, trans in enumerate(transitions):
            cum += durations[i] - xfade_dur
            nxt = "vout" if i == len(transitions) - 1 else f"v0{i + 1}"
            filters.append(f"[{prev}][v{i + 1}]xfade=transition={trans}:duration={xfade_dur:.2f}:offset={cum:.2f}[{nxt}]")
            prev = nxt

        audio_idx = total_beats
        if tts_duration > cfg.promo_video_duration_sec - 0.2:
            tempo = min(tts_duration / (cfg.promo_video_duration_sec - 0.4), cfg.promo_video_max_tempo)
            filters.append(f"[{audio_idx}:a]atempo={tempo:.3f},apad=whole_dur={cfg.promo_video_duration_sec}[aout]")
        else:
            filters.append(f"[{audio_idx}:a]apad=whole_dur={cfg.promo_video_duration_sec}[aout]")

        video_bytes = await _run_ffmpeg_encode(
            png_paths, wav_path, tmp_dir / "promo.mp4", filters, cfg,
            crf=cfg.promo_video_crf, maxrate=cfg.promo_video_maxrate, bufsize=cfg.promo_video_bufsize,
        )
        hd_bytes = (
            await _run_ffmpeg_encode(
                png_paths, wav_path, tmp_dir / "promo_hd.mp4", filters, cfg,
                crf=cfg.youtube_video_crf, maxrate=cfg.youtube_video_maxrate, bufsize=cfg.youtube_video_bufsize,
            )
            if include_youtube_hd
            else None
        )

    return {
        "video_bytes": video_bytes,
        "hd_video_bytes": hd_bytes,
        "voiceover": script["voiceover"],
        "yt_title": script["yt_title"],
        "yt_description": script["yt_description"],
        "yt_tags": script["yt_tags"],
        "tts_duration_sec": round(tts_duration, 2),
        "llm_input_tokens": in_tok,
        "llm_output_tokens": out_tok,
        "video_size_bytes": len(video_bytes),
    }
