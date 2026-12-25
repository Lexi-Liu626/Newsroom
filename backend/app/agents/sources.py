"""Source normalization, de-duplication and ID assignment."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

from app.schemas.domain import ResearchSource
from app.tools.retrieval import RetrievalItem
from app.tools.search import SearchHit


def normalize_url(url: str | None) -> str:
    if not url:
        return ""
    parts = urlsplit(url.strip())
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def source_key(source: ResearchSource) -> str:
    """来源去重键：网络来源按归一化 URL，内部资料按文件标识。"""

    normalized = normalize_url(source.url)
    if normalized:
        return normalized
    if source.document_id:
        return f"file:{source.document_id}"
    return source.source_id


def next_source_index(existing: list[ResearchSource], prefix: str) -> int:
    marker = f"{prefix}_"
    highest = 0
    for source in existing:
        if not source.source_id.startswith(marker):
            continue
        suffix = source.source_id[len(marker):]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return highest + 1


def merge_sources(
    existing: list[ResearchSource],
    hits: list[SearchHit],
    *,
    prefix: str = "SRC",
    limit: int = 12,
) -> list[ResearchSource]:
    merged = list(existing)
    seen = {source_key(source) for source in existing}
    index = next_source_index(existing, prefix)

    for hit in hits:
        if len(merged) >= limit:
            break
        key = normalize_url(hit.url)
        if key in seen:
            continue
        seen.add(key)
        merged.append(
            ResearchSource(
                source_id=f"{prefix}_{index:04d}",
                title=hit.title.strip() or hit.url,
                url=hit.url,
                published_at=hit.published_at,
                summary=hit.summary.strip() or None,
            )
        )
        index += 1

    return merged


def merge_internal_sources(
    existing: list[ResearchSource],
    items: list[RetrievalItem],
    *,
    prefix: str = "DOC",
    limit: int = 6,
) -> list[ResearchSource]:
    """把内部资料检索结果并入来源列表，按文件标识去重。"""

    merged = list(existing)
    seen = {source_key(source) for source in existing}
    index = next_source_index(existing, prefix)

    for item in items:
        if len(merged) >= limit:
            break
        key = f"file:{item.document_id or item.locator}"
        if key in seen:
            continue
        seen.add(key)
        merged.append(
            ResearchSource(
                source_id=f"{prefix}_{index:04d}",
                title=item.title.strip() or item.locator,
                document_id=item.document_id,
                chunk_id=(item.locator.partition("#")[2] or None),
                summary=item.snippet.strip() or None,
                retrieved_at=item.retrieved_at,
            )
        )
        index += 1

    return merged


def dedupe_strings(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = value.strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result
