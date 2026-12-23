import re
from dataclasses import dataclass

from app.services.parsing import ExtractedPage

HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
FRONTMATTER = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.S)


@dataclass(frozen=True)
class ChunkDraft:
    content: str
    metadata: dict


@dataclass(frozen=True)
class _Section:
    title: str
    body: str
    start: int


@dataclass(frozen=True)
class _Unit:
    text: str
    start: int
    end: int


def _sections(text: str) -> list[_Section]:
    frontmatter = FRONTMATTER.match(text)
    base = 0
    if frontmatter:
        base = frontmatter.end()
        text = text[base:]
    path: list[str] = []
    buf: list[str] = []
    sections: list[_Section] = []
    cursor = 0
    body_start = 0

    def flush() -> None:
        if buf:
            raw = "".join(buf)
            body = raw.strip()
            if body:
                start = base + body_start + len(raw) - len(raw.lstrip())
                sections.append(_Section(" > ".join(part for part in path if part), body, start))
            buf.clear()

    for line in text.splitlines(keepends=True):
        match = HEADING.match(line)
        if match:
            flush()
            level = len(match.group(1))
            path[:] = path[: level - 1] + [match.group(2).strip()]
        else:
            if not buf:
                body_start = cursor
            buf.append(line)
        cursor += len(line)
    flush()
    return sections


def _units(body: str, limit: int) -> list[_Unit]:
    out: list[_Unit] = []
    search_from = 0

    def add(piece: str, hint: int) -> None:
        nonlocal search_from
        start = body.find(piece, hint)
        if start < 0:
            start = hint
        out.append(_Unit(piece, start, min(len(body), start + len(piece))))
        search_from = start + len(piece)

    for block in (b.strip() for b in re.split(r"\n\s*\n", body) if b.strip()):
        block_at = body.find(block, search_from)
        if block_at < 0:
            block_at = search_from
        if len(block) <= limit:
            add(block, block_at)
            continue
        current = ""
        current_at = block_at
        line_at = block_at
        for line in block.splitlines():
            if not current:
                current_at = line_at
            while len(line) > limit:
                if current:
                    add(current, current_at)
                    current = ""
                add(line[:limit], line_at)
                line = line[limit:]
                line_at += limit
            if current and len(current) + len(line) + 1 > limit:
                add(current, current_at)
                current = line
                current_at = line_at
            else:
                current = f"{current}\n{line}".strip() if current else line
            line_at += len(line) + 1
        if current:
            add(current, current_at)
    return out


def structure_chunks(text: str, chunk_size: int, overlap: int) -> list[tuple[str, str, int, int]]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and overlap smaller than chunk_size")
    chunks: list[tuple[str, str, int, int]] = []
    current = ""
    current_start = 0
    current_end = 0
    current_sections: list[str] = []

    def append_current() -> None:
        if current:
            chunks.append((', '.join(dict.fromkeys(current_sections)), current.strip(), current_start, current_end))

    for section in _sections(text):
        prefix = f"{section.title[:max(0, chunk_size // 2 - 1)]}\n" if section.title and chunk_size > 1 else ""
        limit = chunk_size - len(prefix)
        for unit in _units(section.body, max(1, limit)):
            piece = f"{prefix}{unit.text}".strip()
            start = section.start + unit.start
            end = section.start + unit.end
            if current and len(current) + len(piece) + 2 > chunk_size:
                append_current()
                tail = current[-overlap:] if overlap else ""
                candidate = f"{tail}\n\n{piece}".strip() if tail else piece
                if len(candidate) <= chunk_size:
                    current = candidate
                    current_start = current_start if tail else start
                    current_end = end
                else:
                    current = piece
                    current_start = start
                    current_end = end
                    current_sections = []
            else:
                if current:
                    current = f"{current}\n\n{piece}".strip()
                    current_end = end
                else:
                    current = piece
                    current_start = start
                    current_end = end
            current_sections.append(section.title)
    append_current()
    return chunks


def chunk_pages(pages: list[ExtractedPage], chunk_size: int, overlap: int) -> list[ChunkDraft]:
    if not pages:
        return []
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size must be positive and overlap smaller than chunk_size")
    chunks: list[ChunkDraft] = []
    for page in pages:
        text = page.content
        for section_title, content, start, end in structure_chunks(text, chunk_size, overlap):
            chunks.append(ChunkDraft(
                content=content,
                metadata={
                    "page_number": page.page_number,
                    "section_title": section_title,
                    "start_offset": start,
                    "end_offset": end,
                },
            ))
    return chunks
