import asyncio
import io
from typing import Any
from anthropic import AsyncAnthropic
from google import genai
from google.genai import types
from openai import AsyncOpenAI


async def _transcribe_audio_if_needed(
    audio_items: list[dict[str, Any]],
    openai_key: str,
    gemini_key: str,
) -> str:
    """Transcribes/analyzes uploaded songs or audio so all 3 models can discuss them."""
    if not audio_items:
        return ""
    notes: list[str] = []

    for aud in audio_items:
        transcript = ""
        if openai_key:
            try:
                client = AsyncOpenAI(api_key=openai_key)
                bio = io.BytesIO(aud["bytes"])
                bio.name = aud["filename"] or "audio.mp3"
                res = await client.audio.transcriptions.create(model="whisper-1", file=bio)
                transcript = res.text or ""
            except Exception:
                transcript = ""

        if not transcript and gemini_key:
            try:
                g_client = genai.Client(api_key=gemini_key)
                resp = await asyncio.to_thread(
                    g_client.models.generate_content,
                    model="gemini-2.5-flash",
                    contents=[
                        types.Part.from_bytes(data=aud["bytes"], mime_type=aud["mime_type"]),
                        "Transcribe or describe the lyrics, speech, mood, and content of this audio file in detail.",
                    ],
                )
                transcript = resp.text or ""
            except Exception:
                transcript = ""

        notes.append(f"=== AUDIO FILE: {aud['filename']} ===\n{transcript or '[Audio attached]'}")

    return "\n\n".join(notes)


async def call_gemini(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str,
    images: list[dict[str, Any]],
    audio_items: list[dict[str, Any]],
    enable_google_grounding: bool = False,
) -> dict[str, str]:
    if not api_key:
        return {"provider": "Google Gemini", "model": model, "status": "skipped", "content": "No Gemini API key provided."}
    try:
        client = genai.Client(api_key=api_key)
        contents: list[Any] = [prompt]
        for img in images:
            contents.append(types.Part.from_bytes(data=img["bytes"], mime_type=img["mime_type"]))
        for aud in audio_items:
            contents.append(types.Part.from_bytes(data=aud["bytes"], mime_type=aud["mime_type"]))

        config_kwargs: dict[str, Any] = {
            "system_instruction": system_prompt,
            "temperature": 0.4,
        }
        if enable_google_grounding:
            config_kwargs["tools"] = [{"google_search": {}}]

        resp = await asyncio.to_thread(
            client.models.generate_content,
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        return {"provider": "Google Gemini", "model": model, "status": "ok", "content": resp.text or ""}
    except Exception as exc:
        return {"provider": "Google Gemini", "model": model, "status": "error", "content": f"Error: {str(exc)}"}


async def call_anthropic(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str,
    images: list[dict[str, Any]],
) -> dict[str, str]:
    if not api_key:
        return {"provider": "Anthropic Claude", "model": model, "status": "skipped", "content": "No Anthropic API key provided."}
    try:
        client = AsyncAnthropic(api_key=api_key)
        content_blocks: list[dict[str, Any]] = []
        for img in images:
            content_blocks.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": img["mime_type"],
                        "data": img["base64"],
                    },
                }
            )
        content_blocks.append({"type": "text", "text": prompt})

        resp = await client.messages.create(
            model=model,
            max_tokens=2048,
            system=system_prompt,
            messages=[{"role": "user", "content": content_blocks}],
        )
        text = "".join(block.text for block in resp.content if getattr(block, "type", "") == "text")
        return {"provider": "Anthropic Claude", "model": model, "status": "ok", "content": text}
    except Exception as exc:
        return {"provider": "Anthropic Claude", "model": model, "status": "error", "content": f"Error: {str(exc)}"}


async def call_openai(
    api_key: str,
    model: str,
    prompt: str,
    system_prompt: str,
    images: list[dict[str, Any]],
) -> dict[str, str]:
    if not api_key:
        return {"provider": "OpenAI GPT", "model": model, "status": "skipped", "content": "No OpenAI API key provided."}
    try:
        client = AsyncOpenAI(api_key=api_key)
        user_content: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
        for img in images:
            user_content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{img['mime_type']};base64,{img['base64']}"},
                }
            )

        resp = await client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            temperature=0.4,
        )
        text = resp.choices[0].message.content or ""
        return {"provider": "OpenAI GPT", "model": model, "status": "ok", "content": text}
    except Exception as exc:
        return {"provider": "OpenAI GPT", "model": model, "status": "error", "content": f"Error: {str(exc)}"}


