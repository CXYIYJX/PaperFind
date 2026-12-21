from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Iterable

DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s\"<>]+", re.IGNORECASE)


def normalize_doi(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/", "doi:"):
        if cleaned.startswith(prefix):
            cleaned = cleaned[len(prefix):]
    cleaned = cleaned.strip().rstrip(".,;)") if cleaned else ""
    return cleaned or None


def normalize_title(value: str | None) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).lower()
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def title_similarity(left: str | None, right: str | None) -> float:
    a = normalize_title(left)
    b = normalize_title(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = SequenceMatcher(None, a, b).ratio()
    ta, tb = set(a.split()), set(b.split())
    if ta and tb:
        jaccard = len(ta & tb) / len(ta | tb)
        containment = len(ta & tb) / min(len(ta), len(tb))
    else:
        jaccard = containment = 0.0
    return round(max(ratio, jaccard, containment * 0.92), 4)


def _author_tokens(name: str) -> set[str]:
    text = unicodedata.normalize("NFKC", name or "").lower()
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return set(text.split())


def author_overlap(candidate_authors: Iterable[str] | None, target_authors: Iterable[str] | None) -> int:
    left = [set(_author_tokens(a)) for a in (candidate_authors or []) if a]
    right = [set(_author_tokens(a)) for a in (target_authors or []) if a]
    matched = 0
    for right_tokens in right:
        if not right_tokens:
            continue
        if any(left_tokens and (left_tokens & right_tokens) for left_tokens in left):
            matched += 1
    return matched


def extract_dois(text: str | None) -> list[str]:
    if not isinstance(text, str):
        return []
    found: list[str] = []
    for raw in DOI_PATTERN.findall(text):
        doi = normalize_doi(raw)
        if doi and doi not in found:
            found.append(doi)
    return found


def match_paper_identity(
    *,
    target_doi: str | None,
    target_title: str | None,
    target_authors: Iterable[str] | None = None,
    target_year: int | None = None,
    candidate_doi: str | None = None,
    candidate_title: str | None = None,
    candidate_authors: Iterable[str] | None = None,
    candidate_year: int | None = None,
    extra_ids_match: bool | None = None,
) -> dict[str, Any]:
    """Apply the Phase 7 matching priority and never merge two distinct DOIs."""

    t_doi = normalize_doi(target_doi)
    c_doi = normalize_doi(candidate_doi)
    if t_doi and c_doi:
        if t_doi == c_doi:
            return {"status": "matched", "basis": "doi", "score": 1.0, "reason": "DOI 完全匹配"}
        return {"status": "mismatch", "basis": "doi_conflict", "score": 0.0, "reason": "候选 DOI 与目标 DOI 不同，禁止合并"}
    if extra_ids_match is True:
        return {"status": "matched", "basis": "pmid_arxiv_id", "score": 0.99, "reason": "PMID 或 arXiv ID 匹配"}

    sim = title_similarity(candidate_title, target_title)
    authors = author_overlap(candidate_authors, target_authors)
    year_ok = (
        target_year is not None
        and candidate_year is not None
        and abs(int(target_year) - int(candidate_year)) <= 2
    )
    year_conflict = (
        target_year is not None
        and candidate_year is not None
        and abs(int(target_year) - int(candidate_year)) > 4
    )
    if normalize_title(candidate_title) and normalize_title(candidate_title) == normalize_title(target_title):
        if authors or (candidate_authors is None and candidate_year is None):
            return {"status": "matched", "basis": "title_exact+author_year", "score": 0.98, "reason": "标题标准化后完全一致，作者或年份兼容"}
        if not target_authors or authors == 0:
            return {"status": "possible", "basis": "title_exact_no_author", "score": 0.9, "reason": "标题完全一致，但缺少作者佐证"}
        return {"status": "possible", "basis": "title_exact", "score": 0.88, "reason": "标题完全一致，但作者未完全匹配"}
    if sim >= 0.9:
        if authors >= 1 and not year_conflict:
            return {"status": "matched", "basis": "title_similar+author_year", "score": sim, "reason": "标题高相似且作者/年份验证通过"}
        if sim >= 0.95 and not year_conflict:
            return {"status": "possible", "basis": "title_similar", "score": sim, "reason": "标题高度相似但作者信息不足"}
        return {"status": "possible", "basis": "title_similar_weak", "score": sim, "reason": "标题相似但作者或年份存在冲突"}
    if sim >= 0.65:
        return {"status": "possible", "basis": "title_keyword", "score": sim, "reason": "标题关键词相关，需人工确认"}
    if year_ok and authors >= 1 and sim >= 0.5:
        return {"status": "possible", "basis": "author_year", "score": sim, "reason": "作者与年份接近，但标题相似度不足"}
    return {"status": "mismatch", "basis": "no_match", "score": sim, "reason": "标题、作者与年份均不匹配"}


def dedupe_key_for_location(
    *,
    provider: str,
    source_url: str | None,
    pdf_url: str | None,
    version_type: str | None = None,
) -> str:
    """Stable identity for version/file persistence (URL-first, never merges different DOIs)."""

    from app.services.urls import canonicalize_url

    if pdf_url:
        return "pdf:" + canonicalize_url(pdf_url)
    if source_url:
        return "src:" + canonicalize_url(source_url)
    return f"{provider}:{version_type or 'unknown'}"