from __future__ import annotations

import re

OA_STATUS_LABELS = {
    "gold": "金色开放获取",
    "green": "绿色开放获取",
    "hybrid": "混合开放获取",
    "bronze": "青铜开放获取",
    "diamond": "钻石开放获取",
    "closed": "非开放获取",
    "unknown": "开放获取状态未知",
}

VERSION_LABELS = {
    "publishedVersion": "出版社正式版",
    "published_pdf": "出版社正式发布 PDF（Published PDF）",
    "acceptedVersion": "作者接受稿",
    "submittedVersion": "预印本",
    "unknown": "其他公开版本",
}

VERSION_ORDER = ("publishedVersion", "published_pdf", "acceptedVersion", "submittedVersion", "unknown")

VERSION_TYPE_LABELS = {
    "version_of_record": "正式出版版（Version of Record）",
    "published_pdf": "出版社正式发布 PDF（Published PDF）",
    "accepted_manuscript": "作者接收稿（Accepted Manuscript）",
    "preprint": "预印本（Preprint）",
    "unknown": "未知版本（Unknown Version）",
}

PDF_DOCUMENT_TYPE_LABELS = {
    "full_paper": "完整论文",
    "conference_abstract": "会议摘要",
    "preprint": "预印本",
    "accepted_manuscript": "作者接收稿",
    "published_version": "正式出版版本",
    "unknown": "无法确定内容类型",
}

LICENSE_STATUS_LABELS = {
    "license_confirmed": "许可证已确认",
    "open_access_status_known": "已确认公开开放，许可证信息不完整",
    "license_unknown": "许可证无法确认",
    "restricted": "存在明确访问或许可限制",
    "unknown": "其他情况无法判断",
}

_CONFERENCE_TEXT_PATTERN = re.compile(
    r"\b(?:EGU\s*\d*|general assembly|conference abstract|conference proceedings|symposium|workshop|proceedings)\b",
    re.IGNORECASE,
)


def pdf_document_type_label(document_type: str | None) -> str:
    return PDF_DOCUMENT_TYPE_LABELS.get(document_type or "unknown", PDF_DOCUMENT_TYPE_LABELS["unknown"])


def license_status_label(status: str | None) -> str:
    return LICENSE_STATUS_LABELS.get(status or "unknown", LICENSE_STATUS_LABELS["unknown"])


def classify_pdf_document_type(
    *,
    page_count: int | None,
    text: str | None,
    version_type: str | None = None,
) -> tuple[str, bool, bool]:
    """Classify content/version type without treating 1-page abstracts as full papers.

    Returns (document_type, is_full_paper, is_conference_abstract).
    """

    body = str(text or "")
    if page_count is not None and page_count <= 1:
        if _CONFERENCE_TEXT_PATTERN.search(body) or re.search(r"\babstract\b", body[:2500], re.IGNORECASE):
            return "conference_abstract", False, True
        return "unknown", False, False
    vt = (version_type or "").lower()
    if vt in {"published_pdf", "version_of_record"}:
        return "published_version", True, False
    if vt == "accepted_manuscript":
        return "accepted_manuscript", True, False
    if vt == "preprint":
        return "preprint", True, False
    if page_count is not None and page_count >= 2:
        return "full_paper", True, False
    return "unknown", False, False


def license_status_for(
    *,
    license_category: str | None,
    license_text: str | None = None,
    verification_status: str | None = None,
    is_open_access: bool | None = None,
    is_verified_pdf: bool = False,
    access_restriction: str | None = None,
) -> str:
    """Separate confirmed licenses from merely accessible open pages."""

    category = (license_category or "unknown").lower()
    raw = (license_text or "").strip()
    if category == "all_rights_reserved" or verification_status == "restricted" or (access_restriction or "").strip():
        return "restricted"
    if category not in {"", "unknown"} and (raw or category in {"cc0", "public_domain"}):
        return "license_confirmed"
    if category not in {"", "unknown"}:
        return "license_confirmed"
    if is_open_access is True or is_verified_pdf or verification_status == "verified":
        return "open_access_status_known"
    if raw or license_category:
        return "license_unknown"
    return "unknown"

VERIFICATION_STATUS_LABELS = {
    "verified": "已验证 PDF（文件有效且论文身份确认）",
    "unverified": "PDF 文件有效，但论文身份待确认（未计为已验证全文）",
    "blocked": "需要登录或访问受限",
    "invalid": "不是有效 PDF",
    "mismatch": "PDF 与目标论文不匹配",
    "unavailable": "来源失效或暂时无法访问",
    "restricted": "存在明确访问或许可限制",
    "landing_page_only": "仅来源页面，未验证 PDF",
}

HOST_TYPE_LABELS = {
    "publisher": "出版社",
    "repository": "机构库 / 预印本库",
    "unknown": "其他来源",
}

