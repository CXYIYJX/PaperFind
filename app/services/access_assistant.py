from __future__ import annotations

from app.schemas import AccessChannel, AccessField, AccessOptions
from app.services.doi import doi_url

ABLESCI_HOME = "https://www.ablesci.com/"
OFFICIAL_CHANNELS = (
    ("所在高校图书馆 · 馆际互借 / 文献传递", "https://www.calis.edu.cn/", "联系本校图书馆参考咨询或馆际互借部门，提交论文信息申请文献传递。", "各校图书馆政策不同，可能收取少量费用，PaperFind 不承诺免费获取，也不代替用户发送申请。"),
    ("CALIS 中国高等教育文献保障系统", "https://www.calis.edu.cn/", "通过高校成员馆的 CALIS 馆际互借/文献传递服务提交申请。", "需通过所在高校图书馆或成员馆办理，以官方页面说明为准。"),
    ("BALIS 北京地区高校图书馆文献资源保障体系", "https://www.balis.edu.cn/", "北京地区高校用户可通过成员馆文献传递服务申请。", "适用范围与费用以 BALIS 官方页面为准。"),
    ("NSTL 国家科技图书文献中心", "https://www.nstl.gov.cn/", "注册后可按篇检索并申请文献传递服务。", "国家正规文献服务机构，通常按篇收费，不承诺免费。"),
)


def build_access_options(
    *,
    doi: str,
    title: str | None,
    authors: list[str],
    journal: str | None,
    year: int | None,
    publisher_url: str | None,
    pages: str | None = None,
    volume: str | None = None,
    issue: str | None = None,
    has_verified_pdf: bool = False,
) -> AccessOptions:
    """Build copy-ready acquisition guidance without scraping or touching AbleSci."""

    safe_title = (title or "标题暂缺").strip()
    author_list = [name for name in authors if name]
    safe_authors = "、".join(author_list) or "作者暂缺"
    safe_journal = (journal or "期刊暂缺").strip()
    safe_year = str(year) if year else "年份暂缺"
    safe_url = publisher_url or doi_url(doi)
    safe_pages = (pages or "未提供").strip()
    safe_volume = (volume or "未提供").strip()
    safe_issue = (issue or "未提供").strip()
    leading_author = author_list[0] if author_list else "作者"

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
    if safe_pages != "未提供" or safe_volume != "未提供" or safe_issue != "未提供":
        lines.append(f"卷/期/页码：{safe_volume} / {safe_issue} / {safe_pages}")
    lines.append("求助说明：我在 PaperFind 未找到可直接访问的合法免费 PDF，希望获取该论文的公开版本或正规全文。")

    email_subject = f"Request for a shareable copy of your paper: {safe_title[:160]}"
    email_body = (
        f"Dear {leading_author} and co-authors,\n\n"
        "I hope this message finds you well.\n\n"
        f"I am writing to kindly ask whether you would be able to share a copy of your paper titled \"{safe_title}\" "
        f"(DOI: {doi}), published in {safe_journal} ({safe_year}), for my academic research and reading use.\n\n"
        "If you have an author-accepted manuscript, preprint, or another version you are permitted to share, "
        "I would be very grateful to receive it. Please do not send any version that you are not permitted to share.\n\n"
        "I will use the paper solely for non-commercial scholarly research, will not redistribute it, and will cite "
        "the published version properly. Thank you very much for your time and consideration.\n\n"
        "Best regards,\n"
        "[Your name]\n"
        "[Your affiliation / university]\n"
        "[Your email]\n"
    )
    library_request_text = (
        "【图书馆文献传递申请资料】\n"
        f"论文标题：{safe_title}\n"
        f"作者：{safe_authors}\n"
        f"期刊：{safe_journal}\n"
        f"年份：{safe_year}\n"
        f"卷/期/页码：{safe_volume} / {safe_issue} / {safe_pages}\n"
        f"DOI：{doi}\n"
        f"出版商页面：{safe_url}\n"
        "申请用途：个人学术研究与学习；如需费用请先告知。\n"
    )
    channels = [
        AccessChannel(
            name=name,
            url=url,
            description=description,
            note=note,
            official=True,
        )
        for name, url, description, note in OFFICIAL_CHANNELS
    ]
    if has_verified_pdf:
        publisher_note = "当前已找到经过验证的合法免费全文；如仍访问出版社页面，请注意是否需要订阅或付费。"
    else:
        publisher_note = "始终保留出版社官方原文页面；若该页面需要订阅或付费，PaperFind 不会绕过访问控制，也不会伪造免费下载链接。"

    return AccessOptions(
        provider="科研通",
        entry_url=ABLESCI_HOME,
        entry_label="前往科研通官网发布求助",
        help_text="\n".join(lines),
        fields=fields,
        author_email_subject=email_subject,
        author_email_body=email_body,
        library_request_text=library_request_text,
        channels=channels,
        publisher_note=publisher_note,
    )