async def run_council_session(
    user_prompt: str,
    mode: str,
    docs_text: str,
    images: list[dict[str, Any]],
    audio_items: list[dict[str, Any]],
    web_context: str,
    history_text: str,
    keys: dict[str, str],
    models: dict[str, str],
    enable_web_search: bool,
) -> dict[str, Any]:
    """
    Runs either:
      - 'discuss': Parallel responses from Google, Anthropic, and OpenAI to the user.
      - 'debate': 2-round model-to-model debate + final consensus synthesis.
    """
    audio_transcript = await _transcribe_audio_if_needed(
        audio_items, openai_key=keys["openai"], gemini_key=keys["gemini"]
    )

    full_context_parts = []
    if history_text:
        full_context_parts.append(f"=== CONVERSATION HISTORY ===\n{history_text}")
    if web_context:
        full_context_parts.append(web_context)
    if docs_text:
        full_context_parts.append(docs_text)
    if audio_transcript:
        full_context_parts.append(audio_transcript)
    full_context_parts.append(f"=== USER REQUEST ===\n{user_prompt}")
    compiled_prompt = "\n\n".join(full_context_parts)

    base_sys = (
        "You are a member of an elite 3-AI Advisory Council (Google Gemini, Anthropic Claude, OpenAI GPT). "
        "Provide insightful, practical, and up-to-date solutions based on the user's uploaded files, images, audio, "
        "and live web search results. Reply in the same language as the user's request."
    )

    round1 = await asyncio.gather(
        call_gemini(
            keys["gemini"], models["gemini"], compiled_prompt, base_sys, images, audio_items, enable_web_search
        ),
        call_anthropic(keys["anthropic"], models["anthropic"], compiled_prompt, base_sys, images),
        call_openai(keys["openai"], models["openai"], compiled_prompt, base_sys, images),
    )

    result: dict[str, Any] = {"mode": mode, "round_1": round1, "round_2_debate": [], "consensus": ""}

    if mode == "debate":
        r1_summary = "\n\n".join(
            f"--- {r['provider']} ({r['model']}) Round 1 ---\n{r['content']}"
            for r in round1
            if r["status"] == "ok"
        )
        debate_prompt = (
            f"Original User Request: {user_prompt}\n\n"
            f"Here are the Round 1 proposals from all council members:\n{r1_summary}\n\n"
            "Now critique the other models' answers directly: point out blind spots, challenge weak assumptions, "
            "highlight what you agree with, and propose a sharper combined solution."
        )
        debate_sys = (
            "You are in Round 2 of a peer-to-peer AI Council Debate. Address the other models constructively, "
            "refine the solution, and keep your response focused and actionable. Reply in the user's language."
        )

        round2 = await asyncio.gather(
            call_gemini(keys["gemini"], models["gemini"], debate_prompt, debate_sys, [], [], False),
            call_anthropic(keys["anthropic"], models["anthropic"], debate_prompt, debate_sys, []),
            call_openai(keys["openai"], models["openai"], debate_prompt, debate_sys, []),
        )
        result["round_2_debate"] = round2

        r2_summary = "\n\n".join(
            f"--- {r['provider']} Round 2 Critique ---\n{r['content']}"
            for r in round2
            if r["status"] == "ok"
        )
        synth_prompt = (
            f"User Request: {user_prompt}\n\n"
            f"Round 1:\n{r1_summary}\n\nRound 2 Debate:\n{r2_summary}\n\n"
            "Synthesize the final, strongest consensus answer and step-by-step action plan combining the best insights."
        )
        if keys["gemini"]:
            synth = await call_gemini(keys["gemini"], models["gemini"], synth_prompt, base_sys, [], [], False)
            result["consensus"] = synth["content"]
        elif keys["openai"]:
            synth = await call_openai(keys["openai"], models["openai"], synth_prompt, base_sys, [])
            result["consensus"] = synth["content"]
        elif keys["anthropic"]:
            synth = await call_anthropic(keys["anthropic"], models["anthropic"], synth_prompt, base_sys, [])
            result["consensus"] = synth["content"]

    return result
