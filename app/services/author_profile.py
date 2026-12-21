from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import quote

from app.services.cache import TTLCache
from app.services.clock import utc_now_iso
from app.services.fulltext.matching import normalize_doi
from app.services.http_client import HttpClient
from app.services.urls import clean_http_url

logger = logging.getLogger(__name__)


class AuthorProfileDiscovery:
    """Discover verifiable author public profiles via OpenAlex and ORCID official APIs.

    It never crawls arbitrary personal websites; homepage URLs are taken from
    ORCID researcher-urls (public record) so the source is traceable.
    """

    def __init__(self, http: HttpClient, *, mailto: str | None = None, cache_ttl_seconds: int = 24 * 3600, max_authors: int = 4) -> None:
        self.http = http
        self.mailto = mailto
        self.max_authors = max(1, int(max_authors))
        self._cache = TTLCache(ttl_seconds=cache_ttl_seconds, max_items=512)

    async def _fetch_openalex_author(self, author_id: str) -> dict[str, Any] | None:
        short_id = author_id.rstrip("/").rsplit("/", 1)[-1]
        if not short_id:
            return None
        params = {}
        if self.mailto:
            params["mailto"] = self.mailto
        try:
            response = await self.http.get(f"https://api.openalex.org/authors/{quote(short_id, safe='')}", params=params or None, headers={"Accept": "application/json"})
        except Exception as exc:  # noqa: BLE001
            logger.info("OpenAlex author lookup failed: %s", type(exc).__name__)
            return None
        if response.status_code != 200:
            return None
        try:
            payload = response.json()
            return payload if isinstance(payload, dict) else None
        except ValueError:
            return None

    async def _fetch_orcid_record(self, orcid: str) -> dict[str, Any] | None:
        try:
            response = await self.http.get(
                f"https://pub.orcid.org/v3.0/{quote(orcid, safe='')}/record",
                headers={"Accept": "application/json"},
            )
        except Exception as exc:  # noqa: BLE001
            logger.info("ORCID lookup failed: %s", type(exc).__name__)
            return None
        if response.status_code != 200:
            return None
        try:
            payload = response.json()
            return payload if isinstance(payload, dict) else None
        except ValueError:
            return None

    @staticmethod
    def _orcid_homepages(record: dict[str, Any]) -> list[str]:
        urls: list[str] = []
        person = record.get("person") if isinstance(record.get("person"), dict) else {}
        researcher_urls = person.get("researcher-urls") if isinstance(person.get("researcher-urls"), dict) else {}
        items = researcher_urls.get("researcher-url")
        if isinstance(items, dict):
            items = [items]
        social_hosts = ("twitter.com", "x.com", "facebook.com", "linkedin.com", "instagram.com", "youtube.com", "weibo.com", "github.com")
        if isinstance(items, list):
            for item in items:
                if not isinstance(item, dict):
                    continue
                url_obj = item.get("url") if isinstance(item.get("url"), dict) else {}
                cleaned = clean_http_url(url_obj.get("value"))
                if not cleaned:
                    continue
                host = (cleaned.split("/")[2] if "//" in cleaned and len(cleaned.split("/")) > 2 else "").lower()
                if any(host == s or host.endswith("." + s) for s in social_hosts):
                    continue
                if cleaned not in urls:
                    urls.append(cleaned)
        return urls[:3]

    @staticmethod
    def _seed_authors(openalex_work: dict[str, Any] | None, authors: list[Any] | None) -> list[dict[str, Any]]:
        seeds: list[dict[str, Any]] = []
        seen: set[str] = set()
        if isinstance(openalex_work, dict):
            for authorship in (openalex_work.get("authorships") or []):
                if not isinstance(authorship, dict):
                    continue
                author = authorship.get("author") if isinstance(authorship.get("author"), dict) else {}
                name = str(author.get("display_name") or "").strip()
                openalex_id = str(author.get("id") or "").strip() or None
                orcid_raw = author.get("orcid")
                orcid = str(orcid_raw).rstrip("/").rsplit("/", 1)[-1] if isinstance(orcid_raw, str) and orcid_raw.strip() else None
                institutions = authorship.get("institutions") if isinstance(authorship.get("institutions"), list) else []
                institution = next(
                    (str(i.get("display_name")).strip() for i in institutions if isinstance(i, dict) and i.get("display_name")),
                    None,
                )
                if not name:
                    continue
                key = openalex_id or orcid or name.lower()
                if key in seen:
                    continue
                seen.add(key)
                seeds.append(
                    {
                        "author_name": name,
                        "author_key": key,
                        "openalex_id": openalex_id,
                        "orcid": orcid,
                        "institution": institution,
                    }
                )
        if not seeds and authors:
            for item in authors:
                name = getattr(item, "name", None) if not isinstance(item, dict) else item.get("name")
                if not name:
                    continue
                openalex_id = getattr(item, "openalex_id", None) if not isinstance(item, dict) else item.get("openalex_id")
                orcid_raw = getattr(item, "orcid", None) if not isinstance(item, dict) else item.get("orcid")
                orcid = str(orcid_raw).rstrip("/").rsplit("/", 1)[-1] if isinstance(orcid_raw, str) and orcid_raw.strip() else None
                institution = getattr(item, "affiliation", None) if not isinstance(item, dict) else item.get("affiliation")
                if not openalex_id and not orcid:
                    continue
                seeds.append(
                    {
                        "author_name": str(name),
                        "author_key": openalex_id or orcid or str(name).lower(),
                        "openalex_id": openalex_id,
                        "orcid": orcid,
                        "institution": institution,
                    }
                )
        return seeds

    async def discover(
        self,
        *,
        doi: str,
        openalex_work: dict[str, Any] | None,
        authors: list[Any] | None,
    ) -> list[dict[str, Any]]:
        normalized_doi = normalize_doi(doi) or doi
        seeds = self._seed_authors(openalex_work, authors)[: self.max_authors]
        cache_key = "author_profiles:" + normalized_doi + ":" + ",".join(str(s.get("author_key")) for s in seeds)
        cached = self._cache.get(cache_key)
        if isinstance(cached, list):
            return cached
        results: list[dict[str, Any]] = []
        for seed in seeds:
            profile: dict[str, Any] = {
                "author_key": seed["author_key"],
                "author_name": seed["author_name"],
                "openalex_id": seed.get("openalex_id"),
                "orcid": seed.get("orcid"),
                "institution": seed.get("institution"),
                "profile_url": None,
                "homepage_url": None,
                "source_name": "OpenAlex",
                "verified": False,
                "contact_note": None,
                "last_checked_at": utc_now_iso(),
            }
            oa_id = seed.get("openalex_id")
            if oa_id:
                short_id = oa_id.rstrip("/").rsplit("/", 1)[-1]
                profile["profile_url"] = f"https://openalex.org/authors/{short_id}"
                detail = await self._fetch_openalex_author(oa_id)
                if detail:
                    profile["verified"] = True
                    profile["author_name"] = str(detail.get("display_name") or profile["author_name"])
                    if detail.get("orcid"):
                        profile["orcid"] = str(detail["orcid"]).rstrip("/").rsplit("/", 1)[-1]
                    institutions = detail.get("last_known_institutions") if isinstance(detail.get("last_known_institutions"), list) else []
                    if institutions and isinstance(institutions[0], dict) and institutions[0].get("display_name"):
                        profile["institution"] = str(institutions[0]["display_name"])
                    profile["contact_note"] = "OpenAlex 官方作者记录；如无公开主页可通过论文通讯作者邮箱联系。"
            orcid = profile.get("orcid")
            if orcid:
                orcid_record = await self._fetch_orcid_record(orcid)
                if orcid_record:
                    homepages = self._orcid_homepages(orcid_record)
                    profile["homepage_url"] = homepages[0] if homepages else None
                    profile["profile_url"] = profile.get("profile_url") or f"https://orcid.org/{orcid}"
                    profile["verified"] = True
                    if not profile.get("contact_note"):
                        profile["contact_note"] = "ORCID 公共记录；主页来自作者公开登记的 researcher-urls。"
                    if len(homepages) > 1:
                        profile["additional_homepages"] = homepages[1:]
                else:
                    profile["profile_url"] = profile.get("profile_url") or f"https://orcid.org/{orcid}"
                    profile["contact_note"] = profile.get("contact_note") or f"ORCID 公共主页：https://orcid.org/{orcid}（未能读取详细公开记录）。"
            if profile.get("profile_url") or profile.get("homepage_url"):
                results.append(profile)
            if len(results) >= self.max_authors:
                break
        self._cache.set(cache_key, results)
        return results