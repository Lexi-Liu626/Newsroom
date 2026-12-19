from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import Response

from app.api.deps import get_article_service, get_execution_service, get_task_service
from app.api.response import ok
from app.schemas.api import ApiResponse, TaskDetail
from app.schemas.article import (
    ArticleVersion,
    ArticleVersionList,
    ArticleVersionSummary,
    ManualEditRequest,
)
from app.schemas.domain import ArticleContent
from app.services.article_service import ArticleService, ExportFormat
from app.services.execution_service import ExecutionService
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["articles"])


@router.get("/{task_id}/article", response_model=ApiResponse[ArticleVersion])
async def get_article(
    task_id: str,
    request: Request,
    service: ArticleService = Depends(get_article_service),
) -> ApiResponse[ArticleVersion]:
    return ok(request, await service.get_current(task_id))


@router.get("/{task_id}/article/versions", response_model=ApiResponse[ArticleVersionList])
async def list_versions(
    task_id: str,
    request: Request,
    service: TaskService = Depends(get_task_service),
) -> ApiResponse[ArticleVersionList]:
    versions = await service.list_article_versions(task_id)
    return ok(
        request,
        ArticleVersionList(items=[
            ArticleVersionSummary(**item.model_dump(exclude={"content"}))
            for item in versions
        ]),
    )


@router.get("/{task_id}/article/versions/{version}", response_model=ApiResponse[ArticleVersion])
async def get_version(
    task_id: str,
    request: Request,
    version: int = Path(ge=1),
    service: TaskService = Depends(get_task_service),
) -> ApiResponse[ArticleVersion]:
    return ok(request, await service.get_article_version(task_id, version))


@router.put("/{task_id}/article", response_model=ApiResponse[TaskDetail], status_code=202)
async def edit_article(
    task_id: str,
    payload: ManualEditRequest,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[TaskDetail]:
    state = await service.submit_manual_edit(
        task_id,
        article=ArticleContent(title=payload.title, content=payload.content),
        base_version=payload.base_version,
        change_summary=payload.change_summary,
    )
    return ok(request, TaskDetail.from_state(state))


@router.get("/{task_id}/article/export", response_class=Response)
async def export_article(
    task_id: str,
    format: ExportFormat = Query(default="txt"),
    service: ArticleService = Depends(get_article_service),
) -> Response:
    exported = await service.export(task_id, format=format)
    return Response(
        content=exported.content,
        media_type=exported.media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{exported.filename}"',
            "X-Article-Version": str(exported.version),
            "Cache-Control": "no-store",
        },
    )
