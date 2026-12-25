import asyncio
from datetime import datetime, timezone

from app.schemas.domain import ResearchSource
from app.services.knowledge_service import KnowledgeError
from app.tools.retrieval import (
    HybridRetrievalTool,
    InternalRetrievalTool,
    RetrievalBatch,
    RetrievalItem,
    WebRetrievalTool,
    research_sources_from_items,
)
from app.tools.search import SearchError, SearchNotConfiguredError
from tests.fakes import FakeSearch, make_hit


class FakeKnowledge:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.queries: list[str] = []

    async def search(self, query: str, top_k: int = 5):
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return self.rows[:top_k]


def _row(document_id="doc-1", chunk_id="chunk-1", filename="内部规范.txt"):
    return {
        "document_id": document_id,
        "filename": filename,
        "chunk_id": chunk_id,
        "chunk_index": 0,
        "snippet": "内部资料片段：所有数字必须标注来源。",
        "score": 0.9,
        "file_type": "txt",
        "created_at": datetime.now(timezone.utc),
    }


def test_internal_tool_returns_file_locator():
    tool = InternalRetrievalTool(FakeKnowledge(rows=[_row()]))
    batch = asyncio.run(tool.retrieve("来源标注", max_results=3))

    assert len(batch.items) == 1
    item = batch.items[0]
    assert item.kind == "internal"
    assert item.document_id == "doc-1"
    assert item.locator == "file:doc-1#chunk-1"
    assert batch.issues == []


def test_internal_tool_reports_failure_without_fake_results():
    tool = InternalRetrievalTool(
        FakeKnowledge(error=KnowledgeError("索引不可用", status_code=500))
    )
    batch = asyncio.run(tool.retrieve("任意查询"))

    assert batch.items == []
    assert batch.failed is True
    assert "内部资料检索失败" in batch.issues[0]


def test_web_tool_maps_hits_and_reports_search_error():
    web = WebRetrievalTool(FakeSearch(default=[make_hit(title="网络来源")]))
    batch = asyncio.run(web.retrieve("查询"))
    assert batch.items[0].kind == "web"
    assert batch.items[0].locator == "https://search.example.com/a"

    broken = WebRetrievalTool(FakeSearch(error=SearchError("超时")))
    failed = asyncio.run(broken.retrieve("查询"))
    assert failed.items == []
    assert "网络检索失败" in failed.issues[0]


def test_web_tool_propagates_missing_key():
    tool = WebRetrievalTool(FakeSearch(error=SearchNotConfiguredError()))
    try:
        asyncio.run(tool.retrieve("查询"))
    except SearchNotConfiguredError:
        pass
    else:  # pragma: no cover - 未配置必须显式抛出
        raise AssertionError("缺少搜索密钥时应抛出 SearchNotConfiguredError")


def test_hybrid_prefers_internal_then_web():
    hybrid = HybridRetrievalTool(
        internal=InternalRetrievalTool(FakeKnowledge(rows=[_row()])),
        web=WebRetrievalTool(FakeSearch(default=[make_hit()])),
    )
    batch = asyncio.run(hybrid.retrieve("查询", max_results=5))

    kinds = [item.kind for item in batch.items]
    assert kinds[0] == "internal"
    assert "web" in kinds
    assert batch.issues == []

def test_items_convert_to_research_sources():
    items = [
        RetrievalItem(
            title="内部规范.txt",
            locator="file:doc-1#chunk-1",
            snippet="内部资料片段",
            kind="internal",
            document_id="doc-1",
        ),
        RetrievalItem(
            title="网络来源",
            locator="https://example.com/a",
            snippet="网络摘要",
            kind="web",
        ),
    ]
    sources = research_sources_from_items(items, "DOC")

    assert [source.source_id for source in sources] == ["DOC_0001", "DOC_0002"]
    assert sources[0].document_id == "doc-1"
    assert sources[0].url is None
    assert sources[0].locator == "file:doc-1#chunk-1"
    assert sources[1].url == "https://example.com/a"


def test_internal_source_passes_validation_without_url():
    source = ResearchSource(
        source_id="DOC_0001",
        title="内部资料",
        document_id="doc-1",
        summary="片段",
    )
    assert source.url is None
    assert source.locator == "file:doc-1"

def test_hybrid_keeps_web_results_when_internal_results_are_abundant():
    rows = [
        _row(document_id=f"doc-{index}", chunk_id=f"chunk-{index}")
        for index in range(1, 6)
    ]
    hybrid = HybridRetrievalTool(
        internal=InternalRetrievalTool(FakeKnowledge(rows=rows)),
        web=WebRetrievalTool(FakeSearch(default=[make_hit()])),
    )

    batch = asyncio.run(hybrid.retrieve("查询", max_results=3))

    assert len(batch.items) == 3
    assert batch.items[0].kind == "internal"
    assert any(item.kind == "web" for item in batch.items)

