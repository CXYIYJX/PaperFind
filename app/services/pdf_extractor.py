from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

import pymupdf

PARSER_VERSION = "phase5-pymupdf-1"
MIN_TEXT_CHARS = 40
MAX_SECTION_TEXT = 120_000

KNOWN_HEADINGS: list[tuple[str, re.Pattern[str]]] = [
    ("abstract", re.compile(r"^(?:abstract|summary|摘要)\s*[:：]?\s*$", re.I)),
    ("keywords", re.compile(r"^(?:key\s*words?|keywords|关键词|关键字)\s*[:：]?\s*$", re.I)),
    ("introduction", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:introduction|background|引言|研究背景|绪论)\s*$", re.I)),
    ("related_work", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:related\s+work|literature\s+review|相关工作|文献综述)\s*$", re.I)),
    ("methods", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:methods?|methodology|materials?\s+and\s+methods?|materials?\s*&\s*methods?|experimental\s+methods?|research\s+design|研究方法|方法|材料与方法)\s*$", re.I)),
    ("experiments", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:experimental\s+setup|experiments?|experimental\s+design|study\s+design|实验设计|实验|实验设置)\s*$", re.I)),
    ("results", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:results?|results?\s+and\s+discussion|实验结果|结果)\s*$", re.I)),
    ("discussion", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:discussion|讨论)\s*$", re.I)),
    ("conclusion", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:conclusions?|concluding\s+remarks|结论|总结)\s*$", re.I)),
    ("limitations", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:limitations?|study\s+limitations?|研究局限|局限性)\s*$", re.I)),
    ("future_work", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:future\s+work|future\s+directions?|future\s+research|未来研究|未来展望)\s*$", re.I)),
    ("references", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:references?|bibliography|参考文献)\s*$", re.I)),
    ("acknowledgements", re.compile(r"^(?:\d+(?:\.\d+)*\.?\s*)?(?:acknowledg(?:e)?ments?|致谢)\s*$", re.I)),
]

NUMBERED_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+([A-Z][A-Za-z0-9&:,'’()/\-\s]{2,78})$")
UPPER_HEADING_RE = re.compile(r"^[A-Z][A-Z0-9\s&\-]{3,60}$")

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?。！？])\s+|\n+")


def _extract_page_text(page: Any) -> str:
    """Extract text in reading order, separating two-column layouts by text blocks.

    PyMuPDF's plain ``text`` mode with ``sort=True`` interleaves lines from the
    left and right columns of two-column journal PDFs, which makes headings like
    "Abstract" or "Methods" appear glued to unrelated sidebar lines. Grouping
    text blocks into columns keeps headings on their own lines so the section
    parser can work on real reading order. Falls back to plain text extraction
    for single-column or unusual layouts.
    """
    try:
        blocks = [
            block for block in page.get_text("blocks", sort=True)
            if len(block) >= 7 and block[6] == 0 and (block[4] or "").strip()
        ]
        if len(blocks) >= 3:
            page_width = float(page.rect.width) or 1.0
            # Full-width headers/footers/figures span most of the page; column
            # text blocks (including short headings like "Abstract") are narrower.
            column_blocks = [b for b in blocks if (b[2] - b[0]) <= 0.80 * page_width]
            spanning_blocks = [b for b in blocks if b not in column_blocks]
            left: list[Any] = []
            right: list[Any] = []
            if len(column_blocks) >= 4:
                xs = sorted(float(b[0]) for b in column_blocks)
                best_gap = 0.0
                split_x: float | None = None
                for a, b in zip(xs, xs[1:]):
                    if b - a > best_gap:
                        best_gap = b - a
                        split_x = (a + b) / 2.0
                if split_x is not None and best_gap >= 0.12 * page_width:
                    left = [b for b in column_blocks if float(b[0]) < split_x]
                    right = [b for b in column_blocks if float(b[0]) >= split_x]
            if len(left) >= 2 and len(right) >= 2:
                col_y0 = min(b[1] for b in left + right)
                col_y1 = max(b[3] for b in left + right)
                top = sorted([b for b in spanning_blocks if b[1] < col_y0 - 5], key=lambda b: (b[1], b[0]))
                top_ids = {id(b) for b in top}
                bottom = sorted(
                    [b for b in spanning_blocks if id(b) not in top_ids and b[3] > col_y1 + 5],
                    key=lambda b: (b[1], b[0]),
                )
                bottom_ids = {id(b) for b in bottom}
                middle = sorted(
                    [b for b in spanning_blocks if id(b) not in top_ids and id(b) not in bottom_ids],
                    key=lambda b: (b[1], b[0]),
                )
                ordered = (
                    top
                    + sorted(left, key=lambda b: (b[1], b[0]))
                    + sorted(right, key=lambda b: (b[1], b[0]))
                    + middle
                    + bottom
                )
                return "\n".join((b[4] or "").strip() for b in ordered)
    except Exception:  # noqa: BLE001 - fall back to plain extraction below
        pass
    return page.get_text("text", sort=True) or ""


