from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

import pymupdf

from app.services.fulltext.matching import extract_dois, normalize_doi, normalize_title

# Very small stopword list used only for title token coverage evidence.
_TITLE_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "into",
    "that",
    "this",
    "are",
    "was",
    "were",
    "using",
    "based",
    "towards",
    "toward",
    "about",
    "over",
    "under",
    "between",
    "among",
    "their",
    "its",
    "our",
    "you",
    "your",
    "how",
    "what",
    "when",
    "where",
    "which",
    "who",
    "why",
    "does",
    "can",
    "not",
    "but",
    "via",
    "per",
    "than",
    "then",
    "also",
    "more",
    "most",
    "some",
    "such",
    "study",
    "paper",
    "article",
    "research",
}


@dataclass(slots=True)
class PdfTextExtraction:
    status: str = "error"  # ready | no_text_layer | encrypted | error | too_large
    text_pages: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    page_count: int = 0
    error: str | None = None

    @property
    def text_available(self) -> bool:
        return self.status == "ready" and bool("".join(self.text_pages).strip())


@dataclass(slots=True)
class PdfIdentityResult:
    status: str  # match | mismatch | unverified | not_applicable
    confidence: str = "none"  # high | medium | low | none
    score: float = 0.0
    reason: str | None = None
    basis: str | None = None
    evidence: list[str] = field(default_factory=list)
    extracted_doi: str | None = None
    extracted_title: str | None = None
    extracted_authors: list[str] = field(default_factory=list)
    extracted_year: int | None = None
    extracted_journal: str | None = None
    text_extracted: bool = False
    text_extraction_status: str = "not_attempted"
    # Explicit evidence fields requested for round-4 auditing/UI.
    doi_match: bool = False
    title_match: bool = False
    author_match: bool = False
    year_match: bool = False
    source_metadata_match: bool = False
    verification_evidence: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "confidence": self.confidence,
            "score": self.score,
            "reason": self.reason,
            "basis": self.basis,
            "evidence": list(self.evidence),
            "extracted_doi": self.extracted_doi,
            "extracted_title": self.extracted_title,
            "extracted_authors": list(self.extracted_authors),
            "extracted_year": self.extracted_year,
            "extracted_journal": self.extracted_journal,
            "text_extracted": self.text_extracted,
            "text_extraction_status": self.text_extraction_status,
            "doi_match": self.doi_match,
            "title_match": self.title_match,
            "author_match": self.author_match,
            "year_match": self.year_match,
            "source_metadata_match": self.source_metadata_match,
            "verification_evidence": list(self.verification_evidence or self.evidence),
        }


_DANGEROUS_ACTION_PATTERN = re.compile(r"/(?:JavaScript|JS|Launch|EmbeddedFile|RichMedia)\b", re.IGNORECASE)


def detect_dangerous_pdf_actions(data: bytes) -> str | None:
    """Inspect uncompressed PDF object dictionaries for active-content actions.

    Raw byte substring scans over compressed PDF streams produce false positives
    (for example a compressed stream may randomly contain the letters ``/js``).
    PyMuPDF is used only to read object dictionaries; JavaScript is never executed.
    """

    if not data or not data.startswith(b"%PDF-"):
        return None
    doc = None
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
        if getattr(doc, "needs_pass", False):
            return None
        for xref in range(1, int(doc.xref_length() or 1)):
            try:
                obj = doc.xref_object(xref, compressed=False) or ""
            except Exception:
                continue
            match = _DANGEROUS_ACTION_PATTERN.search(str(obj))
            if match:
                return f"PDF 对象包含危险动作标记 {match.group(0)}"
    except Exception:
        return None
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
    return None


