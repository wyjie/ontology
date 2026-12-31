"""
内置轻量阅读顺序文档解析与智能分片器（纯 Python 零第三方依赖，支持 MD / TXT）：
- 当未配置外部文档解析服务（DOC_PARSER_BASE_URL 为空）时，由 ontology-service 直接在进程内完成 Markdown / 纯文本切分
- 识别 ATX 标题层级、中文章节与编号标题，实时维护章节面包屑 section_title
- 原子保护围栏代码块 (``` / ~~~) 与 GFM Markdown 表格，绝不从中间硬切（超巨型表格按行切分并自动保留表头）
- 支持可配置 chunk_size / chunk_overlap 上下文重叠
"""
import re
from dataclasses import dataclass, field
from typing import Any, Literal

BlockKind = Literal["heading", "paragraph", "table", "code", "list"]

_ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)(?:\s+#+)?\s*$")
_FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_TXT_CN_HEADING_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百千万0-9]+[章节部分篇]|[一二三四五六七八九十]+、)\s*.+$"
)
_TXT_NUM_HEADING_RE = re.compile(r"^(\d+(?:\.\d+){0,3})[\.、\s]\s*\S.+$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；\n.!?;])\s*")


@dataclass
class ParsedBlock:
    """按阅读顺序提取出的单个语义块"""

    kind: BlockKind
    text: str
    level: int = 0
    page_no: int | None = None
    meta: dict[str, Any] = field(default_factory=dict)


def _is_table_header_pair(line1: str, line2: str) -> bool:
    return "|" in line1 and bool(_TABLE_SEP_RE.match(line2))


def blocks_to_markdown(blocks: list[ParsedBlock]) -> str:
    """将有序 ParsedBlock 列表还原为标准阅读顺序 Markdown 文档"""
    parts: list[str] = []
    for blk in blocks:
        txt = blk.text.strip()
        if not txt:
            continue
        if blk.kind == "heading":
            lvl = max(1, min(6, blk.level or 1))
            clean_title = txt.lstrip("#").strip()
            parts.append(f"{'#' * lvl} {clean_title}")
        else:
            parts.append(txt)
    return "\n\n".join(parts)


def parse_markdown(text: str) -> list[ParsedBlock]:
    """按阅读顺序将 Markdown 拆解为结构化 ParsedBlock 列表"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[ParsedBlock] = []
    n = len(lines)
    i = 0

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # 1. 围栏代码块（原子保护）
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            fence_marker = fence_match.group(1)[0]
            fence_len = len(fence_match.group(1))
            code_lines = [line]
            i += 1
            while i < n:
                code_lines.append(lines[i])
                close_m = _FENCE_RE.match(lines[i])
                if (
                    close_m
                    and close_m.group(1)[0] == fence_marker
                    and len(close_m.group(1)) >= fence_len
                    and lines[i].strip() == close_m.group(1)
                ):
                    i += 1
                    break
                i += 1
            blocks.append(ParsedBlock(kind="code", text="\n".join(code_lines).strip()))
            continue

        # 2. ATX 标题
        heading_match = _ATX_HEADING_RE.match(stripped)
        if heading_match:
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            blocks.append(ParsedBlock(kind="heading", level=level, text=title))
            i += 1
            continue

        # 3. GFM 表格（原子保护）
        if i + 1 < n and _is_table_header_pair(line, lines[i + 1]):
            tbl_lines = [line.strip(), lines[i + 1].strip()]
            i += 2
            while i < n and lines[i].strip() and "|" in lines[i]:
                tbl_lines.append(lines[i].strip())
                i += 1
            blocks.append(ParsedBlock(kind="table", text="\n".join(tbl_lines)))
            continue

        # 4. 列表块
        if _LIST_ITEM_RE.match(line):
            list_lines = [line.rstrip()]
            i += 1
            while i < n:
                nxt = lines[i]
                if not nxt.strip():
                    break
                if _ATX_HEADING_RE.match(nxt.strip()) or _FENCE_RE.match(nxt):
                    break
                if i + 1 < n and _is_table_header_pair(nxt, lines[i + 1]):
                    break
                if _LIST_ITEM_RE.match(nxt) or nxt.startswith(("  ", "\t")):
                    list_lines.append(nxt.rstrip())
                    i += 1
                else:
                    break
            blocks.append(ParsedBlock(kind="list", text="\n".join(list_lines).strip()))
            continue

        # 5. 普通段落
        para_lines = [stripped]
        i += 1
        while i < n:
            nxt = lines[i]
            nxt_stripped = nxt.strip()
            if not nxt_stripped:
                break
            if (
                _ATX_HEADING_RE.match(nxt_stripped)
                or _FENCE_RE.match(nxt)
                or _LIST_ITEM_RE.match(nxt)
                or (i + 1 < n and _is_table_header_pair(nxt, lines[i + 1]))
            ):
                break
            para_lines.append(nxt_stripped)
            i += 1
        blocks.append(ParsedBlock(kind="paragraph", text="\n".join(para_lines)))

    return blocks


def parse_plain_text(text: str) -> list[ParsedBlock]:
    """解析纯文本文件，智能识别中文章节/编号标题并保留原阅读顺序"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_paras = re.split(r"\n{2,}", normalized)
    blocks: list[ParsedBlock] = []
    for raw in raw_paras:
        chunk = raw.strip()
        if not chunk:
            continue
        lines = [ln.strip() for ln in chunk.split("\n") if ln.strip()]
        if len(lines) == 1 and len(lines[0]) <= 80:
            line = lines[0]
            if _TXT_CN_HEADING_RE.match(line):
                blocks.append(ParsedBlock(kind="heading", level=1, text=line))
                continue
            num_m = _TXT_NUM_HEADING_RE.match(line)
            if num_m and not line.endswith(("。", "；", ";")):
                depth = num_m.group(1).count(".") + 1
                blocks.append(ParsedBlock(kind="heading", level=min(4, depth), text=line))
                continue
        blocks.append(ParsedBlock(kind="paragraph", text="\n".join(lines)))
    return blocks


