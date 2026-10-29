import base64
import io
import logging
import os
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx

from app.config import load_prompt, settings

log = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx"}
VISION_PROMPT = load_prompt("VISION_PROMPT.md", "Opisz szczegółowo co przedstawia ten obraz. Odpowiadaj po polsku.")
QUESTIONS_PROMPT = load_prompt("QUESTIONS_PROMPT.md", (
    "Poniżej znajduje się fragment dokumentu biznesowego. "
    "Wygeneruj dokładnie 3 pytania po polsku, jakie mógłby zadać pracownik firmy, "
    "szukając informacji zawartych w tym fragmencie. "
    "Nie odwołuj się do słów 'fragment', 'dokument' ani 'tekst'. "
    "Pisz tylko pytania, jedno per linia, bez numeracji ani dodatkowego tekstu.\n\n"
    "Fragment:\n{text}"
))
RASTER_MAX_TEXT_CHARS = int(os.getenv("RASTER_MAX_TEXT_CHARS", "200"))


@dataclass
class Image:
    id: str
    page_num: int
    origin: str             
    png: bytes
    width: int | None
    height: int | None


@dataclass
class ChunkData:
    content: str
    page_num: int | None
    block_type: str         



def _to_png(raw: bytes) -> tuple[bytes, int, int] | None:
    from PIL import Image as PILImage
    try:
        img = PILImage.open(io.BytesIO(raw))
        w, h = img.size
        if w < settings.MIN_IMAGE_WIDTH or h < settings.MIN_IMAGE_HEIGHT:
            return None
        if img.mode not in ("RGB", "RGBA", "L"):
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue(), w, h
    except Exception:
        return None


def _table_to_md(rows: list) -> str:
    lines = []
    for i, row in enumerate(rows or []):
        lines.append("| " + " | ".join(str(c or "").replace("\n", " ").strip() for c in row) + " |")
        if i == 0:
            lines.append("|" + "|".join(["---"] * len(row)) + "|")
    return "\n".join(lines)


def _convert_to_pdf(path: Path, work_dir: Path) -> Path:
    result = subprocess.run(
        ["soffice", f"-env:UserInstallation={(work_dir / 'lo-profile').as_uri()}", "--headless",
         "--convert-to", "pdf", "--outdir", str(work_dir), str(path)],
        capture_output=True, text=True, timeout=settings.CONVERT_TIMEOUT)
    pdf = work_dir / (path.stem + ".pdf")
    if result.returncode != 0 or not pdf.exists():
        raise RuntimeError(f"Konwersja do PDF nie powiodła się: {result.stderr.strip()[:500]}")
    return pdf

def _is_horizontal_char(obj) -> bool:
    if obj.get("object_type") != "char":
        return True
    m = obj.get("matrix")
    if not m:
        return True
    return abs(m[1]) < 0.01 and abs(m[2]) < 0.01
 
 
def _outside_bboxes(bboxes):
    def keep(obj) -> bool:
        if "x0" not in obj or "top" not in obj:
            return True
        cx = (obj["x0"] + obj["x1"]) / 2
        cy = (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= cx <= x1 and top <= cy <= bottom for x0, top, x1, bottom in bboxes)
    return keep
 
 