def extract_pdf_first_pages(data: bytes, *, max_pages: int = 3, max_chars: int = 45000) -> PdfTextExtraction:
    """Extract text from the first pages of an in-memory PDF using PyMuPDF.

    Never persists the PDF and never raises on malformed input.
    """

    if not data:
        return PdfTextExtraction(status="error", error="PDF 内容为空")
    if len(data) > 40 * 1024 * 1024:
        return PdfTextExtraction(status="too_large", error="PDF 超过身份解析大小上限")
    doc = None
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
        if getattr(doc, "needs_pass", False):
            return PdfTextExtraction(status="encrypted", error="PDF 已加密，无法读取首页文本")
        page_count = int(doc.page_count or 0)
        if page_count <= 0:
            return PdfTextExtraction(status="error", page_count=0, error="PDF 没有可读取的页面")
        metadata = {}
        try:
            raw_meta = doc.metadata or {}
            if isinstance(raw_meta, dict):
                metadata = {str(k): str(v) for k, v in raw_meta.items() if v}
        except Exception:
            metadata = {}
        pages: list[str] = []
        total_chars = 0
        for index in range(min(max_pages, page_count)):
            try:
                page = doc.load_page(index)
                text = page.get_text("text", sort=True) or ""
            except Exception:
                text = ""
            if not text.strip():
                # Some PDFs only expose text in blocks mode; try once more.
                try:
                    rows = page.get_text("blocks") or []
                    text = "\n".join(str(row[4]) for row in rows if isinstance(row, (list, tuple)) and len(row) > 4)
                except Exception:
                    text = ""
            text = text.strip()
            if text:
                pages.append(text[:max_chars])
                total_chars += len(text)
                if total_chars >= max_chars:
                    break
        if not pages:
            return PdfTextExtraction(
                status="no_text_layer",
                page_count=page_count,
                metadata=metadata,
                error="PDF 前两页没有可提取的文字层（可能是扫描版或图片型 PDF）",
            )
        return PdfTextExtraction(status="ready", text_pages=pages, metadata=metadata, page_count=page_count)
    except Exception as exc:  # noqa: BLE001 - malformed PDFs must never crash verification
        return PdfTextExtraction(status="error", error=f"PDF 解析失败：{type(exc).__name__}")
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass


def _normalize_text(value: str | None) -> str:
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).lower()
    return re.sub(r"\s+", " ", text).strip()


def _token_set(text: str) -> set[str]:
    return {token for token in re.split(r"[^\w]+", text, flags=re.UNICODE) if token}