def _split_oversized_text(text: str, chunk_size: int, chunk_overlap: int) -> list[str]:
    if len(text) <= chunk_size:
        return [text]

    sentences = [s for s in _SENTENCE_SPLIT_RE.split(text) if s]
    if len(sentences) <= 1:
        step = max(1, chunk_size - chunk_overlap)
        return [
            text[i : i + chunk_size].strip()
            for i in range(0, len(text), step)
            if text[i : i + chunk_size].strip()
        ]

    parts: list[str] = []
    cur: list[str] = []
    cur_len = 0

    for sent in sentences:
        if len(sent) > chunk_size:
            if cur:
                parts.append("".join(cur).strip())
                cur = []
                cur_len = 0
            step = max(1, chunk_size - chunk_overlap)
            for idx in range(0, len(sent), step):
                seg = sent[idx : idx + chunk_size].strip()
                if seg:
                    parts.append(seg)
            continue

        if cur and cur_len + len(sent) > chunk_size:
            emitted = "".join(cur).strip()
            if emitted:
                parts.append(emitted)
            overlap_sents: list[str] = []
            ov_len = 0
            for prev_s in reversed(cur):
                if ov_len + len(prev_s) > chunk_overlap and overlap_sents:
                    break
                overlap_sents.insert(0, prev_s)
                ov_len += len(prev_s)
            cur = overlap_sents
            cur_len = ov_len

        cur.append(sent)
        cur_len += len(sent)

    if cur:
        tail = "".join(cur).strip()
        if tail:
            parts.append(tail)
    return parts


def _split_huge_markdown_table(table_md: str, max_chars: int) -> list[str]:
    lines = [ln for ln in table_md.splitlines() if ln.strip()]
    if len(lines) <= 3 or len(table_md) <= max_chars:
        return [table_md]

    header_block = lines[:2]
    header_len = sum(len(x) + 1 for x in header_block)
    chunks: list[str] = []
    cur_rows: list[str] = []
    cur_len = header_len

    for row in lines[2:]:
        if cur_rows and cur_len + len(row) + 1 > max_chars:
            chunks.append("\n".join(header_block + cur_rows))
            cur_rows = []
            cur_len = header_len
        cur_rows.append(row)
        cur_len += len(row) + 1

    if cur_rows:
        chunks.append("\n".join(header_block + cur_rows))
    return chunks


def _format_block_text(blk: ParsedBlock) -> str:
    txt = blk.text.strip()
    if blk.kind == "heading":
        lvl = max(1, min(6, blk.level or 1))
        return f"{'#' * lvl} {txt.lstrip('#').strip()}"
    return txt


