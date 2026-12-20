from __future__ import annotations

from app.schemas import AccessField, AccessOptions
from app.services.doi import doi_url

ABLESCI_HOME = "https://www.ablesci.com/"


def build_access_options(*, doi: str, title: str | None, authors: list[str], journal: str | None, year: int | None, publisher_url: str | None) -> AccessOptions:
    """Build a copy-ready help request without scraping or touching AbleSci."""

    safe_title = (title or "标题暂缺").strip()
    safe_authors = "、".join(name for name in authors if name) or "作者暂缺"
    safe_journal = (journal or "期刊暂缺").strip()
    safe_year = str(year) if year else "年份暂缺"
    safe_url = publisher_url or doi_url(doi)

    fields = [
        AccessField(label="标题", value=safe_title),
        AccessField(label="作者", value=safe_authors),
        AccessField(label="期刊", value=safe_journal),
        AccessField(label="年份", value=safe_year),
        AccessField(label="DOI", value=doi),
        AccessField(label="出版商链接", value=safe_url),
    ]
    lines = ["【文献求助】"]
    lines.extend(f"{item.label}：{item.value}" for item in fields)
    lines.append("求助说明：我在 PaperFind 未找到可直接访问的合法免费 PDF，希望获取该论文的公开版本或正规全文。")

    return AccessOptions(
        provider="科研通",
        entry_url=ABLESCI_HOME,
        entry_label="前往科研通官网发布求助",
        help_text="\n".join(lines),
        fields=fields,
    )