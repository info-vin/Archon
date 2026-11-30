import io
import uuid
import wave

from google import genai
from google.genai import types

from ..config.logfire_config import get_logger
from ..config.model_ssot import SYSTEM_MODELS
from ..services.token_usage_service import TokenUsageService

logger = get_logger(__name__)


class TextToSpeechService:
    """
    Dedicated service for generating audio using the gemini-3.1-flash-tts-preview model.
    Implements retry mechanisms to gracefully handle Free Tier rate limits.
    """

    @staticmethod
    async def generate_audio(text: str, voice_name: str = "Puck") -> tuple[bool, bytes | str]:
        """
        Generates audio from text using Gemini TTS.
        Returns a tuple of (success_status, audio_bytes_or_error_message).
        The audio bytes are packaged into a valid WAV format suitable for browser playback.
        """
        try:
            from .llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

            candidate_keys = await get_gemini_api_keys()
            if not candidate_keys:
                logger.warning("TTS failed: No valid API key found.")
                return False, "API Key missing."

            # The dedicated TTS model from SSOT
            model_name = SYSTEM_MODELS["TTS_MODEL"].split("/")[-1]

            logger.info(f"Generating TTS audio. Voice: {voice_name}. Text length: {len(text)} characters.")

            config = types.GenerateContentConfig(
                response_modalities=["AUDIO"],
                speech_config=types.SpeechConfig(
                    voice_config=types.VoiceConfig(
                        prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name)
                    )
                ),
            )

            response = await generate_content_with_fallback(
                model=model_name,
                contents=text,
                config=config,
                candidate_keys=candidate_keys,
                client_cls=genai.Client,
                context_label="TextToSpeech",
            )

            if (
                not response.candidates
                or not response.candidates[0].content
                or not response.candidates[0].content.parts
            ):
                feedback = getattr(response, "prompt_feedback", None)
                if feedback and getattr(feedback, "block_reason", None):
                    return False, f"Blocked by API Safety: {feedback.block_reason}"
                return False, "No audio generated (Empty candidates)."

            # Log token usage for ROI calculation
            usage = getattr(response, "usage_metadata", None)
            if usage:
                await TokenUsageService.log_usage(
                    request_id=f"tts-{uuid.uuid4()}",
                    model=model_name,
                    provider="google",
                    input_tokens=int(usage.prompt_token_count or 0),
                    output_tokens=int(usage.candidates_token_count or 0),
                    context_type="Librarian_TTS",
                )

            for part in response.candidates[0].content.parts:
                # Check for inline_data that contains audio (the model returns raw PCM)
                if part.inline_data and part.inline_data.data:
                    raw_audio = part.inline_data.data

                    # Package Raw PCM into WAV format in memory
                    wav_io = io.BytesIO()
                    with wave.open(wav_io, "wb") as wf:
                        wf.setnchannels(1)  # Mono
                        wf.setsampwidth(2)  # 16-bit
                        wf.setframerate(24000)  # 24kHz
                        wf.writeframes(raw_audio)

                    wav_bytes = wav_io.getvalue()
                    return True, wav_bytes

            return False, "No audio part found in the response."
        except Exception as e:
            logger.error(f"TTS generation failed: {str(e)}")
            raise e  # Let retry_with_backoff handle it; if it exhausts retries it will propagate


# Singleton export
text_to_speech_service = TextToSpeechService()