PROVIDER_LABELS = {
    "openalex": "OpenAlex",
    "openalex_content": "OpenAlex 全文存档",
    "unpaywall": "Unpaywall",
    "europepmc": "Europe PMC",
    "pmc": "PubMed Central",
    "doaj": "DOAJ",
    "core": "CORE",
    "arxiv": "arXiv",
    "biorxiv": "bioRxiv",
    "medrxiv": "medRxiv",
    "openaire": "OpenAIRE",
    "semantic_scholar": "Semantic Scholar",
    "hal": "HAL",
    "zenodo": "Zenodo",
    "figshare": "Figshare",
    "osf_preprints": "OSF Preprints",
    "openaire_graph": "OpenAIRE Graph v2",
    "repository_discovery": "机构知识库检索",
    "author_homepage": "作者公开主页",
}

CHECK_STATUS_LABELS = {
    "verified_pdf": "已验证 PDF",
    "landing_page_only": "仅来源页面",
    "not_pdf": "不是 PDF 文件",
    "blocked": "需要登录或受限",
    "restricted": "访问或再分发受限",
    "mismatch": "PDF 与目标论文不匹配",
    "invalid_pdf": "PDF 文件损坏或结构无效",
    "unreachable": "链接无法访问",
    "timeout": "检查超时",
    "unchecked": "尚未检查",
}

LICENSE_CATEGORY_LABELS = {
    "cc_by": "CC BY（允许再利用与再分发）",
    "cc_by_sa": "CC BY-SA（相同方式共享）",
    "cc_by_nc": "CC BY-NC（非商业使用）",
    "cc_by_nd": "CC BY-ND（禁止演绎）",
    "cc_by_nc_sa": "CC BY-NC-SA（非商业、相同方式共享）",
    "cc_by_nc_nd": "CC BY-NC-ND（非商业、禁止演绎）",
    "cc0": "CC0 / 公共领域",
    "open_license_other": "其他开放许可",
    "all_rights_reserved": "保留所有权利",
    "unknown": "许可信息不明确",
}


def normalize_license_category(license_text: str | None, *, access_restriction: str | None = None) -> tuple[str, str, bool]:
    """Normalize raw license text into a conservative category and redistribution flag.

    ``is_redistributable`` only reflects whether the license text itself appears to
    allow redistribution; PaperFind never treats "accessible" as redistribution permission.
    """

    raw = (license_text or "").strip().lower()
    restriction = (access_restriction or "").strip().lower()
    if not raw and not restriction:
        return "unknown", LICENSE_CATEGORY_LABELS["unknown"], False
    combined = f"{raw} {restriction}"
    if any(token in combined for token in ("all rights reserved", "保留所有权利", "subscription", "paywall")):
        return "all_rights_reserved", LICENSE_CATEGORY_LABELS["all_rights_reserved"], False
    by_nc = any(token in raw for token in ("by-nc", "by nc", "noncommercial", "non-commercial", "nc-nd", "nc-sa")) or "by-nc" in raw
    if "cc0" in raw or "public domain" in raw or "公共领域" in raw:
        return "cc0", LICENSE_CATEGORY_LABELS["cc0"], True
    if "by-nc-nd" in raw or ("by-nc" in raw and "nd" in raw):
        return "cc_by_nc_nd", LICENSE_CATEGORY_LABELS["cc_by_nc_nd"], False
    if "by-nc-sa" in raw or ("by-nc" in raw and "sa" in raw):
        return "cc_by_nc_sa", LICENSE_CATEGORY_LABELS["cc_by_nc_sa"], False
    if "by-nc" in raw or "noncommercial" in raw or "non-commercial" in raw or by_nc:
        return "cc_by_nc", LICENSE_CATEGORY_LABELS["cc_by_nc"], False
    if "by-nd" in raw or ("cc by" in raw and " nd" in f" {raw}"):
        return "cc_by_nd", LICENSE_CATEGORY_LABELS["cc_by_nd"], False
    if "by-sa" in raw or ("cc by" in raw and " sa" in f" {raw}"):
        return "cc_by_sa", LICENSE_CATEGORY_LABELS["cc_by_sa"], True
    if "by" in raw and ("creativecommons" in raw.replace(" ", "") or "cc by" in raw or "cc-by" in raw):
        return "cc_by", LICENSE_CATEGORY_LABELS["cc_by"], True
    if any(token in raw for token in ("open", "oa", "cc", "license")):
        return "open_license_other", LICENSE_CATEGORY_LABELS["open_license_other"], False
    return "unknown", LICENSE_CATEGORY_LABELS["unknown"], False


def license_category_label(category: str | None) -> str:
    return LICENSE_CATEGORY_LABELS.get(category or "unknown", LICENSE_CATEGORY_LABELS["unknown"])


