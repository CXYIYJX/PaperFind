from __future__ import annotations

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
    "acceptedVersion": "作者接受稿",
    "submittedVersion": "预印本",
    "unknown": "其他公开版本",
}

VERSION_ORDER = ("publishedVersion", "acceptedVersion", "submittedVersion", "unknown")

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
}

CHECK_STATUS_LABELS = {
    "verified_pdf": "已验证 PDF",
    "landing_page_only": "仅来源页面",
    "not_pdf": "不是 PDF 文件",
    "blocked": "需要登录或受限",
    "unreachable": "链接无法访问",
    "timeout": "检查超时",
    "unchecked": "尚未检查",
}

RESULT_STATE_LABELS = {
    "free_pdf": "A · 已找到免费 PDF",
    "landing_only": "B · 找到免费全文页面，暂未验证 PDF",
    "no_free_fulltext": "C · 有论文信息，暂未找到免费全文",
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
    if version in {"publishedVersion", "acceptedVersion", "submittedVersion"}:
        return version
    return "unknown"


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