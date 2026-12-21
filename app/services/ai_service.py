from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.errors import FulltextNotReadyError, InvalidSearchQueryError, ResourceNotFoundError
from app.services.fulltext_search import build_snippet, tokenize_fulltext_query
from app.services.phase5_store import Phase5Store

logger = logging.getLogger(__name__)

SUMMARY_FIELD_ORDER = [
    ("research_background", "研究背景"),
    ("research_question", "研究问题"),
    ("methods", "研究方法"),
    ("experimental_design", "实验设计"),
    ("datasets", "数据集"),
    ("results", "实验结果"),
    ("discussion", "讨论"),
    ("conclusion", "研究结论"),
    ("limitations", "局限性"),
    ("future_work", "未来研究方向"),
]

COMPARE_DIMENSIONS = [
    ("research_question", "研究问题"),
    ("research_background", "研究背景"),
    ("methods", "研究方法"),
    ("experimental_design", "实验设计"),
    ("datasets", "数据集"),
    ("results", "主要结果"),
    ("limitations", "局限性"),
    ("conclusion", "研究结论"),
    ("future_work", "未来方向"),
]


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean_inline(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。！？])\s+|\n+", text or "")
    return [_clean_inline(p) for p in parts if len(_clean_inline(p)) >= 16]


def _parse_json_block(text: str) -> Any | None:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    try:
        return json.loads(raw)
    except Exception:
        match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", raw)
        if match:
            try:
                return json.loads(match.group(1))
            except Exception:
                return None
    return None