def _clean_text(text: str) -> str:
    lines = []
    for line in (text or "").replace("\r", "\n").split("\n"):
        cleaned = re.sub(r"[ \t]+", " ", line).strip()
        if cleaned:
            lines.append(cleaned)
    return "\n".join(lines)


def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _detect_heading(line: str) -> tuple[str, str, float] | None:
    text = _clean_inline(line)
    if not text or len(text) > 110:
        return None
    lower = text.lower()
    for section_type, pattern in KNOWN_HEADINGS:
        if pattern.match(text):
            return text[:110], section_type, 0.9
    # "Abstract: ..." inline on one line
    inline_abstract = re.match(r"^(abstract|摘要)\s*[:：]\s*\S", text, re.I)
    if inline_abstract:
        return None
    if NUMBERED_HEADING_RE.match(text) and not text.endswith((".", "。", ";")):
        if len(text.split()) <= 10:
            return text[:110], "other", 0.72
    if UPPER_HEADING_RE.match(text) and 1 <= len(text.split()) <= 8 and len(text) >= 4:
        if lower not in {"abstract", "references"}:
            return text[:110], "other", 0.55
    return None


def split_sentences(text: str) -> list[str]:
    sentences = []
    for part in SENTENCE_SPLIT_RE.split(text or ""):
        cleaned = _clean_inline(part)
        if len(cleaned) >= 20:
            sentences.append(cleaned)
    return sentences


def locate_pages(snippet: str, pages: list[dict[str, Any]], default_page: int = 1) -> list[int]:
    probe = _clean_inline(snippet)[:120].lower()
    if not probe:
        return [default_page]
    hits = []
    for page in pages:
        if probe in _clean_inline(page.get("text", "")).lower():
            hits.append(int(page["page_number"]))
    if not hits:
        shorter = probe[:48]
        if len(shorter) >= 12:
            for page in pages:
                if shorter in _clean_inline(page.get("text", "")).lower():
                    hits.append(int(page["page_number"]))
    return hits[:8] or [default_page]


def _finalize_section(current: dict[str, Any] | None, sections: list[dict[str, Any]]) -> None:
    if not current:
        return
    text = "\n".join(current["lines"]).strip()
    if not text:
        return
    sections.append(
        {
            "section_name": current["section_name"][:120],
            "section_type": current["section_type"],
            "section_text": text[:MAX_SECTION_TEXT],
            "start_page": max(1, int(current["start_page"])),
            "end_page": max(int(current["start_page"]), int(current["end_page"])),
            "extraction_method": "pymupdf_heading_heuristic",
            "confidence": round(float(current["confidence"]), 2),
            "order_index": len(sections),
            "lines": current["lines"],
        }
    )


