import io
import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from google import genai
from pydantic import BaseModel

from src.server.models.auth_models import UserProfileDTO

from ..auth.dependencies import get_current_user
from ..config.model_ssot import SYSTEM_MODELS
from ..services.prompt_service import prompt_service
from ..services.text_to_speech_service import text_to_speech_service

router = APIRouter(prefix="/api/audio", tags=["audio"])


class TTSRequest(BaseModel):
    text: str = ""
    scene: str = "marketing_pitch"  # e.g., "marketing_pitch", "commander_briefing"
    voice: str | None = None
    agent_data: dict | None = None


@router.post("/generate")
async def generate_audio_stream(
    request: TTSRequest, current_user: UserProfileDTO = Depends(get_current_user)
) -> StreamingResponse:
    """
    Generates TTS audio and returns it as a streaming WAV response.
    If agent_data is provided, it uses an LLM to dynamically generate the script
    based on the scene's prompt template and the data.
    """
    prompt_name = f"tts_{request.scene}"

    # 1. Fetch template from PromptManager
    template = prompt_service.get_prompt(prompt_name)
    # Default fallback if prompt is missing
    if not template or template == "You are a helpful AI assistant.":
        template = "{text}"

    final_text = request.text

    # 2. Semantic Translation by Agent (if agent_data is present)
    if request.agent_data:
        from ..services.llm.gemini_client import generate_content_with_fallback, get_gemini_api_keys

        candidate_keys = await get_gemini_api_keys()
        if not candidate_keys:
            raise HTTPException(status_code=500, detail="No API key for semantic translation")

        model_name = SYSTEM_MODELS["DEFAULT_TEXT"].split("/")[-1]
        system_instruction = prompt_service.get_prompt("CHIEF_OF_STAFF_AUDIO_BRIEFING")

        prompt = (
            f"=== Prompt Template ===\n{template}\n\n"
            f"=== Dashboard Data ===\n{json.dumps(request.agent_data, ensure_ascii=False)}\n\n"
            "Task: Generate the final spoken script based ONLY on the dashboard data provided, "
            "adhering strictly to the style requested in the template. Output the raw text ready for TTS."
        )

        try:
            response = await generate_content_with_fallback(
                model=model_name,
                contents=prompt,
                config={"system_instruction": system_instruction},
                candidate_keys=candidate_keys,
                client_cls=genai.Client,
                context_label="AudioAPI",
            )
            final_text = response.text if response.text else "Failed to generate briefing."
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"LLM translation failed: {str(e)}") from e

    else:
        # 3. Static Formatting (if no agent_data)
        try:
            final_text = template.format(text=request.text)
        except KeyError:
            # If template doesn't have {text}, just append it
            final_text = template + "\n" + request.text

    # 4. Determine Voice Actor
    voice = request.voice
    if not voice:
        # Default voice mapping
        voice = "Charon" if request.scene == "commander_briefing" else "Puck"

    # 5. Call TTS Service
    success, result = await text_to_speech_service.generate_audio(final_text, voice_name=voice)

    if not success or not isinstance(result, bytes):
        raise HTTPException(status_code=500, detail=str(result))

    # 6. Return as In-Memory Streaming Response
    return StreamingResponse(
        io.BytesIO(result), media_type="audio/wav", headers={"Content-Disposition": 'inline; filename="speech.wav"'}
    )