def extract(filename: str, data: bytes, progress=lambda s: None) -> tuple[list[dict], list[Image]]:
    import fitz
    import pdfplumber
 
    ext = os.path.splitext(filename)[1].lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Nieobsługiwany format: {ext}")
 
    blocks: list[dict] = []
    images: list[Image] = []
 
    def add_image(png: bytes, page: int, origin: str, w, h):
        img = Image(str(uuid.uuid4()), page, origin, png, w, h)
        images.append(img)
        blocks.append({"type": "image", "image_id": img.id, "page": page})
 
    with tempfile.TemporaryDirectory(prefix="extract-") as tmp:
        work = Path(tmp)
        src = work / f"input{ext}"
        src.write_bytes(data)
        if ext != ".pdf":
            progress("Konwersja do PDF...")
            src = _convert_to_pdf(src, work)
 
        fitz_doc = fitz.open(src)
        seen_xrefs: set[int] = set()
        doc_title = ""  
        try:
            with pdfplumber.open(src) as pdf:
                total = len(pdf.pages)
                for page_num, raw_page in enumerate(pdf.pages, start=1):
                    progress(f"Ekstrakcja: strona {page_num}/{total}")
                    fitz_page = fitz_doc[page_num - 1]
 
                    page = raw_page.filter(_is_horizontal_char)
 
                    full_text = (page.extract_text() or "").strip()
                    if not doc_title and full_text:
                        doc_title = full_text.splitlines()[0].strip()[:150]
 
                    table_bboxes = []
                    try:
                        found = page.find_tables()
                    except Exception:
                        found = []
                    for t in found:
                        try:
                            md = _table_to_md(t.extract())
                        except Exception:
                            md = None
                        if md:
                            
                            content = f"{doc_title}\n\n{md}" if doc_title else md
                            blocks.append({"type": "table", "content": content, "page": page_num})
                            table_bboxes.append(t.bbox)
 
                    text_page = page.filter(_outside_bboxes(table_bboxes)) if table_bboxes else page
                    if page_text := (text_page.extract_text() or "").strip():
                        blocks.append({"type": "text", "content": page_text, "page": page_num})
 
                    page_images = fitz_page.get_images(full=True)
                    for info in page_images:
                        xref = info[0]
                        if xref in seen_xrefs:
                            continue
                        seen_xrefs.add(xref)
                        try:
                            if png := _to_png(fitz_doc.extract_image(xref)["image"]):
                                add_image(png[0], page_num, "raster_embedded", png[1], png[2])
                        except Exception as e:
                            log.warning("Pominięto obraz xref=%s: %s", xref, e)
 
                    if (len(fitz_page.get_drawings()) >= settings.VECTOR_DRAWING_THRESHOLD
                            and not page_images
                            and len(full_text) < RASTER_MAX_TEXT_CHARS):
                        zoom = settings.PDF_RASTER_DPI / 72
                        pix = fitz_page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
                        add_image(pix.tobytes("png"), page_num, "vector_rasterized", pix.width, pix.height)
        finally:
            fitz_doc.close()
    return blocks, images



def chunk_text(text: str) -> list[str]:
    words = text.split()
    size, overlap, min_words = settings.CHUNK_SIZE, settings.CHUNK_OVERLAP, settings.MIN_CHUNK_WORDS
    if len(words) <= size:
        return [text] if len(words) >= min_words else []
    chunks, start = [], 0
    while start < len(words):
        window = words[start:start + size]
        if len(window) >= min_words:
            chunks.append(" ".join(window))
        if start + size >= len(words):
            break
        start += max(1, size - overlap)
    return chunks


def build_chunks(blocks: list[dict], image_descriptions: dict[str, str]) -> list[ChunkData]:
    out: list[ChunkData] = []
    for b in blocks:
        page = b.get("page")
        if b["type"] == "text":
            out.extend(ChunkData(c, page, "text") for c in chunk_text(b["content"]))
            continue
        if b["type"] == "table":
            content, kind = b["content"], "table"
        elif desc := image_descriptions.get(b.get("image_id")):
            content, kind = f"[OBRAZ str.{page}]: {desc}", "image_description"
        else:
            continue
        if len(content.split()) >= settings.MIN_CHUNK_WORDS:
            out.append(ChunkData(content, page, kind))
    return out



def embed(texts: list[str]) -> list[list[float]]:
    resp = httpx.post(f"{settings.OLLAMA_URL}/api/embed", timeout=settings.EMBED_TIMEOUT, json={
        "model": settings.EMBED_MODEL, "input": texts, "keep_alive": settings.OLLAMA_KEEP_ALIVE})
    resp.raise_for_status()
    return resp.json()["embeddings"]


def _generate(model: str, prompt: str, num_predict: int, timeout: float, images: list[bytes] | None = None) -> str:
    body = {"model": model, "prompt": prompt, "stream": False,
            "options": {"temperature": 0.1, "num_predict": num_predict}}
    if images:
        body["images"] = [base64.b64encode(i).decode() for i in images]
    resp = httpx.post(f"{settings.OLLAMA_URL}/api/generate", json=body, timeout=timeout)
    resp.raise_for_status()
    return resp.json().get("response", "").strip()


def _questions_prompt(content: str) -> str:
    if "{text}" in QUESTIONS_PROMPT:
        return QUESTIONS_PROMPT.replace("{text}", content)
    return f"{QUESTIONS_PROMPT}\n\nFragment:\n{content}"


def questions_for(content: str) -> str:
    try:
        return _generate(settings.INDEXING_MODEL, _questions_prompt(content[:800]), 150,
                         settings.QUESTIONS_TIMEOUT)
    except httpx.HTTPStatusError as e:
        log.warning("Generowanie pytań nie powiodło się: %s", e)
        return ""


def vision_suggestion(png: bytes) -> str:
    try:
        return _generate(settings.VISION_MODEL, VISION_PROMPT, 512, settings.VISION_TIMEOUT, images=[png])
    except Exception as e:
        log.warning("Podpowiedź AI dla obrazu nie powiodła się: %s", e)
        return ""
