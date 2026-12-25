from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from app.api.response import ok
from app.services.knowledge_service import KnowledgeService, KnowledgeError

router = APIRouter(prefix="/knowledge", tags=["knowledge"])

def get_knowledge_service(request: Request) -> KnowledgeService:
    service = getattr(request.app.state, "knowledge_service", None)
    if service is None:
        raise HTTPException(status_code=503, detail="资料库服务未初始化")
    return service

@router.post("/documents", status_code=201)
async def upload_document(request: Request, file: UploadFile = File(...), service: KnowledgeService = Depends(get_knowledge_service)):
    try:
        return ok(request, await service.upload(file), message="资料上传并处理成功")
    except KnowledgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

@router.get("/documents")
async def list_documents(request: Request, service: KnowledgeService = Depends(get_knowledge_service)):
    return ok(request, await service.list_documents())

@router.delete("/documents/{document_id}")
async def delete_document(document_id: str, request: Request, service: KnowledgeService = Depends(get_knowledge_service)):
    if not await service.delete_document(document_id):
        raise HTTPException(status_code=404, detail="资料不存在")
    return ok(request, {"document_id": document_id, "deleted": True}, message="资料删除成功")

@router.get("/search")
async def search_documents(request: Request, q: str = Query(min_length=1, max_length=500), top_k: int = Query(default=5, ge=1, le=20), service: KnowledgeService = Depends(get_knowledge_service)):
    try:
        results = await service.search(q, top_k)
        return ok(request, {"query": q, "total": len(results), "items": results})
    except KnowledgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
