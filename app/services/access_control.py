from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

ROLE_USER = "user"
ROLE_ADMIN = "admin"
ROLE_SUPER_ADMIN = "super_admin"
ROLE_ORDER = {ROLE_USER: 1, ROLE_ADMIN: 2, ROLE_SUPER_ADMIN: 3}
ROLE_LABELS = {
    ROLE_USER: "普通用户",
    ROLE_ADMIN: "管理员",
    ROLE_SUPER_ADMIN: "超级管理员",
}

PERMISSION_DEFINITIONS: dict[str, str] = {
    "library:manage": "管理自己的个人文献、收藏、分类、笔记与私人 PDF",
    "shared:view": "浏览已审核通过的共享文献库",
    "shared:upload_request": "上传私人 PDF 并提交共享审核申请",
    "shared:favorite": "收藏共享文献",
    "shared:report": "举报共享文献错误或版权问题",
    "admin:access": "访问管理后台基础能力",
    "admin:users:view": "查看用户列表",
    "admin:users:create": "直接创建普通用户",
    "admin:users:disable": "禁用或启用普通用户",
    "admin:invitations:manage": "创建、禁用、撤销邀请码并查看使用记录",
    "admin:sharing:review": "审核共享申请、撤回与举报",
    "admin:shared:manage": "暂停或恢复共享文献、处理举报",
    "admin:reports:manage": "处理共享文献举报",
    "admin:audit:view": "查看管理员操作审计日志和共享操作记录",
    "admin:stats:view": "查看基本系统统计",
    "admin:system:status": "查看完整系统运行状态",
    "admin:users:role": "设置或撤销管理员权限",
    "admin:users:delete": "删除普通用户",
    "admin:admins:manage": "管理其他管理员身份与权限边界",
    "admin:system:settings": "修改系统级设置",
}

USER_PERMISSIONS = {
    "library:manage",
    "shared:view",
    "shared:upload_request",
    "shared:favorite",
    "shared:report",
}
ADMIN_PERMISSIONS = USER_PERMISSIONS | {
    "admin:access",
    "admin:users:view",
    "admin:users:disable",
    "admin:invitations:manage",
    "admin:sharing:review",
    "admin:shared:manage",
    "admin:reports:manage",
    "admin:audit:view",
    "admin:stats:view",
}
ROLE_PERMISSIONS: dict[str, set[str]] = {
    ROLE_USER: set(USER_PERMISSIONS),
    ROLE_ADMIN: set(ADMIN_PERMISSIONS),
    ROLE_SUPER_ADMIN: set(PERMISSION_DEFINITIONS.keys()),
}

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]{3,40}$")
INVITATION_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
ALLOWED_VERSION_TYPES = {
    "publishedVersion": "出版社正式版",
    "acceptedVersion": "作者接受稿",
    "submittedVersion": "预印本",
    "preprint": "预印本",
    "other": "其他公开版本",
}


def normalize_role(role: str | None) -> str:
    value = (role or "").strip().lower()
    return value if value in ROLE_ORDER else ROLE_USER


def role_at_least(role: str, minimum: str) -> bool:
    return ROLE_ORDER.get(normalize_role(role), 1) >= ROLE_ORDER.get(normalize_role(minimum), 1)


def permissions_for_role(role: str) -> set[str]:
    return set(ROLE_PERMISSIONS.get(normalize_role(role), ROLE_PERMISSIONS[ROLE_USER]))


def normalize_username(raw: str | None) -> str:
    value = (raw or "").strip()
    if not value or not USERNAME_RE.fullmatch(value):
        raise ValueError("用户名需为 3–40 个字符，仅支持中文、英文字母、数字、下划线、点和短横线。")
    return value


def normalize_invitation_code(raw: str | None) -> str:
    value = re.sub(r"\s+", "", (raw or "").strip()).upper()
    return value


def hash_invitation_code(raw: str | None) -> str:
    return hashlib.sha256(normalize_invitation_code(raw).encode("utf-8")).hexdigest()


def generate_invitation_code() -> str:
    groups = ["".join(secrets.choice(INVITATION_ALPHABET) for _ in range(4)) for _ in range(3)]
    return "PF-" + "-".join(groups)


def mask_invitation_code(prefix: str) -> str:
    safe = (prefix or "").strip()
    if not safe:
        return "PF-••••"
    return f"{safe}••••"


def sanitize_version_type(raw: str | None) -> str:
    value = (raw or "other").strip()
    # accept common aliases without allowing arbitrary free text into storage
    aliases = {
        "published": "publishedVersion",
        "publishedversion": "publishedVersion",
        "accepted": "acceptedVersion",
        "acceptedversion": "acceptedVersion",
        "submitted": "submittedVersion",
        "submittedversion": "submittedVersion",
        "preprint": "preprint",
        "other": "other",
    }
    normalized = aliases.get(value.lower(), "other")
    return normalized


def version_label(version_type: str | None) -> str:
    return ALLOWED_VERSION_TYPES.get(version_type or "other", "其他公开版本")


def user_public(user: dict[str, Any] | None, *, include_permissions: bool = False) -> dict[str, Any] | None:
    if user is None:
        return None
    data = {k: v for k, v in user.items() if k != "password_hash"}
    if not include_permissions:
        data.pop("permissions", None)
    return data