def chunk_blocks(
    blocks: list[ParsedBlock],
    *,
    chunk_size: int = 800,
    chunk_overlap: int = 120,
    doc_title: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """按阅读顺序对 ParsedBlock 列表进行分片，返回 (chunks_payload_list, canonical_raw_markdown)"""
    canonical_md = blocks_to_markdown(blocks)
    if not blocks:
        return [], canonical_md

    chunks: list[dict[str, Any]] = []
    heading_stack: list[tuple[int, str]] = []

    buf_texts: list[str] = []
    buf_kinds: list[str] = []
    buf_pages: list[int] = []
    buf_section: str | None = doc_title.strip() if doc_title and doc_title.strip() else None
    buf_has_body = False

    def _current_breadcrumb() -> str | None:
        if heading_stack:
            return " > ".join(title for _, title in heading_stack)
        return doc_title.strip() if doc_title and doc_title.strip() else None

    def _buf_length() -> int:
        if not buf_texts:
            return 0
        return sum(len(t) for t in buf_texts) + 2 * (len(buf_texts) - 1)

    def _flush(*, carry_overlap: bool = False) -> None:
        nonlocal buf_texts, buf_kinds, buf_pages, buf_has_body
        content = "\n\n".join(t for t in buf_texts if t.strip()).strip()
        if not content:
            buf_texts = []
            buf_kinds = []
            buf_pages = []
            buf_has_body = False
            return

        unique_pages = sorted(set(buf_pages))
        unique_kinds = list(dict.fromkeys(buf_kinds))
        chunks.append(
            {
                "chunk_index": len(chunks),
                "section_title": buf_section,
                "page_no": unique_pages[0] if unique_pages else None,
                "content": content,
                "char_count": len(content),
                "meta": {
                    "block_types": unique_kinds,
                    "has_table": "table" in unique_kinds,
                    "has_code": "code" in unique_kinds,
                    "pages": unique_pages,
                    "parser": "builtin",
                },
            }
        )

        if carry_overlap and chunk_overlap > 0 and buf_kinds and buf_kinds[-1] in ("paragraph", "list"):
            tail_txt = buf_texts[-1][-chunk_overlap:].strip()
            last_page = buf_pages[-1:] if buf_pages else []
            if tail_txt:
                buf_texts = [tail_txt]
                buf_kinds = [buf_kinds[-1]]
                buf_pages = last_page
                buf_has_body = True
                return

        buf_texts = []
        buf_kinds = []
        buf_pages = []
        buf_has_body = False

    max_atomic_table = max(chunk_size * 3, 2400)

    for blk in blocks:
        formatted = _format_block_text(blk)
        if not formatted:
            continue

        if blk.kind == "heading":
            if buf_has_body:
                _flush(carry_overlap=False)

            lvl = max(1, min(6, blk.level or 1))
            clean_title = blk.text.lstrip("#").strip()
            while heading_stack and heading_stack[-1][0] >= lvl:
                heading_stack.pop()
            heading_stack.append((lvl, clean_title))

            buf_section = _current_breadcrumb()
            buf_texts.append(formatted)
            buf_kinds.append("heading")
            if blk.page_no is not None:
                buf_pages.append(blk.page_no)
            continue

        if not buf_texts:
            buf_section = _current_breadcrumb()

        if blk.kind in ("table", "code"):
            sub_pieces = (
                _split_huge_markdown_table(formatted, max_atomic_table)
                if blk.kind == "table" and len(formatted) > max_atomic_table
                else [formatted]
            )
            for piece in sub_pieces:
                if buf_has_body and _buf_length() + len(piece) + 2 > chunk_size:
                    _flush(carry_overlap=False)
                    buf_section = _current_breadcrumb()
                buf_texts.append(piece)
                buf_kinds.append(blk.kind)
                if blk.page_no is not None:
                    buf_pages.append(blk.page_no)
                buf_has_body = True
                if _buf_length() >= chunk_size:
                    _flush(carry_overlap=False)
            continue

        if len(formatted) > chunk_size:
            if buf_has_body:
                _flush(carry_overlap=False)
                buf_section = _current_breadcrumb()
            pieces = _split_oversized_text(formatted, chunk_size, chunk_overlap)
            for piece in pieces:
                if buf_has_body and _buf_length() + len(piece) + 2 > chunk_size:
                    _flush(carry_overlap=False)
                    buf_section = _current_breadcrumb()
                buf_texts.append(piece)
                buf_kinds.append(blk.kind)
                if blk.page_no is not None:
                    buf_pages.append(blk.page_no)
                buf_has_body = True
                if _buf_length() >= chunk_size:
                    _flush(carry_overlap=False)
            continue

        if buf_has_body and _buf_length() + len(formatted) + 2 > chunk_size:
            _flush(carry_overlap=True)
            buf_section = _current_breadcrumb()

        buf_texts.append(formatted)
        buf_kinds.append(blk.kind)
        if blk.page_no is not None:
            buf_pages.append(blk.page_no)
        buf_has_body = True

    if buf_texts:
        _flush(carry_overlap=False)

    return chunks, canonical_md


def decode_text_bytes(raw: bytes) -> str:
    """稳健解码上传的文本/Markdown 字节流"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_and_chunk_text(
    text: str,
    *,
    file_ext: str = "md",
    chunk_size: int = 800,
    chunk_overlap: int = 120,
    doc_title: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """根据扩展名解析 Markdown 或纯文本并按阅读顺序分片"""
    ext = (file_ext or "md").strip().lower()
    blocks = parse_plain_text(text) if ext == "txt" else parse_markdown(text)
    return chunk_blocks(
        blocks,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        doc_title=doc_title,
    )
