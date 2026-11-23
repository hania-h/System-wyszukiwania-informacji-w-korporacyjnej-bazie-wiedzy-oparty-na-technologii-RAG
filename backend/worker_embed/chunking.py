from dataclasses import dataclass

from shared.config import settings


@dataclass
class ChunkData:
    content: str
    page_num: int | None
    block_type: str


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
