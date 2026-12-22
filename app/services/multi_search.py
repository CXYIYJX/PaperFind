from __future__ import annotations

import asyncio
import html
import logging
import math
import re
import time
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from app.errors import (
    InvalidSearchQueryError,
    PaperFindError,
    UpstreamError,
    UpstreamTimeoutError,
)
from app.schemas import (
    Author,
    FilterCapability,
    MultiSearchResponse,
    OpenAccessInfo,
    PaperSearchItem,
    SourceDiagnostic,
)
from app.services.arxiv import ArxivService, normalize_arxiv_id
from app.services.crossref import CrossrefService
from app.services.labels import (
    document_type_label,
    license_category_label,
    license_status_for,
    license_status_label,
    match_type_label,
    normalize_document_type,
    normalize_license_category,
    oa_status_label,
    result_state_label,
    version_label,
    version_type_label,
)
from app.services.metadata_sources import (
    CoreSearchService,
    DoajSearchService,
    EuropePmcSearchService,
    OpenAireSearchService,
    SemanticScholarSearchService,
)
from app.services.openalex import OpenAlexService
from app.services.pubmed import PubMedService
from app.services.records import MetadataRecord
from app.services.unpaywall import UnpaywallService
from app.services.urls import clean_http_url

logger = logging.getLogger(__name__)

SEARCH_MODES = {"title", "keywords", "author", "pmid", "arxiv", "orcid", "issn"}
LEGACY_FETCH_LIMIT = 40
FETCH_LIMIT = LEGACY_FETCH_LIMIT
MAX_QUERY_LENGTH = 300
MAX_PAGE_SIZE = 50
MIN_METADATA_FETCH = 30
_ORCID_RE = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$", re.IGNORECASE)
_ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dX]$", re.IGNORECASE)
MODE_LABELS = {
    "title": "标题",
    "keywords": "关键词",
    "author": "作者",
    "pmid": "PMID",
    "arxiv": "arXiv ID",
    "orcid": "ORCID",
    "issn": "ISSN",
}
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_SPLIT_KEYWORDS_RE = re.compile(r"[,，;；\s]+")
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
SOURCE_PROVIDER_TO_RECORD_SOURCE = {
    "crossref": "Crossref",
    "openalex": "OpenAlex",
    "pubmed": "PubMed",
    "arxiv": "arXiv",
    "semantic_scholar": "Semantic Scholar",
    "openaire": "OpenAIRE",
    "europepmc": "Europe PMC",
    "doaj": "DOAJ",
    "core": "CORE",
}


def normalize_text(value: str | None) -> str:
    """Casefold, remove punctuation and collapse whitespace for matching/dedupe."""

    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", html.unescape(value)).lower()
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def tokenize(value: str | None) -> list[str]:
    """Tokenize Latin text by words and CJK runs into overlapping bigrams.

    Chinese titles are normally written without spaces; splitting CJK runs
    into bigrams lets partial-title matching work while keeping Latin tokens
    unchanged for existing tests and ranking behaviour.
    """

    normalized = normalize_text(value)
    tokens: list[str] = []
    for part in normalized.split():
        if _CJK_RE.search(part):
            for match in _CJK_RE.finditer(part):
                run = match.group(0)
                if len(run) == 1:
                    tokens.append(run)
                else:
                    tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
            remainder = _CJK_RE.sub(" ", part)
            tokens.extend(piece for piece in remainder.split() if piece)
        else:
            tokens.append(part)
    return [token for token in tokens if token]


