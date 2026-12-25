from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.auth import current_user
from app.services.auth_service import Identity
from app.api.deps import get_execution_service, get_task_service
from app.api.response import ok
from app.schemas.api import (
    ApiResponse,
    DeliveryConfirmRequest,
    HumanReviewRequest,
    Page,
    TaskCreateRequest,
    TaskCreateResponse,
    TaskDetail,
    TaskSummary,
)
from app.schemas.domain import DeliveryPackage, ExecutionLogEntry, FactCheckReport, SpecialCheckReport
from app.schemas.enums import TaskStatus
from app.services.execution_service import ExecutionService
from app.services.task_service import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post("", response_model=ApiResponse[TaskCreateResponse], status_code=201)
async def create_task(
    payload: TaskCreateRequest,
    request: Request,
    identity: Identity = Depends(current_user),
    service: TaskService = Depends(get_task_service),
) -> ApiResponse[TaskCreateResponse]:
    state = await service.create_task(
        user_id=identity.user.id,
        topic=payload.topic,
        description=payload.description,
        requirements=payload.requirements,
    )
    return ok(
        request,
        TaskCreateResponse(
            task_id=state.task_id,
            status=state.task_status,
            created_at=state.created_at,
        ),
    )


@router.get("", response_model=ApiResponse[Page[TaskSummary]])
async def list_tasks(
    request: Request,
    identity: Identity = Depends(current_user),
    status: TaskStatus | None = Query(default=None),
    keyword: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    service: TaskService = Depends(get_task_service),
) -> ApiResponse[Page[TaskSummary]]:
    tasks, total = await service.list_tasks(
        user_id=None if identity.user.role == "admin" else identity.user.id,
        status=status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ok(
        request,
        Page(
            items=[TaskSummary.from_state(task) for task in tasks],
            page=page,
            page_size=page_size,
            total=total,
        ),
    )


@router.get("/{task_id}", response_model=ApiResponse[TaskDetail])
async def get_task(
    task_id: str,
    request: Request,
    service: TaskService = Depends(get_task_service),
) -> ApiResponse[TaskDetail]:
    state = await service.get_task(task_id)
    return ok(request, TaskDetail.from_state(state))


@router.post("/{task_id}/cancel", response_model=ApiResponse[TaskSummary])
async def cancel_task(
    task_id: str,
    request: Request,
    service: TaskService = Depends(get_task_service),
) -> ApiResponse[TaskSummary]:
    state = await service.cancel_task(task_id)
    return ok(request, TaskSummary.from_state(state))


@router.post(
    "/{task_id}/execute", response_model=ApiResponse[TaskDetail], status_code=202
)
async def execute_task(
    task_id: str,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[TaskDetail]:
    state = await service.execute(task_id)
    return ok(request, TaskDetail.from_state(state))


@router.post("/{task_id}/pause", response_model=ApiResponse[TaskDetail])
async def pause_task(
    task_id: str,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[TaskDetail]:
    state = await service.pause(task_id)
    return ok(request, TaskDetail.from_state(state))


@router.post(
    "/{task_id}/resume", response_model=ApiResponse[TaskDetail], status_code=202
)
async def resume_task(
    task_id: str,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[TaskDetail]:
    state = await service.resume(task_id)
    return ok(request, TaskDetail.from_state(state))


@router.post(
    "/{task_id}/human-review", response_model=ApiResponse[TaskDetail], status_code=202
)
async def submit_human_review(
    task_id: str,
    payload: HumanReviewRequest,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[TaskDetail]:
    state = await service.submit_human_review(
        task_id,
        decision=payload.decision,
        comments=payload.comments,
        revision_reason=payload.revision_reason,
        revision_requirements=payload.revision_requirements,
    )
    return ok(request, TaskDetail.from_state(state))


@router.get("/{task_id}/delivery", response_model=ApiResponse[DeliveryPackage])
async def get_delivery(
    task_id: str,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[DeliveryPackage]:
    package = await service.get_delivery(task_id)
    return ok(request, package)


@router.get("/{task_id}/delivery/export", response_class=Response)
async def export_delivery(
    task_id: str,
    service: ExecutionService = Depends(get_execution_service),
) -> Response:
    """导出待发布稿件的 Markdown 材料；导出不等于对外发布。"""

    package = await service.get_delivery(task_id)
    filename = package.export_filename or (
        f"{package.article_id}-v{package.article_version}.md"
    )
    return Response(
        content=render_delivery_markdown(package),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Not-Published": "true",
        },
    )


def render_delivery_markdown(package: DeliveryPackage) -> str:
    lines = [
        f"# {package.title or '（未提供标题）'}",
        "",
        f"> 任务 {package.task_id} · 稿件 {package.article_id} 第 "
        f"{package.article_version} 版 · 材料包 {package.package_id}",
        "",
        package.content or "（未提供正文）",
        "",
        "## 来源清单",
    ]
    if package.sources:
        for index, source in enumerate(package.sources, start=1):
            locator = getattr(source, "locator", None) or source.url or ""
            lines.append(
                f"{index}. [{source.source_id}] {source.title}"
                + (f" — {locator}" if locator else "")
            )
    else:
        lines.append("（无关联来源）")
    lines.extend(
        [
            "",
            "## 核查与检查结论",
            f"- 事实核查：{package.fact_check_summary or '（未提供）'}",
            f"- 专项检查：{package.special_check_summary or '（未提供）'}",
            "",
            "> 本文件为待发布材料，由用户复核后自行提交外部渠道；系统不执行对外发布。",
            "",
        ]
    )
    return "\n".join(lines)


@router.post("/{task_id}/delivery/confirm", response_model=ApiResponse[TaskDetail])
async def confirm_delivery(
    task_id: str,
    payload: DeliveryConfirmRequest,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[TaskDetail]:
    state = await service.confirm_delivery(task_id, confirmed=payload.confirmed)
    return ok(request, TaskDetail.from_state(state))


@router.get(
    "/{task_id}/events", response_model=ApiResponse[list[ExecutionLogEntry]]
)
async def list_task_events(
    task_id: str,
    request: Request,
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[list[ExecutionLogEntry]]:
    events = await service.list_events(task_id)
    return ok(request, events)


@router.get(
    "/{task_id}/reports/fact-check",
    response_model=ApiResponse[list[FactCheckReport]],
)
async def list_fact_check_reports(
    task_id: str,
    request: Request,
    version: int | None = Query(default=None, ge=1, description="按稿件版本过滤"),
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[list[FactCheckReport]]:
    reports = await service.list_fact_check_reports(task_id, version=version)
    return ok(request, reports)


@router.get(
    "/{task_id}/reports/special-check",
    response_model=ApiResponse[list[SpecialCheckReport]],
)
async def list_special_check_reports(
    task_id: str,
    request: Request,
    version: int | None = Query(default=None, ge=1, description="按稿件版本过滤"),
    service: ExecutionService = Depends(get_execution_service),
) -> ApiResponse[list[SpecialCheckReport]]:
    reports = await service.list_special_check_reports(task_id, version=version)
    return ok(request, reports)