RESULT_STATE_LABELS = {
    "free_pdf": "A · 已确认论文身份并找到合法免费 PDF",
    "pdf_unverified": "B · 找到 PDF 文件，论文身份待确认",
    "landing_only": "C · 已找到论文来源页面，暂未找到可验证 PDF",
    "no_free_fulltext": "D · 暂未找到合法免费全文（可能仅有付费或受限版本）",
    "not_found": "D · 未找到匹配论文",
    "source_error": "E · 数据源请求失败，暂时无法判断",
}


def oa_status_label(status: str | None) -> str:
    if not status:
        return OA_STATUS_LABELS["unknown"]
    return OA_STATUS_LABELS.get(status.lower(), f"开放获取状态：{status}")


def version_label(version: str | None) -> str:
    if not version:
        return VERSION_LABELS["unknown"]
    return VERSION_LABELS.get(version, f"版本：{version}")


def version_group(version: str | None) -> str:
    if version in {"publishedVersion", "published_pdf", "acceptedVersion", "submittedVersion"}:
        return version
    return "unknown"


def version_type_key(version: str | None, *, host_type: str | None = None, pdf_url: str | None = None) -> str:
    """Map heterogeneous version markers to the Phase 7 canonical version type."""

    if version == "published_pdf":
        return "published_pdf"
    if version == "acceptedVersion":
        return "accepted_manuscript"
    if version == "submittedVersion":
        return "preprint"
    if version == "publishedVersion":
        if (host_type or "").lower() == "publisher" and pdf_url:
            return "published_pdf"
        return "version_of_record"
    return "unknown"


def version_type_label(version_type: str | None) -> str:
    return VERSION_TYPE_LABELS.get(version_type or "unknown", VERSION_TYPE_LABELS["unknown"])


def verification_status_from_check(
    check_status: str | None,
    *,
    verified: bool = False,
    identity_status: str | None = None,
    restricted: bool = False,
) -> str:
    if identity_status == "mismatch":
        return "mismatch"
    if restricted:
        return "restricted"
    if check_status == "unverified_pdf":
        return "unverified"
    if verified:
        return "verified"
    mapping = {
        "verified_pdf": "verified",
        "unverified_pdf": "unverified",
        "landing_page_only": "unverified",
        "unchecked": "unverified",
        "blocked": "blocked",
        "not_pdf": "invalid",
        "invalid_pdf": "invalid",
        "mismatch": "mismatch",
        "restricted": "restricted",
        "unreachable": "unavailable",
        "timeout": "unavailable",
    }
    return mapping.get(check_status or "", "unverified")


def verification_status_label(status: str | None) -> str:
    return VERIFICATION_STATUS_LABELS.get(status or "unverified", VERIFICATION_STATUS_LABELS["unverified"])


def version_group_label(version: str | None) -> str:
    return VERSION_LABELS[version_group(version)]


def host_type_label(host_type: str | None) -> str:
    if not host_type:
        return HOST_TYPE_LABELS["unknown"]
    return HOST_TYPE_LABELS.get(host_type.lower(), f"来源类型：{host_type}")


def provider_label(provider: str) -> str:
    return PROVIDER_LABELS.get(provider.lower(), provider)


def result_state_label(state: str | None) -> str:
    if not state:
        return RESULT_STATE_LABELS["no_free_fulltext"]
    return RESULT_STATE_LABELS.get(state, state)


DOCUMENT_TYPE_LABELS = {
    "journal": "学术期刊",
    "conference": "会议论文",
    "thesis": "学位论文",
    "book": "图书",
    "newspaper": "报纸",
    "patent": "专利",
    "standard": "标准",
    "preprint": "预印本",
    "report": "研究报告",
    "other": "其他类型",
}

_MATCH_TYPE_LABELS = {
    "exact": "精确匹配",
    "high": "高相似度匹配",
    "keyword": "关键词相关匹配",
}


def normalize_document_type(raw: str | None) -> str:
    """Map heterogeneous Crossref/OpenAlex/PubMed type strings to a small stable set."""

    value = (raw or "").strip().lower()
    if not value:
        return "unknown"
    if any(token in value for token in ("journal", "article")) and "proceedings" not in value:
        return "journal"
    if any(token in value for token in ("proceeding", "conference", "workshop", "symposium")):
        return "conference"
    if any(token in value for token in ("dissertation", "thesis")):
        return "thesis"
    if any(token in value for token in ("book", "chapter", "monograph")):
        return "book"
    if any(token in value for token in ("newspaper", "magazine")):
        return "newspaper"
    if "patent" in value:
        return "patent"
    if "standard" in value:
        return "standard"
    if any(token in value for token in ("preprint", "posted-content", "arxiv")):
        return "preprint"
    if any(token in value for token in ("report", "techreport")):
        return "report"
    return "other"


def document_type_label(raw: str | None) -> str:
    key = normalize_document_type(raw)
    return DOCUMENT_TYPE_LABELS.get(key, "其他类型")


def match_type_label(match_type: str | None) -> str:
    return _MATCH_TYPE_LABELS.get(match_type or "", "关键词相关匹配")