def _analyze_title(target_title: str | None, page_texts: list[str]) -> tuple[float, bool, bool, list[str]]:
    """Return (token coverage, exact_title, embedded_in_longer_title, evidence).

    A title is only treated as "exact" when it appears as a standalone title line /
    contiguous title-line block (or as a whole-token sequence at a line boundary).
    Finding a short target title inside a longer different title (e.g. "Advances in
    natural language processing" inside "Recent Advances in Natural Language
    Processing via ...") is explicitly *not* an exact title match.
    """

    target_norm = normalize_title(target_title)
    if not target_norm:
        return 0.0, False, False, []
    page_norms = [normalize_title(text) for text in page_texts if text]
    combined_norm = " ".join(page_norms)
    if not combined_norm:
        return 0.0, False, False, []

    target_tokens = target_norm.split()
    exact = False
    embedded_longer = False
    # 1) Standalone title line or wrapped title across consecutive lines in the first page.
    first_lines = []
    for line in (page_texts[0] if page_texts else "").splitlines():
        norm_line = normalize_title(line)
        if norm_line:
            first_lines.append(norm_line)
    first_lines = first_lines[:20]
    for start in range(len(first_lines)):
        for width in range(1, min(6, len(first_lines) - start) + 1):
            window = " ".join(first_lines[start:start + width]).strip()
            if window == target_norm:
                exact = True
                break
        if exact:
            break

    # 2) Whole-token sequence: accept only at a line boundary (target at line start/end);
    #    reject sequences embedded in a longer title line with extra words on both sides.
    if not exact:
        for page_text in page_texts[:2]:
            for line in str(page_text or "").splitlines():
                norm_line = normalize_title(line)
                if not norm_line:
                    continue
                tokens = norm_line.split()
                n = len(target_tokens)
                for idx in range(0, max(0, len(tokens) - n) + 1):
                    if tokens[idx:idx + n] == target_tokens:
                        before = tokens[:idx]
                        after = tokens[idx + n:]
                        if not before and (not after or len(after) <= 12):
                            # target title starts the line; trailing text may be authors/year on same line
                            exact = True
                            break
                        if len(before) <= 3 and after and before[-1] in {"title", "article"}:
                            exact = True
                            break
                        # Extra non-boilerplate words before and after -> embedded in a longer title.
                        if before or after:
                            embedded_longer = True
                if exact:
                    break
            if exact:
                break

    # 3) Compact substring only counts as exact when it is not embedded inside longer
    #    alphanumeric words (e.g. "recentadvances...").
    if not exact:
        compact_target = re.sub(r"\s+", "", target_norm)
        for page_text in page_texts[:2]:
            compact_page = re.sub(r"\s+", "", normalize_title(page_text))
            pos = compact_page.find(compact_target) if compact_target else -1
            if pos >= 0:
                before_ch = compact_page[pos - 1] if pos > 0 else ""
                after_ch = compact_page[pos + len(compact_target)] if pos + len(compact_target) < len(compact_page) else ""
                if not (before_ch.isalnum() and after_ch.isalnum()):
                    # boundary-safe compact occurrence; guard against a longer title line
                    if not before_ch.isalnum() and not after_ch.isalnum():
                        exact = True
                        break
                else:
                    embedded_longer = True

    tokens_for_coverage = [t for t in target_tokens if len(t) >= 3 and t not in _TITLE_STOPWORDS]
    if not tokens_for_coverage:
        tokens_for_coverage = [t for t in target_tokens if len(t) >= 2]
    if not tokens_for_coverage:
        return (1.0 if exact else 0.0), exact, embedded_longer, ["PDF 正文标题与目标标题标准化后完全一致"] if exact else []
    page_tokens = _token_set(combined_norm)
    unique_target = list(dict.fromkeys(tokens_for_coverage))
    matched = [token for token in unique_target if token in page_tokens]
    coverage = len(matched) / len(unique_target)
    if exact:
        evidence = ["PDF 正文标题行与目标标题标准化后完全一致"]
    elif embedded_longer:
        evidence = [f"PDF 标题词覆盖 {len(matched)}/{len(unique_target)} 个目标标题词，但目标标题仅作为更长标题的一部分出现"]
    else:
        evidence = [f"PDF 正文标题词覆盖 {len(matched)}/{len(unique_target)} 个目标标题词"]
    return round(coverage, 4), exact, embedded_longer, evidence


def _title_evidence(target_title: str | None, page_texts: list[str]) -> tuple[float, bool, list[str]]:
    score, exact, _embedded, evidence = _analyze_title(target_title, page_texts)
    return score, exact, evidence


def _author_evidence(target_authors: Iterable[str] | None, page_text: str, page_norm: str) -> tuple[list[str], list[str]]:
    matched: list[str] = []
    evidence: list[str] = []
    page_tokens = _token_set(page_norm)
    for raw_name in target_authors or []:
        name = str(raw_name or "").strip()
        if not name:
            continue
        normalized = normalize_title(name)
        if not normalized:
            continue
        full_hit = normalized and normalized in page_norm
        name_tokens = [token for token in normalized.split() if len(token) >= 2]
        surname = name_tokens[-1] if name_tokens else ""
        surname_hit = bool(surname and len(surname) >= 2 and surname in page_tokens)
        if full_hit or surname_hit:
            matched.append(name)
    if matched:
        evidence.append("PDF 首页出现目标作者信息：" + "、".join(matched[:4]))
    return matched, evidence


def _prominent_dois(page_text: str) -> list[str]:
    lowered = page_text or ""
    head = lowered[:1400]
    abstract_index = lowered.lower().find("abstract")
    if 400 < abstract_index < 1400:
        head = lowered[:abstract_index]
    return extract_dois(head)


def _detect_years(page_text: str) -> list[int]:
    years: list[int] = []
    for raw in re.findall(r"\b(19[0-9]{2}|20[0-3][0-9])\b", page_text or ""):
        try:
            year = int(raw)
        except ValueError:
            continue
        if year not in years:
            years.append(year)
    return years