def _unique_tokens(tokens: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def split_keywords(query: str) -> list[str]:
    parts = [part.strip() for part in _SPLIT_KEYWORDS_RE.split(query.strip()) if part.strip()]
    return parts


def clean_doi(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = html.unescape(value).strip()
    text = _DOI_PREFIX_RE.sub("", text).strip()
    text = text.rstrip(".,;)")
    if not text or any(ch.isspace() for ch in text):
        return None
    if not text.lower().startswith("10."):
        return None
    return text


def _doi_from_openalex_work(work: dict[str, Any]) -> str | None:
    return clean_doi(work.get("doi"))


@dataclass(slots=True)
class _MergedPaper:
    key: str
    title: str = ""
    authors: list[Author] = field(default_factory=list)
    journal: str | None = None
    year: int | None = None
    doi: str | None = None
    pmid: str | None = None
    arxiv_id: str | None = None
    is_oa: bool | None = None
    oa_status: str | None = None
    oa_url: str | None = None
    oa_pdf_url: str | None = None
    oa_pdf_urls: list[str] = field(default_factory=list)
    oa_pdf_source: str | None = None
    oa_version: str | None = None
    oa_license: str | None = None
    oa_source: str | None = None
    landing_page_url: str | None = None
    abstract: str | None = None
    keywords: list[str] = field(default_factory=list)
    subjects: list[str] = field(default_factory=list)
    affiliations: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)
    first_author: str | None = None
    corresponding_authors: list[str] = field(default_factory=list)
    document_type: str | None = None
    language: str | None = None
    cited_by_count: int | None = None
    cited_by_source: str | None = None
    sources: list[str] = field(default_factory=list)
    relevance: float = 0.0
    match_type: str = "keyword"
    relevance_score: float | None = None
    pdf_verified: bool | None = None
    pdf_check_status: str | None = None


def _record_identity(record: MetadataRecord) -> tuple[str | None, list[str]]:
    doi = clean_doi(record.doi)
    keys: list[str] = []
    if doi:
        keys.append("doi:" + doi.lower())
    pmid = str(record.pmid).strip() if record.pmid else None
    if pmid:
        keys.append("pmid:" + pmid)
    title_key = normalize_text(record.title)
    if title_key:
        keys.append("title:" + title_key)
    if not keys:
        return None, []
    return keys[0], keys


def _merge_record(paper: _MergedPaper, record: MetadataRecord) -> None:
    title = (record.title or "").strip()
    if title and not paper.title:
        paper.title = title
    if record.authors and len(record.authors) > len(paper.authors):
        paper.authors = list(record.authors)
    if not paper.journal and record.journal:
        paper.journal = record.journal
    if paper.year is None and record.year is not None:
        paper.year = record.year
    if not paper.doi:
        paper.doi = clean_doi(record.doi)
    if not paper.pmid and record.pmid:
        paper.pmid = str(record.pmid)
    if not paper.arxiv_id and record.arxiv_id:
        paper.arxiv_id = record.arxiv_id
    if not paper.landing_page_url and record.landing_page_url:
        paper.landing_page_url = record.landing_page_url
    if record.abstract and (not paper.abstract or len(record.abstract) > len(paper.abstract)):
        paper.abstract = record.abstract
    for keyword in record.keywords:
        if keyword and keyword not in paper.keywords:
            paper.keywords.append(keyword)

    if record.source and record.source not in paper.sources:
        paper.sources.append(record.source)

    strong_oa_source = record.source in {"OpenAlex", "Unpaywall", "arXiv"}
    if record.is_oa is not None:
        if paper.is_oa is None or strong_oa_source:
            paper.is_oa = record.is_oa
    if record.oa_status:
        if not paper.oa_status or strong_oa_source:
            paper.oa_status = record.oa_status
    if record.oa_url and (not paper.oa_url or strong_oa_source):
        paper.oa_url = record.oa_url
    if record.oa_pdf_url and (not paper.oa_pdf_url or (strong_oa_source and paper.oa_pdf_source != "Unpaywall")):
        paper.oa_pdf_url = record.oa_pdf_url
        paper.oa_pdf_source = record.source
    for pdf_url in [*record.oa_pdf_urls, record.oa_pdf_url]:
        cleaned_pdf = clean_http_url(pdf_url)
        if cleaned_pdf and cleaned_pdf not in paper.oa_pdf_urls:
            paper.oa_pdf_urls.append(cleaned_pdf)
    if record.oa_version and (not paper.oa_version or strong_oa_source):
        paper.oa_version = record.oa_version
    if record.oa_license and (not paper.oa_license or strong_oa_source):
        paper.oa_license = record.oa_license
    if record.oa_source and (not paper.oa_source or strong_oa_source):
        paper.oa_source = record.oa_source
    if record.source == "Unpaywall" and record.oa_pdf_url:
        paper.oa_pdf_source = "Unpaywall"

    if record.first_author and not paper.first_author:
        paper.first_author = record.first_author
    if not paper.first_author and paper.authors:
        paper.first_author = paper.authors[0].name
    for affiliation in record.affiliations:
        if affiliation and affiliation not in paper.affiliations:
            paper.affiliations.append(affiliation)
    for country in record.countries:
        if country and country.upper() not in paper.countries:
            paper.countries.append(country.upper())
    for author in record.authors:
        if author.affiliation and author.affiliation not in paper.affiliations:
            paper.affiliations.append(author.affiliation)
    for author_name in record.corresponding_authors:
        if author_name and author_name not in paper.corresponding_authors:
            paper.corresponding_authors.append(author_name)
    for subject in record.subjects:
        if subject and subject not in paper.subjects:
            paper.subjects.append(subject)
    for keyword in record.keywords:
        if keyword and keyword not in paper.subjects:
            paper.subjects.append(keyword)
    if record.language and not paper.language:
        paper.language = record.language
    if record.document_type and (not paper.document_type or record.source == "OpenAlex"):
        paper.document_type = record.document_type
    if record.cited_by_count is not None:
        if record.source == "OpenAlex":
            paper.cited_by_count = record.cited_by_count
            paper.cited_by_source = record.cited_by_source or "OpenAlex"
        elif paper.cited_by_count is None:
            paper.cited_by_count = record.cited_by_count
            paper.cited_by_source = record.cited_by_source or record.source


def _title_similarity(left: str | None, right: str | None) -> float:
    """Normalized title similarity used only when stable IDs are absent."""

    a = normalize_text(left)
    b = normalize_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if min(len(a), len(b)) < 8:
        return 0.0
    ratio = SequenceMatcher(None, a, b).ratio()
    tokens_a = set(tokenize(a))
    tokens_b = set(tokenize(b))
    union = tokens_a | tokens_b
    jaccard = len(tokens_a & tokens_b) / len(union) if union else 0.0
    return max(ratio, jaccard)


def _author_overlap(left: list[Author], right: list[Author]) -> bool:
    if not left or not right:
        return True
    left_tokens: set[str] = set()
    right_tokens: set[str] = set()
    for author in left:
        left_tokens.update(token for token in tokenize(author.name) if len(token) >= 2)
    for author in right:
        right_tokens.update(token for token in tokenize(author.name) if len(token) >= 2)
    if not left_tokens or not right_tokens:
        return True
    # Latin names: require a shared surname/token of length >= 3 when available;
    # CJK names: shared bigram is already meaningful.
    shared = left_tokens & right_tokens
    if not shared:
        return False
    return any(len(token) >= 3 or _CJK_RE.search(token) for token in shared)


def _metadata_compatible(paper: _MergedPaper, record: MetadataRecord) -> bool:
    if not _author_overlap(paper.authors, record.authors):
        return False
    if paper.year is not None and record.year is not None and abs(paper.year - record.year) > 1:
        return False
    return True


def _can_merge_by_title(paper: _MergedPaper, record: MetadataRecord, doi: str | None) -> bool:
    # Two different DOI-bearing records must never merge by title alone.
    if doi and (paper.doi or paper.pmid):
        return False
    return _metadata_compatible(paper, record)


def merge_records(records: list[MetadataRecord]) -> list[_MergedPaper]:
    """Merge records across providers by DOI, then PMID, then normalized title."""

    papers: list[_MergedPaper] = []
    index: dict[str, _MergedPaper] = {}

    for record in records:
        title = (record.title or "").strip()
        if not title:
            continue

        doi = clean_doi(record.doi)
        pmid = str(record.pmid).strip() if record.pmid else None
        title_key = normalize_text(title)

        existing: _MergedPaper | None = None
        if doi:
            existing = index.get("doi:" + doi.lower())
        if existing is None and pmid:
            existing = index.get("pmid:" + pmid)
        if existing is None and record.arxiv_id:
            existing = index.get("arxiv:" + record.arxiv_id.lower())
        if existing is None and title_key:
            title_candidates: list[_MergedPaper] = []
            direct = index.get("title:" + title_key)
            if direct is not None:
                title_candidates.append(direct)
            for candidate in papers:
                if candidate not in title_candidates:
                    title_candidates.append(candidate)
            for candidate in title_candidates:
                similarity = _title_similarity(title, candidate.title)
                if similarity < (1.0 if normalize_text(title) == normalize_text(candidate.title) else 0.92):
                    continue
                if _can_merge_by_title(candidate, record, doi):
                    existing = candidate
                    break

        if existing is None:
            primary = (
                "doi:" + doi.lower()
                if doi
                else "pmid:" + pmid
                if pmid
                else "arxiv:" + record.arxiv_id.lower()
                if record.arxiv_id
                else "title:" + (title_key or title.lower())
            )
            existing = _MergedPaper(key=primary, title=title)
            papers.append(existing)

        _merge_record(existing, record)

        if doi:
            index[("doi:" + doi.lower())] = existing
        if existing.doi:
            index["doi:" + existing.doi.lower()] = existing
        if pmid:
            index["pmid:" + pmid] = existing
        if existing.pmid:
            index["pmid:" + existing.pmid] = existing
        if record.arxiv_id:
            index["arxiv:" + record.arxiv_id.lower()] = existing
        if existing.arxiv_id:
            index["arxiv:" + existing.arxiv_id.lower()] = existing
        if title_key:
            index.setdefault("title:" + title_key, existing)
        if existing.title:
            merged_title_key = normalize_text(existing.title)
            if merged_title_key:
                index.setdefault("title:" + merged_title_key, existing)

    return papers


def _term_hits(tokens: list[str], haystack: str) -> int:
    if not tokens or not haystack:
        return 0
    return sum(1 for token in tokens if token in haystack)


def classify_title_match(query: str, title: str | None) -> str:
    """Classify how a candidate title matches the user query: exact/high/keyword."""

    normalized_query = normalize_text(query)
    normalized_title = normalize_text(title)
    if not normalized_query or not normalized_title:
        return "keyword"
    if normalized_query == normalized_title:
        return "exact"
    if _title_similarity(normalized_query, normalized_title) >= 0.82:
        return "high"
    query_tokens = [token for token in tokenize(normalized_query) if len(token) >= 2]
    if query_tokens:
        hits = sum(1 for token in query_tokens if token in normalized_title)
        if hits / len(query_tokens) >= 0.8:
            return "high"
    return "keyword"


MATCH_RANK = {"exact": 0, "high": 1, "keyword": 2}


def compute_relevance(mode: str, query: str, tokens: list[str], paper: _MergedPaper) -> float:
    if mode in {"pmid", "arxiv", "orcid", "issn"}:
        return 100.0

    q_norm = normalize_text(query)
    title_norm = normalize_text(paper.title)
    if not q_norm or not tokens:
        return 0.0

    if mode == "title":
        if title_norm == q_norm:
            return 100.0
        if q_norm in title_norm:
            bonus = len(q_norm) / max(len(title_norm), 1)
            return 88.0 + bonus * 10.0
        matched = _term_hits(tokens, title_norm)
        if not matched:
            return 0.0
        coverage = matched / len(tokens)
        return 30.0 + coverage * 55.0

    if mode == "author":
        q_tokens = set(tokens)
        best = 0.0
        for author in paper.authors:
            author_tokens = set(tokenize(author.name))
            if not author_tokens:
                continue
            if q_tokens == author_tokens:
                return 100.0
            if q_tokens.issubset(author_tokens):
                best = max(best, 95.0)
                continue
            overlap = len(q_tokens & author_tokens) / len(q_tokens)
            if overlap > 0:
                best = max(best, 45.0 * overlap)
        return best

    if mode == "keywords":
        haystack = " ".join(
            [
                title_norm,
                normalize_text(paper.abstract),
                normalize_text(" ".join(paper.keywords)),
            ]
        )
        matched = _term_hits(tokens, haystack)
        if not matched:
            return 0.0
        score = (matched / len(tokens)) * 80.0
        if q_norm in haystack:
            score += 20.0
        if q_norm in title_norm:
            score += 10.0
        return score

    return 0.0


def _oa_label(is_oa: bool | None, status: str | None) -> str:
    if status:
        return oa_status_label(status)
    if is_oa is True:
        return "开放获取"
    if is_oa is False:
        return "非开放获取"
    return "开放获取状态未知"


def _free_pdf_status(paper: _MergedPaper) -> tuple[str, str]:
    if paper.is_oa is False:
        return "none", "暂未发现免费 PDF"
    if paper.is_oa is True:
        if paper.oa_pdf_url:
            return "likely", "可能有免费 PDF，点击查看并验证"
        if paper.oa_url or paper.landing_page_url:
            return "landing_only", "有开放获取页面，需点击查看并验证"
        return "unknown", "开放获取，但未返回全文地址"
    if paper.oa_pdf_url:
        return "likely", "可能有免费 PDF，点击查看并验证"
    return "unknown", "开放获取状态未知"


class MultiSearchService:
    def __init__(
        self,
        *,
        crossref: CrossrefService,
        openalex: OpenAlexService,
        pubmed: PubMedService,
        unpaywall: UnpaywallService,
        arxiv: ArxivService | None = None,
        semantic_scholar: SemanticScholarSearchService | None = None,
        openaire_search: OpenAireSearchService | None = None,
        europepmc: EuropePmcSearchService | None = None,
        doaj: DoajSearchService | None = None,
        core: CoreSearchService | None = None,
        pdf_service: Any | None = None,
        candidate_cap: int = 100,
    ) -> None:
        self.crossref = crossref
        self.openalex = openalex
        self.pubmed = pubmed
        self.unpaywall = unpaywall
        self.arxiv = arxiv
        self.semantic_scholar = semantic_scholar
        self.openaire_search = openaire_search
        self.europepmc = europepmc
        self.doaj = doaj
        self.core = core
        self.pdf_service = pdf_service
        self.candidate_cap = max(40, min(int(candidate_cap or 100), 200))

    @staticmethod
    def _prepare_query(mode: str, query: str) -> tuple[str, str, list[str]]:
        raw = " ".join((query or "").split())
        if not raw:
            raise InvalidSearchQueryError("请输入检索内容，例如论文标题、关键词、作者或 PMID。")
        if len(raw) > MAX_QUERY_LENGTH:
            raise InvalidSearchQueryError("检索内容过长，请控制在 300 个字符以内。")

        if mode == "keywords":
            keywords = split_keywords(raw)
            if not keywords:
                raise InvalidSearchQueryError("请输入至少一个关键词。")
            tokens = _unique_tokens([token for keyword in keywords for token in tokenize(keyword)])
            if not tokens:
                raise InvalidSearchQueryError("关键词检索请至少输入一个有效词语。")
            return raw, " ".join(keywords), tokens

        if mode == "title":
            tokens = _unique_tokens(tokenize(raw))
            if not tokens:
                raise InvalidSearchQueryError("标题检索请至少输入一个有效单词。")
            return raw, raw, tokens

        if mode == "author":
            tokens = _unique_tokens(tokenize(raw))
            if not tokens:
                raise InvalidSearchQueryError("作者检索请至少输入一个有效姓名。")
            return raw, raw, tokens

        if mode == "pmid":
            cleaned = " ".join(raw.split())
            if not re.fullmatch(r"\d{1,9}", cleaned):
                raise InvalidSearchQueryError("PMID 应为 1 到 9 位数字，请检查后重试。")
            return raw, cleaned, []

        if mode == "arxiv":
            return raw, normalize_arxiv_id(raw), []

        if mode == "orcid":
            cleaned = re.sub(r"^https?://(?:www\.)?orcid\.org/", "", raw, flags=re.IGNORECASE).strip()
            if not _ORCID_RE.fullmatch(cleaned):
                raise InvalidSearchQueryError("ORCID 格式不正确，请输入类似 0000-0002-1825-0097 的编号。")
            return raw, cleaned.upper(), []

        if mode == "issn":
            cleaned = raw.replace(" ", "")
            if not _ISSN_RE.fullmatch(cleaned):
                raise InvalidSearchQueryError("ISSN 格式不正确，请输入类似 0020-0255 的编号。")
            return raw, cleaned.upper(), []

        raise InvalidSearchQueryError(
            "不支持的检索类型，请选择标题、关键词、作者、PMID、arXiv ID、ORCID 或 ISSN。"
        )

    @staticmethod
    def _openalex_records(works: list[dict[str, Any]], openalex: OpenAlexService) -> list[MetadataRecord]:
        records: list[MetadataRecord] = []
        for work in works:
            doi = _doi_from_openalex_work(work)
            record = openalex.parse_metadata(doi or "", work)
            record.doi = doi
            if not doi and record.landing_page_url == "https://doi.org/":
                record.landing_page_url = None
            if record.title and record.title.strip():
                records.append(record)
        return records

    @staticmethod
    def _source_warning(label: str, error: Exception) -> str:
        if isinstance(error, UpstreamTimeoutError):
            return f"{label} 响应超时，部分检索结果可能缺失。"
        if isinstance(error, PaperFindError):
            return f"{label} 暂时不可用：{error.message}"
        return f"{label} 暂时不可用，部分检索结果可能缺失。"

    @staticmethod
    def _timed(coro: Any) -> Any:
        async def runner() -> tuple[Any, float, Exception | None]:
            started = time.perf_counter()
            try:
                value = await coro
                return value, (time.perf_counter() - started) * 1000.0, None
            except Exception as exc:  # noqa: BLE001 - gather handles each source independently
                return None, (time.perf_counter() - started) * 1000.0, exc

        return runner()

    @staticmethod
    def _status_from_error(error: Exception) -> str:
        if isinstance(error, UpstreamTimeoutError):
            return "timeout"
        text = str(error)
        if "429" in text or "频率受限" in text or "冷却" in text:
            return "rate_limited"
        if "403" in text:
            return "forbidden"
        return "error"

    def _apply_source_match_stats(self, diagnostics: list[SourceDiagnostic], papers: list[_MergedPaper]) -> None:
        """Fill per-query deduplicated match stats from merged papers.

        ``fetched`` = raw candidates returned by the upstream source;
        ``matched`` / ``matched_papers`` = unique merged papers in this query attributed to
        the source (before pagination); ``unique_papers`` = merged papers attributed to
        this source only. These are per-query values, not 30-day persisted totals.
        """

        for diagnostic in diagnostics:
            if not diagnostic.used_in_search or diagnostic.status in {
                "error",
                "timeout",
                "rate_limited",
                "forbidden",
                "skipped",
                "not_configured",
                "not_queried",
            }:
                diagnostic.matched = None
                diagnostic.matched_papers = None
                diagnostic.unique_papers = None
                continue
            record_source = SOURCE_PROVIDER_TO_RECORD_SOURCE.get(diagnostic.provider)
            if not record_source:
                diagnostic.matched = 0
                diagnostic.matched_papers = 0
                diagnostic.unique_papers = 0
                continue
            matched = sum(1 for paper in papers if record_source in paper.sources)
            unique = sum(
                1
                for paper in papers
                if len(paper.sources) == 1 and paper.sources[0] == record_source
            )
            diagnostic.matched = matched
            diagnostic.matched_papers = matched
            diagnostic.unique_papers = unique

    @staticmethod
    def _diagnostic(
        *,
        provider: str,
        label: str,
        status: str,
        duration_ms: float | None = None,
        fetched: int = 0,
        hits: int | None = None,
        message: str | None = None,
        skip_reason: str | None = None,
        api_key_configured: bool | None = None,
        configured: bool = True,
    ) -> SourceDiagnostic:
        status_labels = {
            "ok": "正常返回",
            "empty": "正常返回 0 条",
            "error": "请求失败",
            "timeout": "请求超时",
            "rate_limited": "上游限流（429）",
            "forbidden": "上游拒绝访问（403）",
            "skipped": "已跳过",
            "not_configured": "未配置",
        }
        attempts = 0 if status in {"skipped", "not_configured"} else 1
        is_error = status in {"error", "timeout", "rate_limited", "forbidden"}
        return SourceDiagnostic(
            provider=provider,
            provider_label=label,
            role="metadata_search",
            used_in_search=attempts > 0,
            enabled=True,
            configured=configured,
            status=status,
            message=message,
            fetched=fetched if attempts else 0,
            matched=None,
            hits=hits,
            duration_ms=round(duration_ms) if duration_ms is not None else None,
            attempts=attempts,
            errors=1 if is_error else 0,
            skipped_attempts=1 if attempts == 0 else 0,
            average_duration_ms=round(duration_ms, 1) if duration_ms is not None else None,
            skip_reason=skip_reason,
            api_key_configured=api_key_configured,
            candidates=fetched if attempts else 0,
            matched_papers=None,
            unique_papers=None,
            status_label=status_labels.get(status, status),
            failure_reason=message if is_error else None,
        )

    async def _search_general(
        self,
        mode: str,
        query: str,
        *,
        fetch_limit: int = FETCH_LIMIT,
    ) -> tuple[list[MetadataRecord], list[str], dict[str, int | None], list[SourceDiagnostic], list[str]]:
        fetch_limit = max(1, min(int(fetch_limit), self.candidate_cap))
        tasks: list[tuple[str, str, Any]] = []

        if mode != "orcid":
            tasks.append(
                (
                    "Crossref",
                    "crossref",
                    self.crossref.search_works(query, mode=mode, rows=min(fetch_limit, 100), offset=0),
                )
            )
        tasks.append(
            (
                "OpenAlex",
                "openalex",
                self.openalex.search_works(query, mode=mode, per_page=min(fetch_limit, 200), page=1),
            )
        )
        tasks.append(
            (
                "NCBI PubMed",
                "pubmed",
                self.pubmed.search(query, mode=mode, limit=min(fetch_limit, 100), offset=0),
            )
        )
        if self.arxiv is not None and mode in {"title", "keywords", "author"}:
            tasks.append(
                (
                    "arXiv",
                    "arxiv",
                    self.arxiv.search(query, mode=mode, limit=min(fetch_limit, 100), offset=0),
                )
            )
        if self.semantic_scholar is not None and mode in {"title", "keywords", "author"}:
            tasks.append(
                (
                    "Semantic Scholar",
                    "semantic_scholar",
                    self.semantic_scholar.search_works(
                        query, mode=mode, limit=min(fetch_limit, 100), offset=0
                    ),
                )
            )
        if self.openaire_search is not None and mode in {"title", "keywords", "author"}:
            tasks.append(
                (
                    "OpenAIRE",
                    "openaire",
                    self.openaire_search.search_works(query, mode=mode, limit=min(fetch_limit, 100), page=1),
                )
            )
        if self.europepmc is not None and mode in {"title", "keywords", "author", "pmid"}:
            tasks.append(
                (
                    "Europe PMC",
                    "europepmc",
                    self.europepmc.search_works(query, mode=mode, limit=min(fetch_limit, 100), page=1),
                )
            )
        if self.doaj is not None and mode in {"title", "keywords", "author"}:
            tasks.append(
                (
                    "DOAJ",
                    "doaj",
                    self.doaj.search_works(query, mode=mode, limit=min(fetch_limit, 100), page=1),
                )
            )

        skipped: list[SourceDiagnostic] = []
        if self.core is not None and mode in {"title", "keywords", "author"}:
            if self.core.configured:
                tasks.append(
                    (
                        "CORE",
                        "core",
                        self.core.search_works(query, mode=mode, limit=min(fetch_limit, 100), offset=0),
                    )
                )
            else:
                skipped.append(
                    self._diagnostic(
                        provider="core",
                        label="CORE",
                        status="not_configured",
                        message="CORE_API_KEY 未配置，CORE 元数据检索已跳过。",
                        skip_reason="CORE_API_KEY 未配置",
                        api_key_configured=False,
                        configured=False,
                    )
                )
        outcomes = await asyncio.gather(*(self._timed(task[2]) for task in tasks))
        records: list[MetadataRecord] = []
        warnings: list[str] = []
        diagnostics: list[SourceDiagnostic] = list(skipped)
        source_totals: dict[str, int | None] = {}
        sources_queried: list[str] = []
        successes = 0
        for (label, provider, _coro), (outcome, elapsed_ms, error) in zip(tasks, outcomes):
            sources_queried.append(label)
            if error is not None:
                warnings.append(self._source_warning(label, error))
                logger.warning("Multi-search source %s failed: %s", label, error)
                status = self._status_from_error(error)
                message = self._source_warning(label, error)
                diagnostics.append(
                    self._diagnostic(
                        provider=provider,
                        label=label,
                        status=status,
                        duration_ms=elapsed_ms,
                        message=message,
                        api_key_configured=(
                            self.core.configured if provider == "core" else None
                        ),
                        configured=provider != "core" or (self.core.configured if self.core else False),
                    )
                )
                source_totals[label] = None
                continue
            successes += 1
            if label == "OpenAlex":
                works, total = outcome  # type: ignore[misc]
                parsed = self._openalex_records(works or [], self.openalex)
            else:
                parsed, total = outcome  # type: ignore[misc]
                parsed = list(parsed or [])
            records.extend(parsed)
            source_totals[label] = int(total) if isinstance(total, int) and total >= 0 else None
            diagnostics.append(
                self._diagnostic(
                    provider=provider,
                    label=label,
                    status="ok" if parsed else "empty",
                    duration_ms=elapsed_ms,
                    fetched=len(parsed),
                    hits=source_totals[label],
                    api_key_configured=(
                        self.core.configured if provider == "core" else None
                    ),
                    configured=provider != "core" or (self.core.configured if self.core else False),
                )
            )

        if successes == 0:
            errors = [outcome for outcome in outcomes if outcome[2] is not None]
            if errors and all(isinstance(item[2], UpstreamTimeoutError) for item in errors):
                raise UpstreamTimeoutError("文献检索服务响应超时，请稍后重试。")
            raise UpstreamError("文献检索服务暂时不可用，请稍后重试。")
        return records, warnings, source_totals, diagnostics, sources_queried

    async def _search_pmid(
        self, query: str
    ) -> tuple[list[MetadataRecord], list[str], list[SourceDiagnostic], dict[str, int | None]]:
        started = time.perf_counter()
        pub_records, pub_total = await self.pubmed.search(query, mode="pmid", limit=5)
        pub_elapsed = (time.perf_counter() - started) * 1000.0
        records: list[MetadataRecord] = list(pub_records)
        warnings: list[str] = []
        diagnostics: list[SourceDiagnostic] = [
            self._diagnostic(
                provider="pubmed",
                label="NCBI PubMed",
                status="ok" if pub_records else "empty",
                duration_ms=pub_elapsed,
                fetched=len(pub_records),
                hits=pub_total,
            )
        ]
        source_totals: dict[str, int | None] = {"NCBI PubMed": pub_total}
        crossref_calls = openalex_calls = 0
        crossref_fetched = openalex_fetched = 0
        crossref_error: Exception | None = None
        openalex_error: Exception | None = None
        crossref_ms = openalex_ms = 0.0
        for pub_record in pub_records:
            doi = clean_doi(pub_record.doi)
            if not doi:
                continue
            crossref_calls += 1
            openalex_calls += 1
            t0 = time.perf_counter()
            outcomes = await asyncio.gather(
                self.crossref.fetch(doi),
                self.openalex.fetch_work(doi),
                return_exceptions=True,
            )
            elapsed = (time.perf_counter() - t0) * 1000.0
            cr_record, oa_work = outcomes
            if isinstance(cr_record, Exception):
                crossref_error = cr_record
                warnings.append(self._source_warning("Crossref", cr_record))
            elif isinstance(cr_record, MetadataRecord):
                crossref_fetched += 1
                records.append(cr_record)
            if isinstance(oa_work, Exception):
                openalex_error = oa_work
                warnings.append(self._source_warning("OpenAlex", oa_work))
            elif isinstance(oa_work, dict):
                openalex_fetched += 1
                record = self.openalex.parse_metadata(doi, oa_work)
                record.doi = doi
                records.append(record)
            crossref_ms += elapsed / 2.0
            openalex_ms += elapsed / 2.0
        if crossref_calls:
            diagnostics.append(
                self._diagnostic(
                    provider="crossref",
                    label="Crossref",
                    status=(
                        self._status_from_error(crossref_error)
                        if crossref_error is not None and crossref_fetched == 0
                        else ("ok" if crossref_fetched else "empty")
                    ),
                    duration_ms=crossref_ms,
                    fetched=crossref_fetched,
                    message=self._source_warning("Crossref", crossref_error) if crossref_error else None,
                )
            )
        if openalex_calls:
            diagnostics.append(
                self._diagnostic(
                    provider="openalex",
                    label="OpenAlex",
                    status=(
                        self._status_from_error(openalex_error)
                        if openalex_error is not None and openalex_fetched == 0
                        else ("ok" if openalex_fetched else "empty")
                    ),
                    duration_ms=openalex_ms,
                    fetched=openalex_fetched,
                    message=self._source_warning("OpenAlex", openalex_error) if openalex_error else None,
                )
            )
        return records, warnings, diagnostics, source_totals

    async def _search_arxiv(
        self, arxiv_id: str
    ) -> tuple[list[MetadataRecord], list[str], list[SourceDiagnostic], dict[str, int | None]]:
        if self.arxiv is None:
            raise UpstreamError("arXiv 检索服务暂时不可用，请稍后重试。", service="arxiv")
        started = time.perf_counter()
        try:
            record = await self.arxiv.fetch(arxiv_id)
        except PaperFindError:
            raise
        except Exception as exc:
            logger.exception("arXiv ID lookup failed")
            raise UpstreamError("arXiv 服务暂时不可用，请稍后重试。", service="arxiv") from exc
        arxiv_elapsed = (time.perf_counter() - started) * 1000.0
        if record is None:
            return [], [], [
                self._diagnostic(provider="arxiv", label="arXiv", status="empty", duration_ms=arxiv_elapsed, fetched=0, hits=0)
            ], {"arXiv": 0}

        records: list[MetadataRecord] = [record]
        warnings: list[str] = []
        diagnostics: list[SourceDiagnostic] = [
            self._diagnostic(
                provider="arxiv",
                label="arXiv",
                status="ok",
                duration_ms=arxiv_elapsed,
                fetched=1,
                hits=1,
            )
        ]
        source_totals: dict[str, int | None] = {"arXiv": 1}
        doi = clean_doi(record.doi)
        if doi:
            tasks: list[tuple[str, str, Any]] = []
            if not doi.lower().startswith("10.48550/arxiv."):
                tasks.append(("Crossref", "crossref", self.crossref.fetch(doi)))
            tasks.append(("OpenAlex", "openalex", self.openalex.fetch_work(doi)))
            t0 = time.perf_counter()
            outcomes = await asyncio.gather(*(task for _, _, task in tasks), return_exceptions=True)
            elapsed = (time.perf_counter() - t0) * 1000.0 / max(1, len(tasks))
            for (label, provider, _), outcome in zip(tasks, outcomes):
                if isinstance(outcome, Exception):
                    warnings.append(self._source_warning(label, outcome))
                    diagnostics.append(
                        self._diagnostic(
                            provider=provider,
                            label=label,
                            status=self._status_from_error(outcome),
                            duration_ms=elapsed,
                            message=self._source_warning(label, outcome),
                        )
                    )
                elif label == "Crossref" and isinstance(outcome, MetadataRecord):
                    records.append(outcome)
                    diagnostics.append(
                        self._diagnostic(provider=provider, label=label, status="ok", duration_ms=elapsed, fetched=1, hits=1)
                    )
                elif label == "OpenAlex" and isinstance(outcome, dict):
                    oa_record = self.openalex.parse_metadata(doi, outcome)
                    oa_record.doi = doi
                    records.append(oa_record)
                    diagnostics.append(
                        self._diagnostic(provider=provider, label=label, status="ok", duration_ms=elapsed, fetched=1, hits=1)
                    )
                else:
                    diagnostics.append(
                        self._diagnostic(provider=provider, label=label, status="empty", duration_ms=elapsed, fetched=0, hits=0)
                    )
        return records, warnings, diagnostics, source_totals

    async def _enrich_with_unpaywall(self, papers: list[_MergedPaper], warnings: list[str]) -> None:
        if not papers or not self.unpaywall.configured:
            return

        async def enrich(paper: _MergedPaper) -> bool:
            if not paper.doi:
                return True
            try:
                data = await self.unpaywall.fetch(paper.doi)
            except Exception as exc:
                logger.info("Unpaywall enrichment failed for %s: %s", paper.doi, exc)
                return False
            if not isinstance(data, dict):
                return True

            raw_is_oa = data.get("is_oa")
            if isinstance(raw_is_oa, bool):
                paper.is_oa = raw_is_oa
            raw_status = data.get("oa_status")
            if isinstance(raw_status, str) and raw_status.strip():
                paper.oa_status = raw_status.strip().lower()
            paper.oa_source = "Unpaywall"

            locations: list[dict[str, Any]] = []
            best = data.get("best_oa_location")
            if isinstance(best, dict):
                locations.append(best)
            raw_locations = data.get("oa_locations")
            if isinstance(raw_locations, list):
                locations.extend(item for item in raw_locations if isinstance(item, dict))

            for location in locations:
                if not paper.oa_pdf_url:
                    pdf_url = clean_http_url(location.get("url_for_pdf"))
                    if pdf_url:
                        paper.oa_pdf_url = pdf_url
                        paper.oa_pdf_source = "Unpaywall"
                if not paper.oa_url:
                    paper.oa_url = clean_http_url(location.get("url_for_landing_page")) or clean_http_url(
                        location.get("url")
                    )
                if not paper.oa_version:
                    version = location.get("version")
                    if isinstance(version, str) and version.strip():
                        paper.oa_version = version.strip()
                if not paper.oa_license:
                    license_value = location.get("license")
                    if isinstance(license_value, str) and license_value.strip():
                        paper.oa_license = license_value.strip()
            return True

        results = await asyncio.gather(*(enrich(paper) for paper in papers), return_exceptions=True)
        if any(result is False or isinstance(result, Exception) for result in results):
            warnings.append("部分论文的 Unpaywall 开放获取信息暂时不可用。")

    @staticmethod
    def _version_type(paper: _MergedPaper) -> str:
        version = paper.oa_version
        if version in {"publishedVersion", "published_pdf"}:
            return "version_of_record" if version == "publishedVersion" else "published_pdf"
        if version == "acceptedVersion":
            return "accepted_manuscript"
        if version == "submittedVersion" or paper.arxiv_id:
            return "preprint"
        return "unknown"

    @staticmethod
    def _public_fulltext(paper: _MergedPaper) -> bool:
        return bool(
            paper.pdf_verified is True
            or paper.oa_pdf_url
            or paper.oa_pdf_urls
            or paper.oa_url
            or paper.arxiv_id
            or paper.is_oa is True
        )

    @staticmethod
    def _passes_filters(
        paper: _MergedPaper,
        *,
        year_from: int | None,
        year_to: int | None,
        doc_type: str | None,
        language: str | None,
        is_oa: bool | None,
        has_public_fulltext: bool | None,
        pdf_version: str | None,
        country: str | None,
        subject: str | None,
    ) -> bool:
        if year_from is not None and (paper.year is None or paper.year < year_from):
            return False
        if year_to is not None and (paper.year is None or paper.year > year_to):
            return False
        if doc_type:
            target = normalize_document_type(doc_type)
            actual = normalize_document_type(paper.document_type) if paper.document_type else "unknown"
            if target != "unknown" and actual != target:
                return False
        if language:
            target_lang = language.strip().lower()
            actual_lang = (paper.language or "").strip().lower()
            if not actual_lang:
                return False
            aliases = {"en": {"en", "eng", "english"}, "zh": {"zh", "zho", "chi", "chinese"}}
            allowed = aliases.get(target_lang, {target_lang})
            if not any(actual_lang == item or actual_lang.startswith(item) for item in allowed):
                return False
        if is_oa is not None and paper.is_oa is not is_oa:
            return False
        if has_public_fulltext is not None and MultiSearchService._public_fulltext(paper) is not has_public_fulltext:
            return False
        if pdf_version:
            target_version = pdf_version.strip().lower()
            actual_version = MultiSearchService._version_type(paper)
            if target_version in {"version_of_record", "published"}:
                allowed = {"version_of_record", "published_pdf"}
            elif target_version in {"published_pdf", "publisher_pdf"}:
                allowed = {"published_pdf", "version_of_record"}
            elif target_version in {"accepted_manuscript", "accepted"}:
                allowed = {"accepted_manuscript"}
            elif target_version in {"preprint", "submitted"}:
                allowed = {"preprint"}
            else:
                allowed = {target_version}
            if actual_version not in allowed:
                return False
        if country:
            target_country = country.strip().upper()
            if not any(value.upper() == target_country for value in paper.countries):
                return False
        if subject:
            needle = normalize_text(subject)
            haystack = normalize_text(" ".join([*paper.subjects, *paper.keywords]))
            if not needle or needle not in haystack:
                return False
        return True

    async def _check_pdf_availability(self, papers: list[_MergedPaper], warnings: list[str]) -> None:
        if self.pdf_service is None:
            warnings.append("当前服务未启用 PDF 实时检查，无法应用 PDF 可用性筛选。")
            return

        semaphore = asyncio.Semaphore(8)

        async def check(paper: _MergedPaper) -> None:
            urls = []
            if paper.oa_pdf_url:
                urls.append(paper.oa_pdf_url)
            for url in paper.oa_pdf_urls:
                if url not in urls:
                    urls.append(url)
            if not urls:
                paper.pdf_verified = None
                paper.pdf_check_status = "unchecked"
                return
            async with semaphore:
                try:
                    result = await self.pdf_service.check_pdf(
                        urls[0],
                        expected_doi=paper.doi,
                        expected_title=paper.title,
                        license_info=paper.oa_license,
                    )
                    paper.pdf_verified = bool(result.verified)
                    paper.pdf_check_status = result.status
                except Exception as exc:  # noqa: BLE001
                    logger.info("PDF availability filter check failed for %s: %s", paper.title, exc)
                    paper.pdf_verified = False
                    paper.pdf_check_status = "unreachable"

        await asyncio.gather(*(check(paper) for paper in papers))
        if any(paper.pdf_check_status == "unreachable" for paper in papers):
            warnings.append("部分候选的 PDF 实时检查未完成或暂时不可达。")

    def _sort_papers(self, papers: list[_MergedPaper], sort: str, mode: str) -> None:
        sort_key = (sort or "relevance").strip().lower()
        if sort_key == "year":
            papers.sort(key=lambda p: (-(p.year or 0), -p.relevance, normalize_text(p.title)))
            return
        if sort_key == "cited_by":
            papers.sort(
                key=lambda p: (
                    -(p.cited_by_count if p.cited_by_count is not None else -1),
                    -p.relevance,
                    -(p.year or 0),
                )
            )
            return
        if sort_key == "free_pdf_first":
            def pdf_tier(paper: _MergedPaper) -> int:
                if paper.pdf_verified is True:
                    return 0
                if paper.oa_pdf_url or paper.oa_pdf_urls:
                    return 1
                if paper.oa_url or paper.arxiv_id:
                    return 2
                return 3

            papers.sort(
                key=lambda p: (
                    pdf_tier(p),
                    -p.relevance,
                    -(p.year or 0),
                    normalize_text(p.title),
                )
            )
            return
        if sort_key == "version_of_record_first":
            rank = {"published_pdf": 0, "version_of_record": 0, "accepted_manuscript": 1, "preprint": 2, "unknown": 3}
            papers.sort(
                key=lambda p: (
                    rank.get(self._version_type(p), 3),
                    -p.relevance,
                    -(p.year or 0),
                )
            )
            return
        if mode == "title":
            papers.sort(
                key=lambda paper: (
                    MATCH_RANK.get(paper.match_type, 2),
                    -paper.relevance,
                    -(paper.year or 0),
                    normalize_text(paper.title),
                )
            )
        else:
            papers.sort(
                key=lambda paper: (
                    -paper.relevance,
                    -(paper.year or 0),
                    normalize_text(paper.title),
                )
            )

    @staticmethod
    def _filter_capabilities() -> list[FilterCapability]:
        return [
            FilterCapability(filter_key="year", label="发表年份", applied_mode="local_filter", note="基于已抓取候选的发表年份筛选。"),
            FilterCapability(filter_key="doc_type", label="文献类型", applied_mode="local_filter", note="依据各来源的文献类型字段归一化后筛选，缺失类型不匹配具体类型。"),
            FilterCapability(filter_key="language", label="语言", applied_mode="local_filter", note="依据来源提供的语言代码筛选，缺失语言不匹配。"),
            FilterCapability(filter_key="is_oa", label="开放获取状态", applied_mode="local_filter", note="基于 OpenAlex/Unpaywall/DOAJ/Europe PMC 等来源的 OA 字段。"),
            FilterCapability(filter_key="has_public_fulltext", label="有公开全文版本", applied_mode="local_filter", note="有开放获取页面、PDF 链接、预印本或 OA 标记；不等于已验证 PDF。"),
            FilterCapability(filter_key="has_verified_pdf", label="已验证 PDF 可用", applied_mode="live_check_then_filter", note="对候选 PDF 直链执行真实 HTTP/文件头/身份检查后再筛选。"),
            FilterCapability(filter_key="pdf_version", label="PDF 版本", applied_mode="local_filter", note="按来源提供的版本字段区分正式版、作者接收稿、预印本。"),
            FilterCapability(filter_key="country", label="国别/国家代码", applied_mode="local_filter", note="目前主要来自 OpenAlex 机构 country_code，其他来源缺少国别时不匹配。"),
            FilterCapability(filter_key="subject", label="学科/主题", applied_mode="local_filter", note="基于来源主题词与关键词做包含匹配。"),
            FilterCapability(filter_key="sort", label="排序", applied_mode="local_sort", note="支持 relevance、year、cited_by、free_pdf_first、version_of_record_first；仅对当前抓取候选排序。"),
            FilterCapability(filter_key="pagination", label="分页", applied_mode="upstream_limited", note="随页码增大向各来源请求更大的候选页（上限受来源与系统候选上限限制），不是全库深度分页。"),
        ]

    @staticmethod
    def _to_item(paper: _MergedPaper) -> PaperSearchItem:
        status, status_label = _free_pdf_status(paper)
        landing = paper.oa_url or paper.landing_page_url
        if paper.pdf_verified is False and status == "likely":
            status, status_label = "none", "PDF 实时检查未通过"
        if paper.pdf_verified is True:
            status, status_label = "likely", "已验证存在可访问 PDF"
        elif status == "likely":
            state = "free_pdf"
        elif status == "landing_only":
            state = "landing_only"
        else:
            state = "no_free_fulltext"
        if paper.pdf_verified is True:
            state = "free_pdf"
        version = paper.oa_version if paper.oa_version in {"publishedVersion", "acceptedVersion", "submittedVersion"} else None
        if version is None and paper.arxiv_id:
            version = "submittedVersion"
        license_category, license_cat_label, _redistributable = normalize_license_category(paper.oa_license)
        license_status = license_status_for(
            license_category=license_category,
            license_text=paper.oa_license,
            verification_status="verified" if paper.pdf_verified is True else None,
            is_open_access=paper.is_oa,
            is_verified_pdf=paper.pdf_verified is True,
        )
        match_type = paper.match_type or "keyword"
        relevance = paper.relevance_score if paper.relevance_score is not None else paper.relevance
        version_type = MultiSearchService._version_type(paper)
        return PaperSearchItem(
            key=paper.key,
            title=paper.title or "标题暂缺",
            authors=list(paper.authors),
            journal=paper.journal,
            year=paper.year,
            doi=paper.doi,
            pmid=paper.pmid,
            arxiv_id=paper.arxiv_id,
            arxiv_url=f"https://arxiv.org/abs/{paper.arxiv_id}" if paper.arxiv_id else None,
            abstract=paper.abstract,
            first_author=paper.first_author or (paper.authors[0].name if paper.authors else None),
            corresponding_authors=list(paper.corresponding_authors),
            affiliations=list(paper.affiliations)[:10],
            subjects=list(paper.subjects)[:12],
            document_type=normalize_document_type(paper.document_type) if paper.document_type else None,
            document_type_label=document_type_label(paper.document_type) if paper.document_type else None,
            language=paper.language,
            cited_by_count=paper.cited_by_count,
            cited_by_source=paper.cited_by_source,
            match_type=match_type,
            match_label=match_type_label(match_type),
            relevance_score=round(relevance, 1),
            pdf_verified=paper.pdf_verified,
            pdf_check_status=paper.pdf_check_status,
            open_access=OpenAccessInfo(
                is_oa=paper.is_oa,
                status=paper.oa_status,
                status_label=_oa_label(paper.is_oa, paper.oa_status),
                source=paper.oa_source,
            ),
            free_pdf_status=status,
            free_pdf_label=status_label,
            pdf_url=paper.oa_pdf_url,
            pdf_source=paper.oa_pdf_source or (paper.oa_source if paper.oa_url else None),
            pdf_version=version or "unknown",
            pdf_version_label=version_label(version),
            pdf_version_type=version_type,
            license=paper.oa_license,
            license_category=license_category,
            license_category_label=license_cat_label,
            license_status=license_status,
            license_status_label=license_status_label(license_status),
            is_public_fulltext=MultiSearchService._public_fulltext(paper),
            sources=list(paper.sources),
            landing_page_url=landing,
            pubmed_url=f"https://pubmed.ncbi.nlm.nih.gov/{paper.pmid}/" if paper.pmid else None,
            result_state=state,
            result_state_label=result_state_label(state),
        )

    async def search(
        self,
        *,
        mode: str,
        query: str,
        page: int = 1,
        page_size: int = 10,
        year_from: int | None = None,
        year_to: int | None = None,
        doc_type: str | None = None,
        language: str | None = None,
        is_oa: bool | None = None,
        has_verified_pdf: bool | None = None,
        has_public_fulltext: bool | None = None,
        pdf_version: str | None = None,
        country: str | None = None,
        subject: str | None = None,
        sort: str = "relevance",
    ) -> MultiSearchResponse:
        normalized_mode = (mode or "").strip().lower()
        if normalized_mode not in SEARCH_MODES:
            raise InvalidSearchQueryError(
                "不支持的检索类型，请选择标题、关键词、作者、PMID、arXiv ID、ORCID 或 ISSN。"
            )

        page = max(1, int(page))
        page_size = max(1, min(int(page_size), MAX_PAGE_SIZE))
        raw_query, api_query, tokens = self._prepare_query(normalized_mode, query)
        effective_fetch_limit = max(MIN_METADATA_FETCH, page * page_size * 3)
        source_totals: dict[str, int | None] = {}
        diagnostics: list[SourceDiagnostic] = []
        sources_queried: list[str] = []

        if normalized_mode == "pmid":
            records, warnings, diagnostics, source_totals = await self._search_pmid(api_query)
            effective_fetch_limit = min(self.candidate_cap, effective_fetch_limit)
            sources_queried = [
                d.provider_label
                for d in diagnostics
                if d.used_in_search and d.status not in {"skipped", "not_configured", "not_queried"}
            ]
        elif normalized_mode == "arxiv":
            records, warnings, diagnostics, source_totals = await self._search_arxiv(api_query)
            effective_fetch_limit = min(self.candidate_cap, effective_fetch_limit)
            sources_queried = [
                d.provider_label
                for d in diagnostics
                if d.used_in_search and d.status not in {"skipped", "not_configured", "not_queried"}
            ]
        else:
            effective_fetch_limit = min(
                self.candidate_cap,
                max(MIN_METADATA_FETCH, page * page_size * 3),
            )
            records, warnings, source_totals, diagnostics, sources_queried = await self._search_general(
                normalized_mode,
                api_query,
                fetch_limit=effective_fetch_limit,
            )

        papers = merge_records(records)
        for paper in papers:
            paper.relevance = compute_relevance(normalized_mode, raw_query, tokens, paper)
            if normalized_mode in {"doi", "pmid", "arxiv", "orcid", "issn"}:
                paper.match_type = "exact"
            elif normalized_mode == "title":
                paper.match_type = classify_title_match(raw_query, paper.title)
            else:
                paper.match_type = "keyword"
            paper.relevance_score = paper.relevance

        if normalized_mode == "title" and tokens:
            papers = [paper for paper in papers if paper.relevance > 0]
        elif normalized_mode == "author" and tokens:
            papers = [paper for paper in papers if paper.relevance >= 90.0]
        elif normalized_mode == "orcid":
            target = api_query.lower()
            papers = [
                paper
                for paper in papers
                if any(
                    author.orcid
                    and author.orcid.lower().replace("https://orcid.org/", "").replace("http://orcid.org/", "")
                    == target
                    for author in paper.authors
                )
            ]

        filters_applied: dict[str, Any] = {
            key: value
            for key, value in {
                "year_from": year_from,
                "year_to": year_to,
                "doc_type": doc_type,
                "language": language,
                "is_oa": is_oa,
                "has_public_fulltext": has_public_fulltext,
                "has_verified_pdf": has_verified_pdf,
                "pdf_version": pdf_version,
                "country": country,
                "subject": subject,
            }.items()
            if value is not None
        }

        pre_enriched = False
        if has_public_fulltext is not None or has_verified_pdf is not None:
            await self._enrich_with_unpaywall(papers, warnings)
            pre_enriched = True

        papers = [
            paper
            for paper in papers
            if self._passes_filters(
                paper,
                year_from=year_from,
                year_to=year_to,
                doc_type=doc_type,
                language=language,
                is_oa=is_oa,
                has_public_fulltext=has_public_fulltext,
                pdf_version=pdf_version,
                country=country,
                subject=subject,
            )
        ]

        if has_verified_pdf is not None:
            await self._check_pdf_availability(papers, warnings)
            papers = [paper for paper in papers if bool(paper.pdf_verified) is bool(has_verified_pdf)]

        self._apply_source_match_stats(diagnostics, papers)
        self._sort_papers(papers, sort, normalized_mode)

        total = len(papers)
        total_pages = max(1, math.ceil(total / page_size)) if total else 1
        start = (page - 1) * page_size
        page_papers = papers[start : start + page_size]
        if not pre_enriched:
            await self._enrich_with_unpaywall(page_papers, warnings)

        response_state: str | None = None
        response_state_label: str | None = None
        if total == 0:
            response_state = "source_error" if warnings else "not_found"
            response_state_label = result_state_label(response_state)

        has_more = page < total_pages
        return MultiSearchResponse(
            mode=normalized_mode,
            query=raw_query,
            page=page,
            page_size=page_size,
            total=total,
            total_pages=total_pages,
            results=[self._to_item(paper) for paper in page_papers],
            warnings=warnings,
            result_state=response_state,
            result_state_label=response_state_label,
            candidate_limit_per_source=effective_fetch_limit,
            coverage_note=(
                f"当前结果是多个学术来源的有限候选集（本次每来源最多抓取约 {effective_fetch_limit} 条，"
                f"系统单来源候选上限 {self.candidate_cap} 条）合并去重后的候选结果；"
                "total 仅表示当前候选集中筛选后的数量，各来源上游总数见 source_totals，"
                "不代表全球学术数据库的全部命中数量。"
            ),
            sources_queried=sources_queried,
            sort=(sort or "relevance").strip().lower(),
            filters=filters_applied,
            source_totals=source_totals,
            source_diagnostics=diagnostics,
            filter_capabilities=self._filter_capabilities(),
            has_more=has_more,
            next_page=page + 1 if has_more else None,
        )