class AIService:
    """Grounded academic analysis over real extracted PDF text.

    If ``AI_API_KEY`` is configured an OpenAI-compatible Chat Completions endpoint
    is called with only retrieved paper passages. Without a key (or when the model
    request fails) the service returns a traceable extractive result built from the
    real structured extraction, with page numbers and source passages. It never
    generates summary content from a paper title alone.
    """

    def __init__(self, settings: Settings, store: Phase5Store, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.store = store
        self._transport = transport

    # ------------------------------------------------------------------
    # LLM transport
    # ------------------------------------------------------------------
    async def _call_llm(self, system_prompt: str, user_prompt: str) -> tuple[str | None, str | None]:
        if not self.settings.ai_configured:
            return None, "未配置 AI 模型（AI_API_KEY），使用可追溯抽取式结果。"
        url = f"{self.settings.ai_base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": self.settings.ai_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.1,
            "max_tokens": self.settings.ai_max_output_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.settings.ai_api_key}",
            "Content-Type": "application/json",
        }
        try:
            client_kwargs: dict[str, Any] = {"timeout": self.settings.ai_timeout_seconds}
            if self._transport is not None:
                client_kwargs["transport"] = self._transport
            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
            content = data["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("empty completion")
            return content.strip(), None
        except Exception as exc:  # noqa: BLE001
            logger.warning("AI model request failed: %s", type(exc).__name__)
            return None, f"AI 模型调用失败（{type(exc).__name__}），已降级为可追溯抽取式结果。"

    # ------------------------------------------------------------------
    # Context helpers
    # ------------------------------------------------------------------
    async def _load_ready_bundle(self, paper_id: int) -> dict[str, Any]:
        bundle = await run_in_threadpool(self.store.get_fulltext_bundle_sync, paper_id, ready_only=True, include_chunks=True)
        if not bundle.get("exists"):
            raise ResourceNotFoundError("论文不存在。")
        fulltext = bundle.get("fulltext")
        if not fulltext:
            latest = await run_in_threadpool(self.store.latest_fulltext_sync, paper_id, ready_only=False)
            detail = None
            if latest:
                detail = f"当前全文状态：{latest.get('status')}；{latest.get('error_message') or ''}"
            raise FulltextNotReadyError(
                "该论文尚未成功提取全文，无法生成基于原文的 AI 分析。请先执行全文提取并等待完成。"
                + (f"（{detail}）" if detail else "")
            )
        return bundle

    async def _load_chunks(self, paper_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
        result: dict[int, list[dict[str, Any]]] = {}
        for pid in paper_ids:
            result[pid] = await run_in_threadpool(self.store.get_chunks_sync, pid, limit=500)
        return result

    def _context_from_chunks(self, paper_chunks: list[tuple[dict[str, Any], list[dict[str, Any]]]], limit_chars: int) -> tuple[str, list[dict[str, Any]]]:
        """Build page-marked LLM context; returns (context_text, source_passages)."""
        context_parts: list[str] = []
        passages: list[dict[str, Any]] = []
        used = 0
        for paper, chunks in paper_chunks:
            context_parts.append(f"### 论文：{paper['title']}（DOI: {paper.get('doi') or '无'}）")
            for chunk in chunks:
                page_label = f"第{chunk['page_start']}页" if chunk["page_start"] == chunk["page_end"] else f"第{chunk['page_start']}-{chunk['page_end']}页"
                piece = _clean_inline(chunk["text"])[:1500]
                if not piece:
                    continue
                entry = f"[{page_label} | {chunk.get('section_name') or '正文'}] {piece}"
                if used + len(entry) > limit_chars:
                    if passages:
                        return "\n".join(context_parts), passages
                    piece = piece[: max(200, limit_chars - used)]
                    entry = f"[{page_label} | {chunk.get('section_name') or '正文'}] {piece}"
                context_parts.append(entry)
                passages.append(
                    {
                        "paper_id": paper["id"],
                        "title": paper["title"],
                        "page": chunk["page_start"],
                        "page_end": chunk["page_end"],
                        "section_name": chunk.get("section_name"),
                        "quote": piece[:420],
                    }
                )
                used += len(entry)
                if used >= limit_chars:
                    return "\n".join(context_parts), passages
        return "\n".join(context_parts), passages

    # ------------------------------------------------------------------
    # Extractive structured summary
    # ------------------------------------------------------------------
    def _extractive_fields(self, bundle: dict[str, Any]) -> dict[str, Any]:
        structured = (bundle.get("fulltext") or {}).get("structured") or {}
        sections = bundle.get("sections") or []
        fields: dict[str, Any] = {}
        sec_by_type: dict[str, list[dict[str, Any]]] = {}
        for sec in sections:
            sec_by_type.setdefault(sec.get("section_type") or "other", []).append(sec)

        def fallback_from_sections(types: tuple[str, ...], limit: int = 3) -> tuple[str, list[int], float, str]:
            texts: list[str] = []
            pages: list[int] = []
            sec_name = ""
            for sec in sections:
                if (sec.get("section_type") or "") in types:
                    if not sec_name:
                        sec_name = sec.get("section_name") or ""
                    for sentence in _sentences(sec.get("section_text") or ""):
                        if sentence not in texts:
                            texts.append(sentence)
                        if sec.get("start_page") not in pages:
                            pages.append(int(sec.get("start_page") or 1))
                        if len(texts) >= limit:
                            break
                if len(texts) >= limit:
                    break
            if texts:
                return " ".join(texts)[:1800], sorted(pages)[:6], 0.55, sec_name
            return "未识别", [], 0.0, ""

        for key, _label in SUMMARY_FIELD_ORDER:
            raw = structured.get(key) if isinstance(structured, dict) else None
            if isinstance(raw, dict) and raw.get("status") == "extracted" and raw.get("value") not in (None, "", "未识别"):
                fields[key] = {
                    "status": "extracted",
                    "value": str(raw.get("value")),
                    "pages": [int(p) for p in (raw.get("pages") or []) if isinstance(p, int) or str(p).isdigit()][:8],
                    "confidence": float(raw.get("confidence") or 0.0),
                    "section": raw.get("section") or "",
                }
                continue
            type_map = {
                "research_background": ("introduction", "background"),
                "research_question": ("abstract", "introduction", "background"),
                "methods": ("methods", "body"),
                "experimental_design": ("experiments", "methods"),
                "datasets": ("methods", "experiments", "body"),
                "results": ("results", "conclusion"),
                "discussion": ("discussion", "conclusion"),
                "conclusion": ("conclusion",),
                "limitations": ("limitations", "discussion"),
                "future_work": ("future_work", "conclusion"),
            }
            if key in type_map and sections:
                value, pages, conf, sec_name = fallback_from_sections(type_map[key])
                fields[key] = {"status": "extracted" if value != "未识别" else "not_identified", "value": value, "pages": pages, "confidence": conf, "section": sec_name}
            else:
                fields[key] = {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": ""}
        # abstract/keywords from structured extraction
        for key in ("abstract", "keywords"):
            raw = structured.get(key) if isinstance(structured, dict) else None
            if isinstance(raw, dict) and raw.get("status") == "extracted" and raw.get("value") not in (None, "", "未识别"):
                fields[key] = {
                    "status": "extracted", "value": str(raw.get("value")),
                    "pages": [int(p) for p in (raw.get("pages") or []) if str(p).isdigit()][:8],
                    "confidence": float(raw.get("confidence") or 0.0), "section": raw.get("section") or "",
                }
            else:
                value, pages, conf, sec_name = fallback_from_sections(("abstract", "front_matter"), limit=4)
                fields[key] = {"status": "extracted" if value != "未识别" else "not_identified", "value": value, "pages": pages, "confidence": conf, "section": sec_name}
        return fields

    def _build_citations(self, fields: dict[str, Any], bundle: dict[str, Any]) -> list[dict[str, Any]]:
        paper = bundle.get("paper") or {}
        sections = bundle.get("sections") or []
        citations: list[dict[str, Any]] = []
        seen: set[tuple[int, str]] = set()
        for key, label in SUMMARY_FIELD_ORDER + [("abstract", "摘要"), ("keywords", "关键词")]:
            field = fields.get(key) or {}
            if field.get("status") != "extracted":
                continue
            pages = field.get("pages") or []
            if not pages:
                continue
            page = int(pages[0])
            quote = (field.get("value") or "")[:260]
            fingerprint = (page, quote[:60])
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            section_name = field.get("section") or ""
            if not section_name:
                for sec in sections:
                    if int(sec.get("start_page") or 0) <= page <= int(sec.get("end_page") or 0):
                        section_name = sec.get("section_name") or ""
                        break
            citations.append(
                {
                    "paper_id": paper.get("id"),
                    "paper_title": paper.get("title"),
                    "page": page,
                    "pages": [int(p) for p in pages],
                    "field": label,
                    "section_name": section_name or "正文",
                    "quote": quote,
                    "reader_url": f"/reader/{paper.get('id')}?page={page}",
                }
            )
        citations.sort(key=lambda c: (c["page"], c["field"]))
        return citations[:18]

    def _build_extractive_summary(self, bundle: dict[str, Any], *, fallback_reason: str | None = None) -> dict[str, Any]:
        paper = bundle.get("paper") or {}
        fulltext = bundle.get("fulltext") or {}
        fields = self._extractive_fields(bundle)
        abstract_sentences = _sentences(fields["abstract"]["value"]) if fields["abstract"]["status"] == "extracted" else []
        one_sentence = ""
        one_pages: list[int] = []
        if abstract_sentences:
            one_sentence = abstract_sentences[0]
            one_pages = fields["abstract"]["pages"][:2]
        elif fields["conclusion"]["status"] == "extracted":
            sentences = _sentences(fields["conclusion"]["value"])
            one_sentence = sentences[0] if sentences else fields["conclusion"]["value"]
            one_pages = fields["conclusion"]["pages"][:2]
        elif fields["results"]["status"] == "extracted":
            sentences = _sentences(fields["results"]["value"])
            one_sentence = sentences[0] if sentences else fields["results"]["value"]
            one_pages = fields["results"]["pages"][:2]
        key_points: list[dict[str, Any]] = []
        for key, label in [("results", "主要结果"), ("conclusion", "研究结论"), ("limitations", "局限性"), ("future_work", "未来方向")]:
            field = fields[key]
            if field["status"] != "extracted":
                continue
            for sentence in _sentences(field["value"])[:2]:
                key_points.append({"text": sentence[:400], "pages": field["pages"][:3], "section": field["section"] or label, "field": label})
            if len(key_points) >= 7:
                break
        if not key_points and abstract_sentences:
            for sentence in abstract_sentences[1:4]:
                key_points.append({"text": sentence[:400], "pages": fields["abstract"]["pages"][:3], "section": "摘要", "field": "摘要"})
        citations = self._build_citations(fields, bundle)
        pages_used = sorted({c["page"] for c in citations})
        keywords = []
        kw_field = fields.get("keywords") or {}
        if kw_field.get("status") == "extracted":
            keywords = [part.strip() for part in re.split(r"[;；,，]", kw_field.get("value") or "") if part.strip()][:12]
        return {
            "paper": {
                "id": paper.get("id"),
                "title": paper.get("title"),
                "doi": paper.get("doi"),
                "authors": [a.get("name") for a in paper.get("authors") or [] if a.get("name")],
                "journal": paper.get("journal"),
                "year": paper.get("year"),
            },
            "source_fulltext_id": fulltext.get("id"),
            "page_count": fulltext.get("page_count"),
            "one_sentence_summary": {
                "text": one_sentence or "未能从已提取全文中识别出一句话总结。",
                "pages": one_pages,
                "status": "extracted" if one_sentence else "not_identified",
            },
            "key_points": key_points,
            "fields": [
                {"key": key, "label": label, **fields[key]} for key, label in SUMMARY_FIELD_ORDER
            ],
            "abstract": fields["abstract"],
            "keywords": keywords,
            "citations": citations,
            "pages_used": pages_used,
            "generated_by": "extractive",
            "model_name": "extractive_traceable_v1",
            "fallback_reason": fallback_reason,
            "notice": (
                "本结果基于真实下载并解析的 PDF 文本（PyMuPDF 页码定位），每条内容均带来源页码。"
                + (fallback_reason or "当前为可追溯抽取式摘要。")
            ),
        }

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    async def summarize_paper(self, paper_id: int, *, force: bool = False) -> dict[str, Any]:
        bundle = await self._load_ready_bundle(paper_id)
        paper = bundle["paper"]
        fulltext = bundle["fulltext"]
        if not force:
            cached = await run_in_threadpool(self.store.get_latest_analysis_sync, paper_id, "summary")
            if cached and cached.get("source_fulltext_id") == fulltext.get("id"):
                content = dict(cached.get("content") or {})
                content["cached"] = True
                content["generated_at"] = cached.get("updated_at")
                return content

        extractive = self._build_extractive_summary(bundle)
        llm_text, fallback_reason = await self._call_llm(
            "你是严谨的学术论文阅读助手。只能依据用户提供的论文原文片段作答，"
            "禁止使用论文标题猜测内容，禁止编造数据、结论或页码。输出 JSON："
            '{"one_sentence_summary":"...", "key_points":[{"text":"...", "pages":[1]}], '
            '"methods":"...", "results":"...", "limitations":"...", "conclusion":"..."}。'
            "每个 pages 必须来自提供的页码标记。",
            self._summary_prompt(bundle, extractive),
        )
        content = extractive
        if llm_text:
            parsed = _parse_json_block(llm_text)
            if isinstance(parsed, dict):
                model_content = self._merge_llm_summary(extractive, parsed, bundle)
                if model_content is not None:
                    content = model_content
            else:
                fallback_reason = "AI 模型返回内容不是有效 JSON，已保留可追溯抽取式结果。"
                content["fallback_reason"] = fallback_reason
                content["notice"] = content["notice"] + fallback_reason
        if fallback_reason:
            content["fallback_reason"] = fallback_reason
            content["notice"] = content.get("notice", "") + fallback_reason
        content["generated_at"] = _utcnow_iso()
        content["cached"] = False
        content["ai_configured"] = bool(self.settings.ai_configured)
        saved = await run_in_threadpool(
            self.store.save_analysis_sync, paper_id, "summary", fulltext.get("id"), content.get("model_name") or "extractive", content
        )
        content["analysis_id"] = saved.get("id")
        content["paper_id"] = paper_id
        content["analysis_type"] = "summary"
        return content

    def _summary_prompt(self, bundle: dict[str, Any], extractive: dict[str, Any]) -> str:
        paper = bundle.get("paper") or {}
        chunks = bundle.get("chunks") if isinstance(bundle.get("chunks"), list) else []
        if not chunks:
            # Derive passages from sections/pages if chunk data isn't passed in bundle.
            chunks = [
                {
                    "page_start": sec.get("start_page") or 1,
                    "page_end": sec.get("end_page") or 1,
                    "section_name": sec.get("section_name"),
                    "text": sec.get("section_text") or "",
                }
                for sec in bundle.get("sections") or []
            ]
        context, _passages = self._context_from_chunks([(paper, chunks)], self.settings.ai_context_chars)
        return (
            f"论文标题（仅作标识，不得据此编造内容）：{paper.get('title')}\n"
            f"以下为真实提取的原文片段，带 [第X页 | 章节] 标记：\n{context}"
        )

    def _merge_llm_summary(self, extractive: dict[str, Any], parsed: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any] | None:
        page_count = int((bundle.get("fulltext") or {}).get("page_count") or 0)
        source_pages = set(int(c["page"]) for c in extractive.get("citations") or [])
        if not source_pages:
            return None

        def valid_pages(values: Any) -> list[int]:
            pages = []
            if isinstance(values, list):
                for value in values:
                    try:
                        p = int(value)
                    except (TypeError, ValueError):
                        continue
                    if 1 <= p <= max(page_count, 1):
                        pages.append(p)
            if not pages:
                # Attach actual pages that were supplied as source passages.
                pages = sorted(source_pages)[:2]
            return sorted(set(pages))

        one = parsed.get("one_sentence_summary")
        key_points_raw = parsed.get("key_points")
        if not isinstance(one, str) or not one.strip() or not isinstance(key_points_raw, list):
            return None
        key_points = []
        for item in key_points_raw[:8]:
            if isinstance(item, str):
                key_points.append({"text": item[:500], "pages": sorted(source_pages)[:2], "section": "AI 总结", "field": "AI 总结"})
            elif isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
                key_points.append({"text": item["text"][:500], "pages": valid_pages(item.get("pages")), "section": "AI 总结", "field": "AI 总结"})
        if not key_points:
            return None
        content = dict(extractive)
        content["one_sentence_summary"] = {
            "text": one.strip()[:500],
            "pages": valid_pages(parsed.get("pages")),
            "status": "extracted",
        }
        content["key_points"] = key_points
        content["llm_sections"] = {
            key: str(parsed.get(key) or "").strip()[:1200]
            for key in ("methods", "results", "limitations", "conclusion")
        }
        content["generated_by"] = f"llm:{self.settings.ai_model}"
        content["model_name"] = self.settings.ai_model
        content["notice"] = (
            f"本结果由 AI 模型 {self.settings.ai_model} 基于真实 PDF 提取片段生成，并附上来源页码与原文摘录；"
            "AI 可能产生误读，请点击页码回读原文核对。"
        )
        return content

    async def get_cached_summary(self, paper_id: int) -> dict[str, Any] | None:
        bundle = await self._load_ready_bundle(paper_id)
        cached = await run_in_threadpool(self.store.get_latest_analysis_sync, paper_id, "summary")
        if cached and cached.get("source_fulltext_id") == (bundle.get("fulltext") or {}).get("id"):
            content = dict(cached.get("content") or {})
            content["cached"] = True
            content["generated_at"] = cached.get("updated_at")
            return content
        return None

    # ------------------------------------------------------------------
    # Multi-paper compare
    # ------------------------------------------------------------------
    async def _load_papers_with_ready_fulltext(self, paper_ids: list[int]) -> list[dict[str, Any]]:
        clean_ids: list[int] = []
        for pid in paper_ids:
            try:
                value = int(pid)
            except (TypeError, ValueError):
                continue
            if value not in clean_ids:
                clean_ids.append(value)
        if len(clean_ids) < 2:
            raise InvalidSearchQueryError("多篇对比至少需要选择 2 篇论文。")
        if len(clean_ids) > 6:
            raise InvalidSearchQueryError("多篇对比一次最多选择 6 篇论文。")
        bundles: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        for pid in clean_ids:
            try:
                bundles.append(await self._load_ready_bundle(pid))
            except FulltextNotReadyError:
                paper = await run_in_threadpool(self.store.get_paper_sync, pid)
                missing.append({"paper_id": pid, "title": paper.get("title") if paper else None})
        if missing:
            raise FulltextNotReadyError(
                "以下论文尚未完成全文提取，无法进行基于原文的对比：" + "；".join(m["title"] or f"paper {m['paper_id']}" for m in missing) + "。请先提取全文。",
                details={"missing_paper_ids": [m["paper_id"] for m in missing]},
            )
        return bundles

    async def compare_papers(self, paper_ids: list[int], *, focus: str | None = None) -> dict[str, Any]:
        bundles = await self._load_papers_with_ready_fulltext(paper_ids)
        summaries = []
        paper_payloads = []
        for bundle in bundles:
            extractive = self._build_extractive_summary(bundle)
            fields_by_key = {f["key"]: f for f in extractive["fields"]}
            summaries.append({"bundle": bundle, "extractive": extractive, "fields": fields_by_key})
            paper_payloads.append(
                {
                    "paper_id": bundle["paper"]["id"],
                    "title": bundle["paper"]["title"],
                    "doi": bundle["paper"].get("doi"),
                    "year": bundle["paper"].get("year"),
                    "journal": bundle["paper"].get("journal"),
                    "authors": [a.get("name") for a in bundle["paper"].get("authors") or [] if a.get("name")],
                    "page_count": bundle["fulltext"].get("page_count"),
                    "one_sentence_summary": extractive["one_sentence_summary"],
                }
            )
        dimensions = []
        all_citations: list[dict[str, Any]] = []
        for key, label in COMPARE_DIMENSIONS:
            cells = []
            for item in summaries:
                field = item["fields"].get(key) or {"status": "not_identified", "value": "未识别", "pages": [], "confidence": 0.0, "section": ""}
                cells.append(
                    {
                        "paper_id": item["bundle"]["paper"]["id"],
                        "title": item["bundle"]["paper"]["title"],
                        "status": field.get("status"),
                        "value": field.get("value"),
                        "pages": field.get("pages") or [],
                        "confidence": field.get("confidence"),
                        "section": field.get("section") or "",
                    }
                )
            dimensions.append({"key": key, "label": label, "cells": cells})
        for item in summaries:
            all_citations.extend(item["extractive"].get("citations") or [])
        # Deduplicate citations
        dedup: dict[tuple[Any, int, str], dict[str, Any]] = {}
        for c in all_citations:
            dedup.setdefault((c.get("paper_id"), int(c.get("page") or 0), c.get("field") or ""), c)
        citations = sorted(dedup.values(), key=lambda c: (c.get("paper_id") or 0, c.get("page") or 0))

        narrative = None
        generated_by = "extractive"
        model_name = "extractive_compare_v1"
        fallback_reason = None
        if self.settings.ai_configured:
            context_lines = [f"比较重点：{focus}" if focus else "比较重点：研究方法、数据、结果、局限性与结论。"]
            for item in summaries:
                paper = item["bundle"]["paper"]
                context_lines.append(f"\n## 论文：{paper['title']}（第{item['bundle']['fulltext'].get('page_count')}页）")
                for key, label in COMPARE_DIMENSIONS[:7]:
                    field = item["fields"].get(key) or {}
                    if field.get("status") == "extracted":
                        context_lines.append(f"- {label}（第{field.get('pages')}页）：{str(field.get('value'))[:700]}")
            context = "\n".join(context_lines)[: self.settings.ai_context_chars]
            llm_text, fallback_reason = await self._call_llm(
                "你是学术文献对比助手。只能依据提供的各论文结构化摘录进行比较，不得编造页码或事实；"
                "如果某维度为未识别，请明确说明。输出 JSON：{\"narrative\": [{\"dimension\":\"...\", \"summary\":\"...\"}], \"conclusion\":\"...\"}。",
                context,
            )
            parsed = _parse_json_block(llm_text or "")
            if isinstance(parsed, dict) and parsed.get("narrative"):
                narrative = parsed
                generated_by = f"llm:{self.settings.ai_model}"
                model_name = self.settings.ai_model
            elif llm_text:
                fallback_reason = "AI 模型返回内容无法解析，已保留结构化逐维对比。"
        return {
            "focus": focus,
            "papers": paper_payloads,
            "dimensions": dimensions,
            "narrative": narrative,
            "generated_by": generated_by,
            "model_name": model_name,
            "fallback_reason": fallback_reason,
            "citations": citations[:30],
            "caveats": [
                "所有对比内容来自所选题录论文的真实 PDF 提取文本与页码定位；未识别字段显示“未识别”，不会猜测。",
                "不同论文的章节结构与术语可能不同，启发式章节识别可能遗漏部分内容，请结合原文页码核对。",
            ],
        }

    # ------------------------------------------------------------------
    # Grounded QA
    # ------------------------------------------------------------------
    async def _resolve_target_papers(self, user_id: int, paper_ids: list[int] | None, collection_id: int | None) -> list[int]:
        ids: list[int] = []
        if paper_ids:
            for pid in paper_ids:
                try:
                    value = int(pid)
                except (TypeError, ValueError):
                    continue
                if value not in ids:
                    ids.append(value)
        elif collection_id is not None:
            papers = await run_in_threadpool(self.store.get_favorite_papers_sync, user_id, collection_id)
            ids = [int(p["id"]) for p in papers]
        if not ids:
            raise InvalidSearchQueryError("请至少选择一篇论文或一个包含文献的收藏分类。")
        if len(ids) > 10:
            raise InvalidSearchQueryError("文献问答一次最多选择 10 篇论文。")
        return ids

    async def answer_question(
        self,
        user_id: int,
        question: str,
        *,
        paper_ids: list[int] | None = None,
        collection_id: int | None = None,
        top_k: int = 4,
    ) -> dict[str, Any]:
        question = _clean_inline(question)
        if len(question) < 2:
            raise InvalidSearchQueryError("请输入要询问论文内容的问题。")
        if len(question) > 500:
            raise InvalidSearchQueryError("问题长度不能超过 500 个字符。")
        top_k = max(1, min(int(top_k or 4), 8))
        ids = await self._resolve_target_papers(user_id, paper_ids, collection_id)
        # Require every selected paper to have a ready fulltext; report missing clearly.
        missing = []
        papers_by_id: dict[int, dict[str, Any]] = {}
        for pid in ids:
            paper = await run_in_threadpool(self.store.get_paper_sync, pid)
            if paper is None:
                raise ResourceNotFoundError(f"论文 {pid} 不存在。")
            papers_by_id[pid] = paper
            try:
                await self._load_ready_bundle(pid)
            except FulltextNotReadyError:
                missing.append({"paper_id": pid, "title": paper.get("title")})
        if missing:
            raise FulltextNotReadyError(
                "以下论文尚未完成全文提取，无法基于原文回答问题：" + "；".join(m["title"] or f"paper {m['paper_id']}" for m in missing) + "。",
                details={"missing_paper_ids": [m["paper_id"] for m in missing]},
            )
        tokens = tokenize_fulltext_query(question)
        if not tokens:
            raise InvalidSearchQueryError("问题中缺少可检索的关键词。")
        chunk_map = await self._load_chunks(ids)
        scored_chunks: list[tuple[float, dict[str, Any], dict[str, Any]]] = []
        normalized_q = question.lower()
        for pid, chunks in chunk_map.items():
            paper = papers_by_id[pid]
            for chunk in chunks:
                lower = (chunk.get("text") or "").lower()
                score = 0.0
                matched = 0
                for token in tokens:
                    cnt = lower.count(token)
                    if cnt:
                        matched += 1
                        score += min(cnt, 8) * max(1, min(len(token), 10))
                if matched == 0:
                    continue
                # Prefer chunks matching more distinct question terms.
                score += matched * 5
                if len(normalized_q) >= 4 and normalized_q in lower:
                    score += 12
                scored_chunks.append((score, chunk, paper))
        scored_chunks.sort(key=lambda item: (-item[0], item[1]["paper_id"], item[1]["chunk_index"]))
        selected = scored_chunks[:top_k]
        citations = []
        for score, chunk, paper in selected:
            page_start = int(chunk.get("page_start") or 1)
            citations.append(
                {
                    "paper_id": paper["id"],
                    "paper_title": paper["title"],
                    "doi": paper.get("doi"),
                    "page": page_start,
                    "page_end": int(chunk.get("page_end") or page_start),
                    "section_name": chunk.get("section_name") or "正文",
                    "snippet": build_snippet(chunk.get("text") or "", tokens, before=120, after=320),
                    "relevance_score": round(float(score), 3),
                    "reader_url": f"/reader/{paper['id']}?page={page_start}",
                }
            )
        if not selected:
            return {
                "question": question,
                "answer": "未在所选题录论文的已提取全文中找到与该问题直接相关的内容，无法基于原文回答，也不会凭空推断。",
                "citations": [],
                "insufficient_evidence": True,
                "generated_by": "retrieval_only",
                "model_name": None,
                "papers_used": [{"paper_id": p["id"], "title": p["title"]} for p in papers_by_id.values()],
                "fallback_reason": None,
                "notice": "该回答未找到可引用的原文片段；可尝试更换关键词或确认相关论文已完成全文提取。",
            }
        # Extractive answer
        extractive_sentences: list[str] = []
        for _score, chunk, _paper in selected:
            lower = (chunk.get("text") or "").lower()
            for sentence in _sentences(chunk.get("text") or ""):
                low_s = sentence.lower()
                if any(token in low_s for token in tokens) and any(token in lower for token in tokens):
                    if sentence not in extractive_sentences:
                        extractive_sentences.append(sentence)
                    if len(extractive_sentences) >= 4:
                        break
            if len(extractive_sentences) >= 4:
                break
        if extractive_sentences:
            extractive_answer = "根据已提取的论文原文（抽取式）：" + " ".join(extractive_sentences[:4])
        else:
            extractive_answer = "根据已提取的论文原文片段：" + " ".join(c["snippet"] for c in citations[:2])
        answer = extractive_answer
        generated_by = "extractive"
        model_name = "extractive_qa_v1"
        fallback_reason = None
        if self.settings.ai_configured:
            context_lines = []
            for index, (_score, chunk, paper) in enumerate(selected, start=1):
                page_label = f"第{chunk['page_start']}页" if chunk["page_start"] == chunk["page_end"] else f"第{chunk['page_start']}-{chunk['page_end']}页"
                context_lines.append(
                    f"[{index}] 论文《{paper['title']}》 {page_label} | {chunk.get('section_name') or '正文'}\n{_clean_inline(chunk['text'])[:1600]}"
                )
            llm_text, fallback_reason = await self._call_llm(
                "你是严谨的学术文献问答助手。只能根据提供的编号原文片段回答问题，每个事实后标注来源编号如 [1][2]，"
                "禁止编造片段中没有的信息；如果片段不足以回答，请明确说“所提供片段不足以回答该问题”。",
                f"问题：{question}\n\n可用原文片段：\n" + "\n\n".join(context_lines),
            )
            if llm_text:
                answer = llm_text.strip()[:4000]
                generated_by = f"llm:{self.settings.ai_model}"
                model_name = self.settings.ai_model
        return {
            "question": question,
            "answer": answer,
            "citations": citations,
            "insufficient_evidence": False,
            "generated_by": generated_by,
            "model_name": model_name,
            "papers_used": [{"paper_id": p["id"], "title": p["title"]} for p in papers_by_id.values()],
            "fallback_reason": fallback_reason,
            "notice": (
                "回答仅基于列出的真实 PDF 原文片段并附页码；"
                + ("由 AI 模型综合生成，请回读原文核对。" if generated_by.startswith("llm:") else "当前为可追溯抽取式回答（未配置 AI 模型或模型不可用）。")
            ),
        }

    # ------------------------------------------------------------------
    # Literature review assistant
    # ------------------------------------------------------------------
    async def build_review(
        self,
        user_id: int,
        *,
        paper_ids: list[int] | None = None,
        collection_id: int | None = None,
        topic: str | None = None,
    ) -> dict[str, Any]:
        topic = _clean_inline(topic or "")
        ids = []
        if paper_ids:
            for pid in paper_ids:
                try:
                    value = int(pid)
                except (TypeError, ValueError):
                    continue
                if value not in ids:
                    ids.append(value)
        elif collection_id is not None:
            papers = await run_in_threadpool(self.store.get_favorite_papers_sync, user_id, collection_id)
            ids = [int(p["id"]) for p in papers]
        if len(ids) < 2:
            raise InvalidSearchQueryError("文献综述辅助至少需要 2 篇论文，请选择论文或包含多篇文献的收藏分类。")
        if len(ids) > 10:
            raise InvalidSearchQueryError("文献综述辅助一次最多支持 10 篇论文。")
        bundles = []
        missing = []
        for pid in ids:
            try:
                bundles.append(await self._load_ready_bundle(pid))
            except FulltextNotReadyError:
                paper = await run_in_threadpool(self.store.get_paper_sync, pid)
                missing.append({"paper_id": pid, "title": paper.get("title") if paper else None})
        if missing:
            raise FulltextNotReadyError(
                "以下论文尚未完成全文提取，无法纳入文献综述：" + "；".join(m["title"] or f"paper {m['paper_id']}" for m in missing) + "。",
                details={"missing_paper_ids": [m["paper_id"] for m in missing]},
            )
        entries = []
        citations: list[dict[str, Any]] = []
        for bundle in bundles:
            extractive = self._build_extractive_summary(bundle)
            entries.append({"bundle": bundle, "extractive": extractive, "fields": {f["key"]: f for f in extractive["fields"]}})
            citations.extend(extractive.get("citations") or [])

        def make_item(entry: dict[str, Any], key: str, label: str) -> dict[str, Any] | None:
            field = entry["fields"].get(key) or {}
            if field.get("status") != "extracted":
                return None
            paper = entry["bundle"]["paper"]
            pages = field.get("pages") or []
            page = int(pages[0]) if pages else 1
            return {
                "paper_id": paper["id"],
                "paper_title": paper["title"],
                "field": label,
                "text": str(field.get("value") or "")[:900],
                "pages": pages,
                "reader_url": f"/reader/{paper['id']}?page={page}",
                "citation_label": f"{paper['title']}（第{'、'.join(str(p) for p in pages[:3]) or page}页）",
            }

        def build_section(key: str, title: str, fields: list[tuple[str, str]], intro: str) -> dict[str, Any]:
            items = []
            for entry in entries:
                for field_key, label in fields:
                    item = make_item(entry, field_key, label)
                    if item is not None:
                        items.append(item)
            return {"key": key, "title": title, "summary": intro, "items": items}

        overview_items = []
        for entry in entries:
            paper = entry["bundle"]["paper"]
            one = entry["extractive"]["one_sentence_summary"]
            overview_items.append(
                {
                    "paper_id": paper["id"],
                    "paper_title": paper["title"],
                    "text": one.get("text") or "未识别",
                    "pages": one.get("pages") or [],
                    "reader_url": f"/reader/{paper['id']}?page={(one.get('pages') or [1])[0]}",
                    "citation_label": f"{paper['title']}（第{'、'.join(str(p) for p in (one.get('pages') or [1])[:3])}页）",
                }
            )
        sections = [
            {"key": "research_overview", "title": "研究主题概述", "summary": "汇总所选题录论文的核心研究问题与一句话总结；仅覆盖已选论文，不代表领域穷尽综述。", "items": overview_items},
            build_section("methods_data", "研究方法与数据", [("methods", "研究方法"), ("experimental_design", "实验设计"), ("datasets", "数据集")], "按论文归纳研究方法、实验设计与数据集提取结果。"),
            build_section("findings", "主要发现与结论", [("results", "主要结果"), ("conclusion", "研究结论")], "汇总各论文真实提取的结果与结论，并标注来源页码。"),
            build_section("limitations_gaps", "局限性与研究空白", [("limitations", "局限性"), ("future_work", "未来研究方向")], "基于论文明确陈述的局限性与未来方向归纳可能的研究空白，不推测未提及内容。"),
        ]
        generated_by = "extractive"
        model_name = "extractive_review_v1"
        fallback_reason = None
        narrative = None
        if self.settings.ai_configured:
            context_lines = [f"综述主题（用户填写，可空）：{topic or '未指定'}"]
            for entry in entries:
                paper = entry["bundle"]["paper"]
                context_lines.append(f"\n## {paper['title']}（{paper.get('year') or '年份未知'}）")
                for key, label in [("research_question", "研究问题"), ("methods", "方法"), ("datasets", "数据"), ("results", "结果"), ("limitations", "局限"), ("future_work", "未来方向")]:
                    field = entry["fields"].get(key) or {}
                    if field.get("status") == "extracted":
                        context_lines.append(f"- {label}（第{field.get('pages')}页）：{str(field.get('value'))[:550]}")
            llm_text, fallback_reason = await self._call_llm(
                "你是学术文献综述辅助助手。只能依据提供的论文结构化摘录撰写综述提纲，"
                "不得编造未提供的研究、数据或结论；段落中尽量标注论文标题与页码。输出 JSON："
                "{\"title\":\"...\",\"overview\":\"...\",\"themes\":[{\"title\":\"...\",\"content\":\"...\"}],\"gaps\":[\"...\"],\"conclusion\":\"...\"}。",
                "\n".join(context_lines)[: self.settings.ai_context_chars],
            )
            parsed = _parse_json_block(llm_text or "")
            if isinstance(parsed, dict) and (parsed.get("overview") or parsed.get("themes")):
                narrative = parsed
                generated_by = f"llm:{self.settings.ai_model}"
                model_name = self.settings.ai_model
            elif llm_text:
                fallback_reason = "AI 模型返回内容无法解析，已保留可追溯结构化综述提纲。"
        dedup: dict[tuple[Any, int, str], dict[str, Any]] = {}
        for c in citations:
            dedup.setdefault((c.get("paper_id"), int(c.get("page") or 0), c.get("field") or ""), c)
        return {
            "topic": topic or "所选题录论文综述",
            "papers": [
                {
                    "paper_id": e["bundle"]["paper"]["id"],
                    "title": e["bundle"]["paper"]["title"],
                    "doi": e["bundle"]["paper"].get("doi"),
                    "year": e["bundle"]["paper"].get("year"),
                    "journal": e["bundle"]["paper"].get("journal"),
                }
                for e in entries
            ],
            "sections": sections,
            "narrative": narrative,
            "citations": sorted(dedup.values(), key=lambda c: (c.get("paper_id") or 0, c.get("page") or 0))[:40],
            "generated_by": generated_by,
            "model_name": model_name,
            "fallback_reason": fallback_reason,
            "caveats": [
                "本综述辅助仅基于你选定的已提取全文论文，不是领域全部文献的系统综述，也不替代人工检索与批判性阅读。",
                "所有要点均来自真实 PDF 提取文本并带页码；请点击页码回到阅读器核对原文。",
            ],
        }