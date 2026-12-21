from __future__ import annotations

from typing import Any


class PaperFindError(Exception):
    """Base class for errors that can be shown safely to the user."""

    code = "internal_error"
    status_code = 500
    default_message = "服务暂时不可用，请稍后重试。"

    def __init__(
        self,
        message: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: Any = None,
    ) -> None:
        self.message = message or self.default_message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details
        super().__init__(self.message)


class InvalidDOIError(PaperFindError):
    code = "invalid_doi"
    status_code = 400
    default_message = "DOI 格式不正确，请检查后重试。"


class DOINotFoundError(PaperFindError):
    code = "doi_not_found"
    status_code = 404
    default_message = "没有查询到该 DOI 对应的论文，请检查 DOI 是否完整、正确。"


class AuthorNotFoundError(PaperFindError):
    code = "author_not_found"
    status_code = 404
    default_message = "未查询到对应的作者记录，请检查 OpenAlex ID 或 ORCID 是否正确。"


class InvalidSearchQueryError(PaperFindError):
    code = "invalid_search_query"
    status_code = 400
    default_message = "检索内容格式不正确，请检查后重试。"


class RateLimitExceededError(PaperFindError):
    code = "rate_limited"
    status_code = 429
    default_message = "请求过于频繁，请稍后再试。"

    def __init__(self, message: str | None = None, *, retry_after: int = 60) -> None:
        self.retry_after = max(1, int(retry_after))
        super().__init__(message or self.default_message)


class UpstreamError(PaperFindError):
    code = "upstream_unavailable"
    status_code = 502
    default_message = "外部文献服务暂时不可用，请稍后重试。"

    def __init__(self, message: str | None = None, *, service: str | None = None) -> None:
        self.service = service
        super().__init__(message or self.default_message)


class UpstreamTimeoutError(UpstreamError):
    code = "upstream_timeout"
    status_code = 504
    default_message = "外部文献服务响应超时，请稍后重试。"


class PDFTokenError(PaperFindError):
    code = "invalid_pdf_token"
    status_code = 400
    default_message = "PDF 访问链接无效或已过期，请重新检索。"


class PDFUnavailableError(PaperFindError):
    code = "pdf_unavailable"
    status_code = 502
    default_message = "该 PDF 链接当前无法访问，请稍后重试或重新检索。"


class AuthenticationError(PaperFindError):
    code = "not_authenticated"
    status_code = 401
    default_message = "请先登录后再访问个人文献数据。"


class InvalidCredentialsError(PaperFindError):
    code = "invalid_credentials"
    status_code = 401
    default_message = "邮箱或密码不正确。"


class EmailAlreadyExistsError(PaperFindError):
    code = "email_exists"
    status_code = 409
    default_message = "该邮箱已注册，请直接登录。"


class DatabaseUnavailableError(PaperFindError):
    code = "database_unavailable"
    status_code = 503
    default_message = "数据库暂时不可用，请稍后重试。"


class ResourceNotFoundError(PaperFindError):
    code = "not_found"
    status_code = 404
    default_message = "未找到对应记录，或无权访问该记录。"


class PermissionDeniedError(PaperFindError):
    code = "forbidden"
    status_code = 403
    default_message = "当前账户没有执行该操作的权限。"


class InvalidInvitationError(PaperFindError):
    code = "invalid_invitation"
    status_code = 400
    default_message = "邀请码无效、已过期或已失效。"


class FileTokenError(PaperFindError):
    code = "invalid_file_token"
    status_code = 403
    default_message = "文件访问链接无效或已过期，请重新获取。"


class PayloadTooLargeError(PaperFindError):
    code = "payload_too_large"
    status_code = 413
    default_message = "上传文件超过大小限制。"


class UnsupportedFileError(PaperFindError):
    code = "unsupported_file"
    status_code = 400
    default_message = "文件格式不符合要求。"


class ConflictError(PaperFindError):
    code = "conflict"
    status_code = 409
    default_message = "数据已存在或与现有记录冲突。"


class FulltextNotReadyError(PaperFindError):
    code = "fulltext_not_ready"
    status_code = 409
    default_message = "该论文尚未完成全文提取与结构化解析，请先执行全文提取。"


class AIRequestError(PaperFindError):
    code = "ai_request_failed"
    status_code = 502
    default_message = "AI 分析暂时不可用，请稍后重试或使用抽取式结果。"