from __future__ import annotations

import re
from urllib.parse import unquote

from app.errors import InvalidDOIError

_PREFIX_RE = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", re.IGNORECASE)
_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$", re.IGNORECASE)


def normalize_doi(raw: str) -> str:
    """Return a clean DOI such as ``10.1016/j.ins.2021.06.071``.

    Accepts bare DOIs, ``doi:`` prefixed strings and doi.org links.
    Raises ``InvalidDOIError`` with a user-friendly Chinese message otherwise.
    """

    if not isinstance(raw, str):
        raise InvalidDOIError("请输入 DOI，例如 10.1016/j.ins.2021.06.071。")

    text = raw.strip()
    if not text:
        raise InvalidDOIError("请输入 DOI，例如 10.1016/j.ins.2021.06.071。")

    if len(text) > 300:
        raise InvalidDOIError("输入内容过长，看起来不像一个 DOI。")

    text = text.strip("<>").strip()
    text = _PREFIX_RE.sub("", text).strip()
    text = text.rstrip(".,;)")
    if "%" in text:
        text = unquote(text)
    text = text.strip()

    if not _DOI_RE.fullmatch(text) or any(ch.isspace() for ch in text):
        raise InvalidDOIError(
            "DOI 格式不正确。正确示例：10.1016/j.ins.2021.06.071，"
            "也可以粘贴 https://doi.org/10.1016/j.ins.2021.06.071。"
        )

    return text


def doi_url(doi: str) -> str:
    return f"https://doi.org/{doi}"