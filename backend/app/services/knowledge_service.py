from __future__ import annotations
import logging
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from sqlalchemy import select, delete
from sqlalchemy.ext.asyncio import async_sessionmaker, AsyncSession

from app.models.knowledge_document import KnowledgeDocument, KnowledgeChunk

logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".txt"}
DEFAULT_MAX_BYTES = 10 * 1024 * 1024

class KnowledgeError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


def _clean_text(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r", "\n")
    return re.sub(r"[\t\f\v ]+", " ", text).strip()


def _split_text(text: str, chunk_size: int = 800, overlap: int = 120) -> list[str]:
    if chunk_size <= 0 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("chunk_size 必须大于 overlap，且 overlap 不能为负数")
    text = _clean_text(text)
    if not text:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + chunk_size // 2, end)
            if boundary > start:
                end = boundary
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return chunks


def _terms(text: str) -> list[str]:
    # 保留中文连续片段，并将英文/数字按词切分；同时生成中文二元词片段。
    terms: list[str] = []
    for token in re.findall(r"[\u4e00-\u9fff]+|[a-zA-Z0-9]+", text.lower()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", token):
            terms.append(token)
            terms.extend(token[i:i + 2] for i in range(len(token) - 1))
        else:
            terms.append(token)
    return terms


class KnowledgeService:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession], storage_dir: str | Path, max_file_bytes: int = DEFAULT_MAX_BYTES):
        self.session_factory = session_factory
        self.storage_dir = Path(storage_dir)
        self.max_file_bytes = max_file_bytes
        self.storage_dir.mkdir(parents=True, exist_ok=True)

    async def _extract(self, suffix: str, data: bytes) -> tuple[str, int | None]:
        if suffix == ".txt":
            for encoding in ("utf-8-sig", "utf-8", "gb18030"):
                try:
                    return data.decode(encoding), None
                except UnicodeDecodeError:
                    continue
            raise KnowledgeError("TXT 文件编码无法识别，请使用 UTF-8 编码")
        if suffix == ".pdf":
            try:
                from pypdf import PdfReader
                import io
                reader = PdfReader(io.BytesIO(data))
                return "\n".join(page.extract_text() or "" for page in reader.pages), len(reader.pages)
            except KnowledgeError:
                raise
            except Exception as exc:
                raise KnowledgeError(f"PDF 解析失败：{exc}") from exc
        if suffix == ".docx":
            try:
                from docx import Document
                import io
                doc = Document(io.BytesIO(data))
                parts = [p.text for p in doc.paragraphs if p.text.strip()]
                for table in doc.tables:
                    for row in table.rows:
                        parts.append(" | ".join(cell.text for cell in row.cells))
                return "\n".join(parts), None
            except Exception as exc:
                raise KnowledgeError(f"DOCX 解析失败：{exc}") from exc
        raise KnowledgeError("仅支持 PDF、DOCX、TXT 文件")

    async def upload(self, upload: UploadFile) -> dict[str, Any]:
        filename = Path(upload.filename or "").name
        suffix = Path(filename).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise KnowledgeError("不支持的文件类型，仅支持 PDF、DOCX、TXT")
        data = await upload.read(self.max_file_bytes + 1)
        if not data:
            raise KnowledgeError("文件内容为空")
        if len(data) > self.max_file_bytes:
            raise KnowledgeError(f"文件超过大小限制（{self.max_file_bytes // (1024 * 1024)} MB）")

        document_id = str(uuid.uuid4())
        target = self.storage_dir / f"{document_id}{suffix}"
        target.write_bytes(data)

        try:
            text, page_count = await self._extract(suffix, data)
            chunks = _split_text(text)
            if not chunks:
                raise KnowledgeError("文件未提取到可检索文本，扫描版 PDF 请先进行 OCR")
        except KnowledgeError as exc:
            # 解析失败要保留可追踪的失败记录，界面才能显示失败原因。
            await self._save_failed(
                document_id=document_id,
                filename=filename,
                suffix=suffix,
                data=data,
                target=target,
                message=exc.message,
                page_count=None,
            )
            raise

        record = KnowledgeDocument(document_id=document_id, filename=filename, file_type=suffix[1:], file_size=len(data), status="PROCESSED", storage_path=str(target), page_count=page_count, chunk_count=len(chunks))
        record.chunks = [KnowledgeChunk(chunk_id=str(uuid.uuid4()), document_id=document_id, chunk_index=i, content=chunk) for i, chunk in enumerate(chunks)]
        try:
            async with self.session_factory() as session:
                session.add(record)
                await session.commit()
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return self._document_dict(record)

    async def _save_failed(
        self,
        *,
        document_id: str,
        filename: str,
        suffix: str,
        data: bytes,
        target: Path,
        message: str,
        page_count: int | None,
    ) -> None:
        record = KnowledgeDocument(
            document_id=document_id,
            filename=filename,
            file_type=suffix[1:],
            file_size=len(data),
            status="FAILED",
            storage_path=str(target),
            page_count=page_count,
            chunk_count=0,
            error_message=message[:1000],
        )
        try:
            async with self.session_factory() as session:
                session.add(record)
                await session.commit()
        except Exception:
            logger.exception("failed to persist knowledge failure record")
            target.unlink(missing_ok=True)

    @staticmethod
    def _document_dict(record: KnowledgeDocument) -> dict[str, Any]:
        return {"document_id": record.document_id, "filename": record.filename, "file_type": record.file_type, "file_size": record.file_size, "status": record.status, "page_count": record.page_count, "chunk_count": record.chunk_count, "error_message": record.error_message, "created_at": record.created_at}

    async def list_documents(self) -> list[dict[str, Any]]:
        async with self.session_factory() as session:
            result = await session.scalars(select(KnowledgeDocument).order_by(KnowledgeDocument.created_at.desc()))
            return [self._document_dict(item) for item in result.all()]

    async def delete_document(self, document_id: str) -> bool:
        async with self.session_factory() as session:
            record = await session.get(KnowledgeDocument, document_id)
            if record is None:
                return False
            path = Path(record.storage_path)
            await session.delete(record)
            await session.commit()
        path.unlink(missing_ok=True)
        return True

    async def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            raise KnowledgeError("检索关键词不能为空")
        query_terms = Counter(_terms(query))
        async with self.session_factory() as session:
            rows = (await session.execute(select(KnowledgeChunk, KnowledgeDocument).join(KnowledgeDocument, KnowledgeChunk.document_id == KnowledgeDocument.document_id).where(KnowledgeDocument.status == "PROCESSED"))).all()
        scored = []
        for chunk, document in rows:
            terms = Counter(_terms(chunk.content))
            overlap = sum(min(count, terms.get(term, 0)) for term, count in query_terms.items())
            if overlap == 0:
                continue
            # 归一化词频得分，便于不同长度片段比较。
            score = overlap / max(1, sum(query_terms.values())) / (1 + 0.15 * max(0, len(terms) - 100))
            scored.append((score, chunk, document))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [{"document_id": doc.document_id, "filename": doc.filename, "chunk_id": chunk.chunk_id, "chunk_index": chunk.chunk_index, "snippet": chunk.content[:1200], "score": round(score, 4), "file_type": doc.file_type, "created_at": doc.created_at} for score, chunk, doc in scored[:top_k]]
