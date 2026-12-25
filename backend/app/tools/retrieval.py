"""共享检索工具（D-02）。

记者 Agent 与事实核查 Agent 通过同一套接口取资料：
- 网络检索走 SearchTool（Tavily）；
- 内部资料检索走资料库（KnowledgeService）的索引；
两类结果统一为 RetrievalItem，locator 分别是 URL 或 file:<document_id>#<chunk_id>，
便于稿件来源与核查证据复用同一份结构。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from app.core.utils import utc_now
from app.tools.search import SearchError, SearchNotConfiguredError, SearchTool

logger = logging.getLogger(__name__)

RetrievalKind = Literal["web", "internal"]


@dataclass(frozen=True)
class RetrievalItem:
    title: str
    locator: str
    snippet: str
    kind: RetrievalKind
    document_id: str | None = None
    published_at: datetime | None = None
    retrieved_at: datetime = field(default_factory=utc_now)


@dataclass(frozen=True)
class RetrievalBatch:
    """一次检索的结果与失败说明。失败不抛给调用方，由调用方决定如何提示。"""

    items: list[RetrievalItem] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return not self.items and bool(self.issues)


class RetrievalTool(Protocol):
    async def retrieve(self, query: str, max_results: int = 5) -> RetrievalBatch: ...


class WebRetrievalTool:
    """网络检索适配器：把 SearchHit 转成统一的 RetrievalItem。"""

    def __init__(self, search: SearchTool) -> None:
        self._search = search

    async def retrieve(self, query: str, max_results: int = 5) -> RetrievalBatch:
        try:
            hits = await self._search.search(query, max_results=max_results)
        except SearchNotConfiguredError:
            # 未配置属于部署问题，需要明确抛出而不是静默降级。
            raise
        except SearchError as exc:
            return RetrievalBatch(issues=[f"网络检索失败：{exc.message}"])

        return RetrievalBatch(
            items=[
                RetrievalItem(
                    title=hit.title,
                    locator=hit.url,
                    snippet=hit.summary,
                    kind="web",
                    published_at=hit.published_at,
                )
                for hit in hits
            ]
        )


class InternalRetrievalTool:
    """内部资料检索适配器：包装资料库的索引检索。"""

    def __init__(self, knowledge) -> None:  # knowledge: KnowledgeService
        self._knowledge = knowledge

    async def retrieve(self, query: str, max_results: int = 5) -> RetrievalBatch:
        from app.services.knowledge_service import KnowledgeError

        try:
            rows = await self._knowledge.search(query, top_k=max_results)
        except KnowledgeError as exc:
            return RetrievalBatch(issues=[f"内部资料检索失败：{exc.message}"])
        except Exception as exc:  # noqa: BLE001 - 检索失败不能伪装成无结果
            logger.warning("internal retrieval failed: %s", type(exc).__name__)
            return RetrievalBatch(issues=["内部资料检索服务不可用"])

        return RetrievalBatch(
            items=[
                RetrievalItem(
                    title=row["filename"],
                    locator=f"file:{row['document_id']}#{row['chunk_id']}",
                    snippet=row["snippet"],
                    kind="internal",
                    document_id=row["document_id"],
                )
                for row in rows
            ]
        )


class HybridRetrievalTool:
    """内部资料 + 网络检索的组合入口，内部资料优先。"""

    def __init__(
        self,
        *,
        internal: RetrievalTool | None = None,
        web: RetrievalTool | None = None,
    ) -> None:
        self._internal = internal
        self._web = web

    async def retrieve(self, query: str, max_results: int = 5) -> RetrievalBatch:
        tools = [tool for tool in (self._internal, self._web) if tool is not None]
        if not tools:
            return RetrievalBatch(issues=["未配置任何检索工具"])

        results = await asyncio.gather(
            *(tool.retrieve(query, max_results=max_results) for tool in tools),
            return_exceptions=True,
        )

        internal_items: list[RetrievalItem] = []
        web_items: list[RetrievalItem] = []
        issues: list[str] = []
        for tool, result in zip(tools, results):
            if isinstance(result, SearchNotConfiguredError):
                issues.append(f"网络检索未配置：{result.message}")
                continue
            if isinstance(result, BaseException):
                issues.append(f"检索异常：{type(result).__name__}")
                continue
            target = internal_items if tool is self._internal else web_items
            target.extend(result.items)
            issues.extend(result.issues)

        # 内部资料优先，但为网络来源保留名额；两类结果按轮次交错，避免
        # 内部命中较多时把全部网页证据挤出结果集。
        combined: list[RetrievalItem] = []
        for index in range(max(len(internal_items), len(web_items))):
            if index < len(internal_items):
                combined.append(internal_items[index])
            if index < len(web_items):
                combined.append(web_items[index])

        # 同一定位符只保留首次命中，避免重复片段占用结果配额。
        unique: list[RetrievalItem] = []
        seen: set[str] = set()
        for item in combined:
            key = item.locator.strip().lower()
            if not key or key in seen:
                continue
            seen.add(key)
            unique.append(item)
            if len(unique) >= max_results:
                break

        return RetrievalBatch(items=unique, issues=issues)


def research_sources_from_items(items: list[RetrievalItem], prefix: str) -> list:
    """把检索结果转成 ResearchSource，编号沿用统一前缀。"""

    from app.schemas.domain import ResearchSource

    sources: list[ResearchSource] = []
    for index, item in enumerate(items, start=1):
        sources.append(
            ResearchSource(
                source_id=f"{prefix}_{index:04d}",
                title=item.title.strip() or item.locator,
                url=item.locator if item.kind == "web" else None,
                document_id=item.document_id,
                chunk_id=(item.locator.partition("#")[2] or None),
                published_at=item.published_at,
                summary=item.snippet.strip() or None,
                retrieved_at=item.retrieved_at,
            )
        )
    return sources