def identify_pdf_identity(
    *,
    extraction: PdfTextExtraction,
    expected_doi: str | None = None,
    expected_title: str | None = None,
    expected_authors: Iterable[str] | None = None,
    expected_year: int | None = None,
    expected_journal: str | None = None,
    header_basis: str | None = None,
    source_metadata_match: bool = False,
) -> PdfIdentityResult:
    """Combine PDF first-page text evidence to decide whether it belongs to the target paper.

    Policy:
    - ``match`` requires positive evidence from the PDF text (not merely a valid header).
    - ``mismatch`` requires positive conflicting evidence; ambiguous files stay ``unverified``.
    - Never declare identity from filename or PDF metadata alone.
    """

    target_doi = normalize_doi(expected_doi)
    target_title = (expected_title or "").strip()
    if not target_doi and not target_title:
        return PdfIdentityResult(
            status="not_applicable",
            confidence="none",
            reason=None,
            basis="no_target_identity",
            text_extracted=extraction.text_available,
            text_extraction_status=extraction.status,
            source_metadata_match=bool(source_metadata_match),
        )

    if not extraction.text_available:
        reason = extraction.error or "PDF 无法提取正文文本，不能确认其是否属于目标论文"
        return PdfIdentityResult(
            status="unverified",
            confidence="none",
            reason=reason,
            basis=f"pdf_text_{extraction.status}",
            evidence=[reason],
            text_extracted=False,
            text_extraction_status=extraction.status,
            source_metadata_match=bool(source_metadata_match),
            verification_evidence=[reason],
        )

    authors = [str(a).strip() for a in (expected_authors or []) if str(a or "").strip()]
    page_texts = extraction.text_pages
    combined_raw = "\n".join(page_texts)
    combined_norm = normalize_title(combined_raw)
    first_raw = page_texts[0] if page_texts else combined_raw
    first_norm = normalize_title(first_raw)

    found_dois: list[str] = []
    for doi in extract_dois(combined_raw) + extract_dois(str(extraction.metadata.get("doi") or "")):
        if doi and doi not in found_dois:
            found_dois.append(doi)
    prominent_dois = _prominent_dois(first_raw)
    target_doi_found = bool(target_doi and target_doi in found_dois)
    extracted_doi = target_doi if target_doi_found else (prominent_dois[0] if prominent_dois else (found_dois[0] if found_dois else None))

    title_score, title_exact, title_embedded_longer, title_evidence = _analyze_title(target_title, page_texts)
    authors_matched, author_evidence = _author_evidence(authors, combined_raw, combined_norm or first_norm)
    detected_years = _detect_years(combined_raw)
    year_found = bool(
        expected_year is not None
        and any(abs(int(expected_year) - year) <= 1 for year in detected_years)
    )
    journal_norm = normalize_title(expected_journal)
    journal_found = bool(journal_norm and journal_norm in combined_norm)
    evidence: list[str] = list(title_evidence) + list(author_evidence)
    if expected_year is not None:
        if year_found:
            evidence.append(f"PDF 首页出现与目标年份一致的年份（{expected_year}）")
        elif detected_years:
            evidence.append("PDF 首页年份：" + "、".join(str(y) for y in detected_years[:5]))
    if journal_found:
        evidence.append("PDF 正文出现目标期刊名称")
    if header_basis:
        evidence.append(f"文件头初步证据：{header_basis}")

    extracted_title = target_title if title_score >= 0.85 else None
    extracted_year = expected_year if year_found else (detected_years[0] if detected_years else None)
    extracted_journal = expected_journal if journal_found else None

    def result(
        status: str,
        *,
        confidence: str,
        score: float,
        reason: str,
        basis: str,
    ) -> PdfIdentityResult:
        return PdfIdentityResult(
            status=status,
            confidence=confidence,
            score=round(float(score), 4),
            reason=reason,
            basis=basis,
            evidence=evidence,
            extracted_doi=extracted_doi,
            extracted_title=extracted_title,
            extracted_authors=authors_matched,
            extracted_year=extracted_year,
            extracted_journal=extracted_journal,
            text_extracted=True,
            text_extraction_status=extraction.status,
            doi_match=bool(target_doi_found),
            title_match=bool(target_title and (title_exact or (title_score >= 0.70 and not title_embedded_longer))),
            author_match=bool(authors_matched),
            year_match=bool(year_found),
            source_metadata_match=bool(source_metadata_match),
            verification_evidence=list(evidence),
        )

    # 1) Target DOI directly present in the PDF text: strongest positive evidence.
    if target_doi_found:
        evidence.insert(0, f"PDF 正文提取到目标 DOI：{target_doi}")
        confidence = "high" if (title_exact or title_score >= 0.8 or not target_title) else "medium"
        return result(
            "match",
            confidence=confidence,
            score=1.0,
            reason=f"PDF 正文中提取到目标 DOI（{target_doi}）",
            basis="pdf_text_doi_exact",
        )

    # 2) Positive conflicting DOI + no meaningful title/author evidence: wrong paper.
    conflicting = [doi for doi in prominent_dois if target_doi and doi != target_doi]
    if conflicting and title_score < 0.45 and not authors_matched and len(combined_raw.strip()) >= 200:
        evidence.insert(0, f"PDF 首页显著位置出现不同 DOI：{conflicting[0]}")
        return result(
            "mismatch",
            confidence="high",
            score=0.1,
            reason=f"PDF 首页显著 DOI 与目标不同（{conflicting[0]}），且标题、作者均不匹配",
            basis="pdf_text_doi_conflict",
        )

    has_author_or_year = bool(authors_matched) or year_found
    if title_exact or title_score >= 0.85:
        if target_title and not authors and expected_year is None:
            # No auxiliary metadata was supplied; only a standalone exact title is strong enough.
            if title_exact and not title_embedded_longer:
                return result(
                    "match",
                    confidence="high",
                    score=title_score,
                    reason="PDF 正文标题与目标标题完全一致（未提供作者/年份辅助信息）",
                    basis="pdf_text_title_only",
                )
        if authors_matched:
            confidence = "high" if (title_exact or title_score >= 0.95) and (year_found or expected_year is None) else "medium"
            return result(
                "match",
                confidence=confidence,
                score=max(title_score, 0.92 if title_exact else title_score),
                reason="PDF 正文标题与目标一致，且出现目标作者信息",
                basis="pdf_text_title_exact+author" if title_exact else "pdf_text_title_similar+author",
            )
        # Title + year alone is NEVER sufficient. Without author confirmation an
        # embedded title fragment (e.g. a survey mentioning a shorter title) is a
        # conflicting different-paper signal; otherwise the identity stays unverified.
        if title_embedded_longer and authors:
            evidence.insert(
                0,
                "PDF 标题是更长不同标题的一部分，且未出现目标作者（疑似不同论文/综述）",
            )
            return result(
                "mismatch",
                confidence="high",
                score=min(title_score, 0.25),
                reason="PDF 标题仅作为更长标题的一部分出现，且未出现目标作者，判定为不同论文",
                basis="pdf_text_title_embedded_author_conflict",
            )
        if year_found and target_title:
            return result(
                "unverified",
                confidence="low",
                score=title_score,
                reason="PDF 正文出现目标标题词和年份，但未确认目标作者且缺少 DOI，身份证据不足",
                basis="pdf_text_title_year_no_author",
            )
        if authors or expected_year is not None:
            return result(
                "unverified",
                confidence="low",
                score=title_score,
                reason="PDF 正文标题与目标一致，但未能确认作者或年份，身份证据不足",
                basis="pdf_text_title_only_no_author_year",
            )

    if title_score >= 0.70 and authors_matched and year_found and not title_embedded_longer:
        return result(
            "match",
            confidence="medium",
            score=title_score,
            reason="PDF 正文标题词覆盖率较高，且作者与年份均匹配",
            basis="pdf_text_title_tokens+author+year",
        )

    if title_score < 0.35 and len(authors) >= 2 and not authors_matched and len(combined_raw.strip()) >= 300:
        return result(
            "unverified",
            confidence="low",
            score=title_score,
            reason="PDF 文件有效，但正文标题与目标差异较大且未找到作者信息，身份待确认",
            basis="pdf_text_weak_evidence",
        )

    return result(
        "unverified",
        confidence="low",
        score=title_score,
        reason="PDF 文件有效，但正文中没有足够的目标 DOI/标题/作者证据确认其属于目标论文",
        basis="pdf_text_insufficient_evidence",
    )