def _repeated_running_lines(pages: list[dict[str, Any]]) -> set[str]:
    """Find repeated running headers/footers (first/last lines on many pages)."""
    counts: dict[str, int] = {}
    for page in pages:
        lines = [_clean_inline(x) for x in (page.get("text") or "").split("\n") if _clean_inline(x)]
        edge_lines = {line for line in (lines[:2] + lines[-2:]) if len(line) <= 120}
        for line in edge_lines:
            counts[line] = counts.get(line, 0) + 1
    threshold = max(2, (len(pages) + 1) // 2)
    # For a two-page document, require the line to be very short and appear on both pages.
    return {line for line, count in counts.items() if count >= threshold and len(line) <= 80}


def _build_sections(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    running_lines = _repeated_running_lines(pages)
    current: dict[str, Any] | None = None
    for page in pages:
        page_no = int(page["page_number"])
        for raw_line in page.get("text", "").split("\n"):
            line = _clean_inline(raw_line)
            if not line:
                continue
            if line in running_lines:
                continue
            if re.match(r"^(?:plos one|page\s+\d+(?:\s+of\s+\d+)?|\d+\s*/\s*\d+|\d+)$", line, re.I):
                continue
            if re.match(r"^plos one\s*\|", line, re.I):
                continue
            # Inline "Keywords: a; b" / "Abstract: text" lines become a section heading
            # plus the remaining line as section content instead of losing the content.
            inline_kw = re.match(r"^(key\s*words?|keywords|关键词|关键字)\s*[:：]\s*(.+)$", line, re.I)
            inline_abs = re.match(r"^(abstract|摘要)\s*[:：]\s*(.+)$", line, re.I)
            if inline_kw or inline_abs:
                _finalize_section(current, sections)
                match = inline_kw or inline_abs
                is_kw = bool(inline_kw)
                current = {
                    "section_name": "Keywords" if is_kw else "Abstract",
                    "section_type": "keywords" if is_kw else "abstract",
                    "lines": [match.group(2).strip()],
                    "start_page": page_no,
                    "end_page": page_no,
                    "confidence": 0.85,
                }
                continue
            heading = _detect_heading(line)
            if heading:
                name, section_type, confidence = heading
                # Structured abstracts (Background/Objectives/Methods/Results/Conclusions)
                # are sub-headings inside the abstract, not new body sections.
                if (
                    current is not None
                    and current["section_type"] == "abstract"
                    and re.match(r"^(background|objectives?|methods?|materials\s+and\s+methods?|results?|conclusions?)$", line, re.I)
                    and sum(len(x) for x in current["lines"]) < 4000
                ):
                    current["lines"].append(line)
                    current["end_page"] = page_no
                    continue
                _finalize_section(current, sections)
                current = {
                    "section_name": name,
                    "section_type": section_type,
                    "lines": [],
                    "start_page": page_no,
                    "end_page": page_no,
                    "confidence": confidence,
                }
                continue
            if current is None:
                current = {
                    "section_name": "前置内容",
                    "section_type": "front_matter",
                    "lines": [],
                    "start_page": page_no,
                    "end_page": page_no,
                    "confidence": 0.4,
                }
            current["lines"].append(line)
            current["end_page"] = page_no
    _finalize_section(current, sections)
    if not sections and any(p.get("text") for p in pages):
        combined = "\n".join(p.get("text", "") for p in pages).strip()
        if combined:
            sections.append(
                {
                    "section_name": "正文",
                    "section_type": "body",
                    "section_text": combined[:MAX_SECTION_TEXT],
                    "start_page": 1,
                    "end_page": max(int(p["page_number"]) for p in pages),
                    "extraction_method": "pymupdf_plain_text",
                    "confidence": 0.4,
                    "order_index": 0,
                    "lines": combined.split("\n"),
                }
            )
    for sec in sections:
        sec.pop("lines", None)
    return sections


def _sentences_for(sections: list[dict[str, Any]], types: set[str], limit: int = 4) -> list[tuple[str, int]]:
    result: list[tuple[str, int]] = []
    for sec in sections:
        if sec["section_type"] not in types:
            continue
        for sentence in split_sentences(sec["section_text"]):
            result.append((sentence, int(sec["start_page"])))
            if len(result) >= limit:
                return result
    return result


def _field_from_sentences(
    sentences: list[str],
    pages: list[dict[str, Any]],
    *,
    default_page: int = 1,
    section: str | None = None,
    confidence: float = 0.65,
) -> dict[str, Any]:
    unique: list[str] = []
    for sentence in sentences:
        cleaned = _clean_inline(sentence)
        if cleaned and cleaned not in unique:
            unique.append(cleaned)
    value = " ".join(unique).strip()
    if not value:
        return {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": section}
    citation_pages = locate_pages(value[:140], pages, default_page=default_page)
    return {
        "status": "extracted",
        "value": value[:2400],
        "pages": citation_pages,
        "confidence": confidence,
        "section": section or "",
    }


def _find_sentences_matching(
    sections: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    keywords: tuple[str, ...],
    *,
    section_types: set[str] | None = None,
    limit: int = 3,
) -> list[str]:
    found: list[str] = []
    for sec in sections:
        if section_types is not None and sec["section_type"] not in section_types:
            continue
        for sentence in split_sentences(sec["section_text"]):
            low = sentence.lower()
            if any(k in low for k in keywords):
                if sentence not in found:
                    found.append(sentence)
                if len(found) >= limit:
                    return found
    return found


def build_structured_fields(paper: dict[str, Any], pages: list[dict[str, Any]], sections: list[dict[str, Any]]) -> dict[str, Any]:
    by_type: dict[str, list[dict[str, Any]]] = {}
    for sec in sections:
        by_type.setdefault(sec["section_type"], []).append(sec)

    fields: dict[str, Any] = {}

    # Title: use genuine PDF text first non-empty line, otherwise PDF metadata title.
    title_candidate = ""
    if pages and pages[0].get("text"):
        first_line = _clean_inline(pages[0]["text"].split("\n", 1)[0])
        if 8 <= len(first_line) <= 300 and not re.match(r"^(abstract|摘要|doi\b|arxiv:)", first_line, re.I):
            title_candidate = first_line
    if title_candidate:
        fields["title"] = {
            "status": "extracted",
            "value": title_candidate,
            "pages": [1],
            "confidence": 0.55,
            "section": "PDF 首页文本（启发式）",
        }
    else:
        fields["title"] = {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": ""}

    # Abstract
    abstract_secs = by_type.get("abstract", [])
    if abstract_secs:
        text = " ".join(sec["section_text"] for sec in abstract_secs)
        text = re.sub(r"^(abstract|summary|摘要)\s*[:：]?\s*", "", text, flags=re.I)
        fields["abstract"] = _field_from_sentences(
            split_sentences(text)[:8], pages, default_page=abstract_secs[0]["start_page"],
            section=abstract_secs[0]["section_name"], confidence=0.85,
        )
    else:
        inline = _find_sentences_matching(sections, pages, ("abstract", "we present", "this paper", "本文"), section_types={"front_matter", "introduction"}, limit=3)
        fields["abstract"] = _field_from_sentences(inline, pages, default_page=1, section="首页/引言", confidence=0.4)

    # Keywords
    keyword_secs = by_type.get("keywords", [])
    if keyword_secs:
        raw = keyword_secs[0]["section_text"]
        raw = re.sub(r"^(key\s*words?|keywords|关键词|关键字)\s*[:：]?", "", raw, flags=re.I)
        parts = [p.strip(" ;,，；。.") for p in re.split(r"[;,；，\n·•]+", raw) if p.strip()]
        parts = [p for p in parts if 1 <= len(p) <= 80][:12]
        if parts:
            fields["keywords"] = {
                "status": "extracted",
                "value": "；".join(parts),
                "items": parts,
                "pages": [keyword_secs[0]["start_page"], keyword_secs[0]["end_page"]],
                "confidence": 0.85,
                "section": keyword_secs[0]["section_name"],
            }
        else:
            fields["keywords"] = {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": ""}
    else:
        fields["keywords"] = {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": ""}

    # Research background
    background = _sentences_for(sections, {"introduction", "background"}, limit=3)
    fields["research_background"] = _field_from_sentences(
        [s for s, _ in background], pages,
        default_page=background[0][1] if background else 1,
        section="引言/研究背景" if background else "", confidence=0.65,
    )

    # Research question
    rq_patterns = (
        "we investigate", "we examine", "this paper investigates", "this study investigates",
        "this paper proposes", "this study aims", "this study examines", "we aim to",
        "the aim of this", "the objective of this", "we explore", "we evaluate",
        "we validate", "we assess", "we aimed", "we propose", "we present", "we developed",
        "本文研究", "本文旨在", "本研究", "研究问题",
    )
    rq_sentences = _find_sentences_matching(
        sections, pages, rq_patterns, section_types={"abstract", "introduction", "background"}, limit=3
    )
    fields["research_question"] = _field_from_sentences(
        rq_sentences, pages, default_page=1, section="摘要/引言（句式匹配）", confidence=0.55
    )

    # Methods / experimental design
    method_secs = by_type.get("methods", []) + by_type.get("experiments", [])
    method_sentences: list[str] = []
    for sec in method_secs:
        method_sentences.extend(split_sentences(sec["section_text"])[:4])
        if len(method_sentences) >= 5:
            break
    fields["methods"] = _field_from_sentences(
        method_sentences[:4], pages,
        default_page=method_secs[0]["start_page"] if method_secs else 1,
        section=method_secs[0]["section_name"] if method_secs else "", confidence=0.75 if method_secs else 0.0,
    )
    design_keywords = ("study design", "experimental design", "randomized", "procedure", "we conducted", "experiment", "实验设计", "研究方法")
    design_sentences = _find_sentences_matching(
        sections, pages, design_keywords, section_types={"methods", "experiments"}, limit=3
    )
    fields["experimental_design"] = _field_from_sentences(
        design_sentences, pages, default_page=method_secs[0]["start_page"] if method_secs else 1,
        section="方法/实验设计（关键词匹配）", confidence=0.55,
    )

    # Datasets
    dataset_keywords = ("dataset", "datasets", "data set", "corpus", "benchmark", "cohort", "database", "数据集", "数据库", "样本")
    dataset_sentences = _find_sentences_matching(sections, pages, dataset_keywords, limit=3)
    fields["datasets"] = _field_from_sentences(
        dataset_sentences, pages, default_page=1, section="全文数据集关键词匹配", confidence=0.5
    )

    # Results
    result_secs = by_type.get("results", [])
    result_sentences: list[str] = []
    for sec in result_secs:
        result_sentences.extend(split_sentences(sec["section_text"])[:4])
        if len(result_sentences) >= 4:
            break
    if not result_sentences:
        result_sentences = _find_sentences_matching(
            sections, pages, ("we found", "results show", "results indicate", "significantly", "p <", "p =", "结果表明", "研究发现"),
            section_types={"abstract", "conclusion", "discussion"}, limit=3,
        )
    fields["results"] = _field_from_sentences(
        result_sentences[:4], pages,
        default_page=result_secs[0]["start_page"] if result_secs else 1,
        section=result_secs[0]["section_name"] if result_secs else "摘要/讨论（关键词匹配）", confidence=0.7 if result_secs else 0.5,
    )

    # Discussion
    discussion_secs = by_type.get("discussion", [])
    disc_sentences: list[str] = []
    for sec in discussion_secs:
        disc_sentences.extend(split_sentences(sec["section_text"])[:4])
    fields["discussion"] = _field_from_sentences(
        disc_sentences[:4], pages,
        default_page=discussion_secs[0]["start_page"] if discussion_secs else 1,
        section=discussion_secs[0]["section_name"] if discussion_secs else "", confidence=0.75 if discussion_secs else 0.0,
    )

    # Conclusion
    conclusion_secs = by_type.get("conclusion", [])
    conc_sentences: list[str] = []
    for sec in conclusion_secs:
        conc_sentences.extend(split_sentences(sec["section_text"])[:4])
    fields["conclusion"] = _field_from_sentences(
        conc_sentences[:4], pages,
        default_page=conclusion_secs[0]["start_page"] if conclusion_secs else 1,
        section=conclusion_secs[0]["section_name"] if conclusion_secs else "", confidence=0.75 if conclusion_secs else 0.0,
    )

    # Limitations
    limitation_secs = by_type.get("limitations", [])
    limitation_sentences: list[str] = []
    for sec in limitation_secs:
        limitation_sentences.extend(split_sentences(sec["section_text"])[:3])
    if not limitation_sentences:
        limitation_sentences = _find_sentences_matching(
            sections, pages, ("limitation", "limitations", "caveat", "局限", "不足之处"), limit=3
        )
    fields["limitations"] = _field_from_sentences(
        limitation_sentences[:3], pages,
        default_page=limitation_secs[0]["start_page"] if limitation_secs else 1,
        section=limitation_secs[0]["section_name"] if limitation_secs else "全文局限性关键词匹配", confidence=0.7 if limitation_secs else 0.45,
    )

    # Future work
    future_secs = by_type.get("future_work", [])
    future_sentences: list[str] = []
    for sec in future_secs:
        future_sentences.extend(split_sentences(sec["section_text"])[:3])
    if not future_sentences:
        future_sentences = _find_sentences_matching(
            sections, pages, ("future work", "future research", "further research", "future studies", "未来研究", "后续研究"), limit=3
        )
    fields["future_work"] = _field_from_sentences(
        future_sentences[:3], pages, default_page=future_secs[0]["start_page"] if future_secs else 1,
        section=future_secs[0]["section_name"] if future_secs else "全文未来方向关键词匹配", confidence=0.65 if future_secs else 0.45,
    )

    # References
    ref_secs = by_type.get("references", [])
    if ref_secs:
        ref_text = "\n".join(sec["section_text"] for sec in ref_secs)
        fields["references"] = {
            "status": "extracted",
            "value": ref_text[:4000],
            "pages": [ref_secs[0]["start_page"], ref_secs[-1]["end_page"]],
            "confidence": 0.8,
            "section": ref_secs[0]["section_name"],
        }
    else:
        fields["references"] = {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": ""}

    return fields


def _split_chunks_for_section(section: dict[str, Any], max_chars: int = 1100, overlap: int = 140) -> list[str]:
    text = section["section_text"]
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            boundary = max(text.rfind("\n", start + max_chars // 2, end), text.rfind(". ", start + max_chars // 2, end))
            if boundary > start + 200:
                end = boundary + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def build_chunks(pages: list[dict[str, Any]], sections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for sec in sections:
        for piece in _split_chunks_for_section(sec):
            key = (piece[:120], len(chunks))
            if key in seen:
                continue
            seen.add(key)
            start_pages = locate_pages(piece[:160], pages, default_page=sec["start_page"])
            end_pages = locate_pages(piece[-160:], pages, default_page=sec["end_page"])
            page_start = min(start_pages + [sec["start_page"]])
            page_end = max(end_pages + [page_start])
            chunks.append(
                {
                    "chunk_index": len(chunks),
                    "page_start": page_start,
                    "page_end": page_end,
                    "section_name": sec["section_name"],
                    "text": piece,
                    "char_count": len(piece),
                }
            )
            if len(chunks) >= 600:
                break
        if len(chunks) >= 600:
            break
    if not chunks:
        for page in pages:
            text = (page.get("text") or "").strip()
            if text:
                chunks.append(
                    {
                        "chunk_index": len(chunks),
                        "page_start": page["page_number"],
                        "page_end": page["page_number"],
                        "section_name": "正文",
                        "text": text[:1100],
                        "char_count": len(text[:1100]),
                    }
                )
    return chunks


@dataclass(slots=True)
class ExtractionResult:
    status: str
    error_message: str | None = None
    page_count: int = 0
    extracted_pages: int = 0
    char_count: int = 0
    has_text_layer: bool = False
    ocr_status: str = "not_required"
    file_sha256: str = ""
    pages: list[dict[str, Any]] = field(default_factory=list)
    sections: list[dict[str, Any]] = field(default_factory=list)
    chunks: list[dict[str, Any]] = field(default_factory=list)
    structured: dict[str, Any] = field(default_factory=dict)
    parser_version: str = PARSER_VERSION
    warnings: list[str] = field(default_factory=list)


def extract_pdf_document(
    data: bytes,
    *,
    max_pages: int = 300,
    max_chars: int = 2_000_000,
    paper_meta: dict[str, Any] | None = None,
) -> ExtractionResult:
    """Extract text, sections, structured fields and chunks from real PDF bytes.

    Scanned PDFs with no meaningful text layer are explicitly marked ``needs_ocr``
    rather than being treated as successfully parsed. No text is fabricated.
    """
    if not data:
        return ExtractionResult(status="failed", error_message="PDF 文件内容为空。")
    if not data.lstrip()[:5].startswith(b"%PDF-"):
        return ExtractionResult(status="failed", error_message="文件头不是 %PDF-，不是有效 PDF。")
    file_sha = hashlib.sha256(data).hexdigest()
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        return ExtractionResult(status="failed", error_message=f"PDF 无法打开或文件损坏：{type(exc).__name__}", file_sha256=file_sha)
    try:
        if getattr(doc, "needs_pass", False):
            return ExtractionResult(status="failed", error_message="PDF 受密码保护或已加密，无法提取文本。", file_sha256=file_sha)
        total_pages = int(doc.page_count)
        if total_pages <= 0:
            return ExtractionResult(status="failed", error_message="PDF 没有任何页面。", file_sha256=file_sha)
        limit_pages = min(total_pages, max_pages)
        pages: list[dict[str, Any]] = []
        warnings: list[str] = []
        if total_pages > max_pages:
            warnings.append(f"PDF 共 {total_pages} 页，超过单次解析上限 {max_pages} 页，仅处理前 {max_pages} 页。")
        total_chars = 0
        for index in range(limit_pages):
            page = doc.load_page(index)
            try:
                text = _extract_page_text(page) or ""
            except Exception:  # noqa: BLE001
                text = ""
            text = _clean_text(text)
            if total_chars + len(text) > max_chars:
                remaining = max(0, max_chars - total_chars)
                text = text[:remaining]
                warnings.append(f"提取文本超过 {max_chars} 字符上限，后续内容已截断。")
            total_chars += len(text)
            pages.append({"page_number": index + 1, "text": text, "char_count": len(text)})
            if total_chars >= max_chars:
                break
        nonempty_pages = sum(1 for p in pages if p["char_count"] > 0)
        has_text_layer = total_chars >= MIN_TEXT_CHARS and nonempty_pages >= max(1, int(limit_pages * 0.15))
        if not has_text_layer:
            return ExtractionResult(
                status="needs_ocr",
                error_message="PDF 没有可用的文本层（可能是扫描版或纯图片 PDF），需要 OCR。第一版暂不执行 OCR，未建立全文索引。",
                page_count=total_pages,
                extracted_pages=len(pages),
                char_count=total_chars,
                has_text_layer=False,
                ocr_status="needed",
                file_sha256=file_sha,
                pages=pages,
                warnings=warnings,
            )
        sections = _build_sections(pages)
        structured = build_structured_fields(paper_meta or {}, pages, sections)
        chunks = build_chunks(pages, sections)
        ocr_status = "not_required"
        status = "ready"
        return ExtractionResult(
            status=status,
            page_count=total_pages,
            extracted_pages=len(pages),
            char_count=total_chars,
            has_text_layer=True,
            ocr_status=ocr_status,
            file_sha256=file_sha,
            pages=pages,
            sections=sections,
            chunks=chunks,
            structured=structured,
            warnings=warnings,
        )
    finally:
        try:
            doc.close()
        except Exception:  # noqa: BLE001
            pass