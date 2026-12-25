from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import AppError, NotFoundError
from app.services.auth_service import AuthService, Identity, unauthorized

bearer = HTTPBearer(auto_error=False)


def auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


async def current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    auth: AuthService = Depends(auth_service),
) -> Identity:
    if not credentials:
        raise unauthorized()
    return await auth.identify(bearer=credentials.credentials)


async def task_access(request: Request, identity: Identity = Depends(current_user)) -> None:
    task_id = request.path_params.get("task_id")
    if task_id is None:
        return
    owner = await request.app.state.task_service.owner_id(task_id)
    if owner == identity.user.id:
        return
    if identity.user.role != "admin":
        raise NotFoundError()
    if request.method != "GET":
        raise AppError(1003, "管理员仅可查看其他用户的任务", 403)


async def demo_access(request: Request, identity: Identity = Depends(current_user)) -> None:
    if request.app.state.settings.environment != "development":
        raise NotFoundError()
    task_id = request.path_params.get("task_id")
    if task_id and request.app.state.demo_service.owner_id(task_id) != identity.user.id:
        raise NotFoundError()
