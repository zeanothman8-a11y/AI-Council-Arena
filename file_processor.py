import base64
import io
from typing import Any
import fitz  # PyMuPDF
from docx import Document
from fastapi import HTTPException, UploadFile

MAX_DOCS = 15
MAX_IMAGES = 15
MAX_AUDIO = 5

TEXT_EXTENSIONS = (
    ".txt", ".md", ".csv", ".json", ".py", ".js", ".ts", ".jsx", ".tsx",
    ".html", ".css", ".sql", ".yaml", ".yml", ".xml", ".log",
)


async def process_uploaded_assets(
    files: list[UploadFile] | None = None,
    images: list[UploadFile] | None = None,
    audio_files: list[UploadFile] | None = None,
) -> dict[str, Any]:
    """
    Processes up to 15 documents, 15 images, and audio/song files into unified payloads
    compatible with Google Gemini, Anthropic Claude, and OpenAI GPT.
    """
    files = [f for f in (files or []) if f and f.filename]
    images = [img for img in (images or []) if img and img.filename]
    audio_files = [a for a in (audio_files or []) if a and a.filename]

    if len(files) > MAX_DOCS:
        raise HTTPException(status_code=400, detail=f"Maximum {MAX_DOCS} documents allowed.")
    if len(images) > MAX_IMAGES:
        raise HTTPException(status_code=400, detail=f"Maximum {MAX_IMAGES} images allowed.")
    if len(audio_files) > MAX_AUDIO:
        raise HTTPException(status_code=400, detail=f"Maximum {MAX_AUDIO} audio files allowed.")

    doc_texts: list[str] = []
    for f in files:
        raw = await f.read()
        if not raw:
            continue
        name = f.filename or "file"
        lower = name.lower()
        extracted = ""

        if lower.endswith(".pdf"):
            pdf = fitz.open(stream=raw, filetype="pdf")
            try:
                pages = [f"[Page {i+1}]\n{pdf[i].get_text('text').strip()}" for i in range(len(pdf))]
                extracted = "\n".join(pages)
            finally:
                pdf.close()
        elif lower.endswith(".docx"):
            doc = Document(io.BytesIO(raw))
            extracted = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        elif lower.endswith(TEXT_EXTENSIONS) or "." not in lower:
            extracted = raw.decode("utf-8", errors="ignore")
        else:
            extracted = f"[Binary/Unsupported text preview for {name}, size={len(raw)} bytes]"

        doc_texts.append(f"=== DOCUMENT: {name} ===\n{extracted[:18000]}")

    processed_images: list[dict[str, Any]] = []
    for img in images:
        raw = await img.read()
        if not raw:
            continue
        mime = img.content_type or "image/jpeg"
        if mime not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
            mime = "image/jpeg"
        processed_images.append(
            {
                "filename": img.filename,
                "mime_type": mime,
                "bytes": raw,
                "base64": base64.b64encode(raw).decode("utf-8"),
            }
        )

    processed_audio: list[dict[str, Any]] = []
    for aud in audio_files:
        raw = await aud.read()
        if not raw:
            continue
        mime = aud.content_type or "audio/mpeg"
        processed_audio.append(
            {
                "filename": aud.filename,
                "mime_type": mime,
                "bytes": raw,
            }
        )

    return {
        "combined_docs_text": "\n\n".join(doc_texts),
        "images": processed_images,
        "audio": processed_audio,
        "counts": {
            "documents": len(doc_texts),
            "images": len(processed_images),
            "audio": len(processed_audio),
        },
    }
