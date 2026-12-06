import io
import logging
import os
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

from shared import ollama
from shared.config import load_prompt, settings
from shared.pipeline import SUPPORTED_EXTENSIONS

log = logging.getLogger(__name__)

VISION_PROMPT = load_prompt("VISION_PROMPT.md", "Opisz szczegółowo co przedstawia ten obraz. Odpowiadaj po polsku.")
RASTER_MAX_TEXT_CHARS = int(os.getenv("RASTER_MAX_TEXT_CHARS", "200"))
TABLE_EDGE_BOTTOM, TABLE_EDGE_TOP = 0.70, 0.25   


@dataclass
class Image:
    id: str
    page_num: int
    origin: str
    png: bytes
    width: int | None
    height: int | None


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


def _clean_rows(rows: list) -> list[list[str]]:
    out = [[str(c or "").replace("\n", " ").strip() for c in row] for row in rows or []]
    return [r for r in out if any(r)]


def _join_rows(a: list[str], b: list[str]) -> list[str]:
    return [f"{x} {y}".strip() for x, y in zip(a, b)]


def _merge_page_tables(tables: list[dict]) -> list[dict]:
    absorbed, prev = [], None
    for t in tables:
        if (prev is not None and t["page"] == prev["last_page"] + 1 and t["rows"] and prev["rows"]
                and len(t["rows"][0]) == len(prev["rows"][0])
                and prev["bottom"] > TABLE_EDGE_BOTTOM * prev["height"] and t["top"] < TABLE_EDGE_TOP * t["height"]):
            rows = t["rows"]
            if rows[0] == prev["rows"][0]:                         # nagłówek powtórzony na nowej stronie
                rows = rows[1:]
            if rows and sum(not c for c in rows[0]) * 2 >= len(rows[0]):
                prev["rows"][-1] = _join_rows(prev["rows"][-1], rows[0])
                rows = rows[1:]
            prev["rows"].extend(rows)
            prev["last_page"], prev["bottom"], prev["height"] = t["page"], t["bottom"], t["height"]
            absorbed.append(t)
        else:
            prev = t
    return absorbed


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


def _diagram_regions(fitz_page, table_bboxes, image_rects) -> list[tuple[float, float, float, float]]:
    gap = settings.DIAGRAM_GAP
    tables = [(x0 - 3, y0 - 3, x1 + 3, y1 + 3) for x0, y0, x1, y1 in table_bboxes]

    def inside(r, b):
        return r[0] >= b[0] and r[1] >= b[1] and r[2] <= b[2] and r[3] <= b[3]

    def near(a, b):
        return a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]

    groups: list[list] = []          # [x0, y0, x1, y1, liczba elementów, liczba figur]
    for d in fitz_page.get_drawings():
        r = tuple(d["rect"])
        if any(inside(r, t) for t in tables):
            continue
        items = d.get("items") or []
        box = (d.get("fill") is not None or any(i[0] == "re" for i in items)
               or (len(items) >= 3 and r[2] - r[0] > 5 and r[3] - r[1] > 5))
        g = [*r, 1, int(box)]
        for other in [o for o in groups if near(o, g)]:
            groups.remove(other)
            g = [min(g[0], other[0]), min(g[1], other[1]), max(g[2], other[2]), max(g[3], other[3]),
                 g[4] + other[4], g[5] + other[5]]
        groups.append(g)
    merged = True
    while merged:                    
        merged = False
        for i, a in enumerate(groups):
            for b in groups[i + 1:]:
                if near(a, b):
                    groups.remove(b)
                    groups[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]),
                                 a[4] + b[4], a[5] + b[5]]
                    merged = True
                    break
            if merged:
                break
    return [tuple(g[:4]) for g in groups
            if g[4] >= settings.DIAGRAM_MIN_SHAPES and g[5] >= 3
            and g[2] - g[0] >= 100 and g[3] - g[1] >= 50
            and not any(g[0] < ir[2] and ir[0] < g[2] and g[1] < ir[3] and ir[1] < g[3] for ir in image_rects)]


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
        tables: list[dict] = []
        doc_title = " ".join(Path(filename).stem.replace("_", " ").replace("-", " ").split())[:150]
        try:
            with pdfplumber.open(src) as pdf:
                total = len(pdf.pages)
                for page_num, raw_page in enumerate(pdf.pages, start=1):
                    progress(f"Ekstrakcja: strona {page_num}/{total}")
                    fitz_page = fitz_doc[page_num - 1]

                    page = raw_page.filter(_is_horizontal_char)

                    full_text = (page.extract_text() or "").strip()

                    table_bboxes = []
                    try:
                        found = page.find_tables()
                    except Exception:
                        found = []
                    for t in found:
                        try:
                            rows = _clean_rows(t.extract())
                        except Exception:
                            rows = []
                        table_bboxes.append(t.bbox)         
                        if rows:
                            block = {"type": "table", "content": "", "page": page_num}
                            blocks.append(block)
                            tables.append({"block": block, "rows": rows, "page": page_num, "last_page": page_num,
                                           "top": t.bbox[1], "bottom": t.bbox[3], "height": float(page.height)})

                    text_page = page.filter(_outside_bboxes(table_bboxes)) if table_bboxes else page
                    if page_text := (text_page.extract_text() or "").strip():
                        blocks.append({"type": "text", "content": page_text, "page": page_num})

                    page_images = [info for info in fitz_page.get_images(full=True) if fitz_page.get_image_rects(info[0])]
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

                    zoom = fitz.Matrix(settings.PDF_RASTER_DPI / 72, settings.PDF_RASTER_DPI / 72)
                    if (len(fitz_page.get_drawings()) >= settings.VECTOR_DRAWING_THRESHOLD
                            and not page_images
                            and len(full_text) < RASTER_MAX_TEXT_CHARS):
                        # strona będąca w całości schematem: zapis całej strony
                        pix = fitz_page.get_pixmap(matrix=zoom)
                        add_image(pix.tobytes("png"), page_num, "vector_rasterized", pix.width, pix.height)
                    else:
                        # schemat na stronie z tekstem: zapis samego obszaru schematu
                        image_rects = [tuple(r) for info in page_images for r in fitz_page.get_image_rects(info[0])]
                        for x0, y0, x1, y1 in _diagram_regions(fitz_page, table_bboxes, image_rects):
                            m = 6
                            clip = fitz.Rect(x0 - m, y0 - m, x1 + m, y1 + m) & fitz_page.rect
                            pix = fitz_page.get_pixmap(matrix=zoom, clip=clip)
                            add_image(pix.tobytes("png"), page_num, "vector_rasterized", pix.width, pix.height)
        finally:
            fitz_doc.close()

    absorbed = {id(t["block"]) for t in _merge_page_tables(tables)}
    blocks = [b for b in blocks if id(b) not in absorbed]
    for t in tables:
        if id(t["block"]) not in absorbed:
            md = _table_to_md(t["rows"])
            t["block"]["content"] = f"{doc_title}\n\n{md}" if doc_title else md
    return blocks, images


def vision_suggestion(png: bytes) -> str:
    try:
        return ollama.generate(settings.VISION_MODEL, VISION_PROMPT, 512, settings.VISION_TIMEOUT, images=[png])
    except Exception as e:
        log.warning("Podpowiedź AI dla obrazu nie powiodła się: %s", e)
        return ""