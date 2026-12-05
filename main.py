import os
from typing import Optional

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from council_engine import run_council_session
from file_processor import process_uploaded_assets
from memory_store import (
    clear_session_memory,
    compress_old_turns_if_needed,
    format_memory_for_prompt,
    get_session_memory,
    list_sessions,
    save_turn,
    update_pinned_facts,
)
from web_search import format_search_context, search_web

app = FastAPI(
    title="AI Council Arena — Gemini + Claude + GPT (With Persistent Memory)",
    version="1.2.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "ai-council-backend"}


@app.get("/api/sessions")
def list_sessions_endpoint() -> dict:
    return {"sessions": list_sessions()}


@app.get("/api/memory/{session_id}")
def get_memory_endpoint(session_id: str) -> dict:
    return get_session_memory(session_id.strip() or "default")


@app.post("/api/memory/{session_id}")
def save_memory_endpoint(session_id: str, pinned_facts: str = Body(..., embed=True)) -> dict:
    return update_pinned_facts(session_id.strip() or "default", pinned_facts)


@app.delete("/api/memory/{session_id}")
def delete_memory_endpoint(session_id: str) -> dict:
    clear_session_memory(session_id.strip() or "default")
    return {"status": "cleared", "session_id": session_id}


@app.post("/api/council")
async def council_endpoint(
    prompt: str = Form(...),
    session_id: str = Form("default"),
    mode: str = Form("discuss"),  # "discuss" or "debate"
    enable_web_search: bool = Form(True),
    gemini_key: Optional[str] = Form(None),
    anthropic_key: Optional[str] = Form(None),
    openai_key: Optional[str] = Form(None),
    tavily_key: Optional[str] = Form(None),
    gemini_model: str = Form("gemini-2.5-flash"),
    anthropic_model: str = Form("claude-3-7-sonnet-latest"),
    openai_model: str = Form("gpt-4o"),
    files: list[UploadFile] = File(default=[]),
    images: list[UploadFile] = File(default=[]),
    audio_files: list[UploadFile] = File(default=[]),
) -> dict:
    if not prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    keys = {
        "gemini": (gemini_key or "").strip() or os.getenv("GEMINI_API_KEY", "").strip(),
        "anthropic": (anthropic_key or "").strip() or os.getenv("ANTHROPIC_API_KEY", "").strip(),
        "openai": (openai_key or "").strip() or os.getenv("OPENAI_API_KEY", "").strip(),
        "tavily": (tavily_key or "").strip() or os.getenv("TAVILY_API_KEY", "").strip(),
    }

    if not any([keys["gemini"], keys["anthropic"], keys["openai"]]):
        raise HTTPException(
            status_code=400,
            detail="Provide at least one API key (Gemini, Anthropic, or OpenAI).",
        )

    clean_session = session_id.strip() or "default"
    memory = get_session_memory(clean_session)
    memory_context = format_memory_for_prompt(memory)

    assets = await process_uploaded_assets(files=files, images=images, audio_files=audio_files)

    web_results = []
    web_context = ""
    if enable_web_search:
        web_results = await search_web(prompt, tavily_key=keys["tavily"], max_results=5)
        web_context = format_search_context(web_results)

    result = await run_council_session(
        user_prompt=prompt.strip(),
        mode="debate" if mode == "debate" else "discuss",
        docs_text=assets["combined_docs_text"],
        images=assets["images"],
        audio_items=assets["audio"],
        web_context=web_context,
        history_text=memory_context,
        keys=keys,
        models={
            "gemini": gemini_model.strip() or "gemini-2.5-flash",
            "anthropic": anthropic_model.strip() or "claude-3-7-sonnet-latest",
            "openai": openai_model.strip() or "gpt-4o",
        },
        enable_web_search=enable_web_search,
    )

    best_reply = result.get("consensus") or "\n\n".join(
        f"[{r['provider']}]: {r['content'][:1200]}"
        for r in result.get("round_1", [])
        if r.get("status") == "ok"
    )
    save_turn(clean_session, prompt.strip(), best_reply)
    await compress_old_turns_if_needed(
        clean_session, gemini_key=keys["gemini"], openai_key=keys["openai"]
    )

    updated_memory = get_session_memory(clean_session)
    result["uploaded_counts"] = assets["counts"]
    result["web_sources"] = web_results
    result["memory_status"] = {
        "session_id": clean_session,
        "total_messages": updated_memory["total_messages"],
        "rolling_summary": updated_memory["rolling_summary"],
        "display_messages": updated_memory["display_messages"],
    }
    return result
