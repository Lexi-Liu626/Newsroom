from fastapi import APIRouter, Depends, Request, Response

from app.api.auth import auth_service, current_user
from app.api.response import ok
from app.core.errors import AppError
from app.schemas.api import ApiResponse
from app.schemas.auth import ChangePasswordRequest, LoginRequest, LoginResult, RegisterRequest, UserInfo
from app.services.auth_service import AuthService, Identity, LIFETIME

COOKIE = "newsroom_restore"


def check_origin(request: Request, response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"
    if request.method == "GET":
        return
    origin = request.headers.get("origin")
    if origin and origin not in request.app.state.settings.cors_origins and origin != str(request.base_url).rstrip("/"):
        raise AppError(1003, "不允许的请求来源", 403)
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise AppError(1003, "不允许跨站访问", 403)


router = APIRouter(prefix="/auth", tags=["auth"], dependencies=[Depends(check_origin)])


def limited_auth(request: Request, auth: AuthService = Depends(auth_service)) -> AuthService:
    auth.limit(request.client.host if request.client else "local")
    return auth


def cookie_path(request: Request) -> str:
    return request.app.state.settings.api_prefix + "/auth"


@router.post("/register", status_code=201)
async def register(payload: RegisterRequest, request: Request,
                   auth: AuthService = Depends(limited_auth)) -> ApiResponse[UserInfo]:
    return ok(request, await auth.register(payload), message="注册成功")


@router.post("/login")
async def login(payload: LoginRequest, request: Request, response: Response,
                auth: AuthService = Depends(limited_auth)) -> ApiResponse[LoginResult]:
    result, raw = await auth.login(payload)
    response.set_cookie(
        COOKIE, raw, max_age=LIFETIME, path=cookie_path(request), httponly=True, samesite="strict",
        secure=request.url.scheme == "https" or request.app.state.settings.environment not in {"development", "test"},
    )
    return ok(request, result)


@router.post("/restore")
async def restore(request: Request, auth: AuthService = Depends(auth_service)) -> ApiResponse[LoginResult]:
    if request.headers.get("X-Newsroom-Request") != "restore":
        raise AppError(1003, "缺少会话恢复请求标识", 403)
    identity = await auth.identify(restore=request.cookies.get(COOKIE, ""))
    return ok(request, auth.result(identity))


@router.get("/me")
async def me(request: Request, identity: Identity = Depends(current_user)) -> ApiResponse[UserInfo]:
    return ok(request, identity.user)


@router.post("/logout")
async def logout(request: Request, response: Response, identity: Identity = Depends(current_user),
                 auth: AuthService = Depends(auth_service)) -> ApiResponse[None]:
    await auth.logout(identity)
    response.delete_cookie(COOKIE, path=cookie_path(request))
    return ok(request, None, message="已退出登录")


@router.post("/change-password")
async def change_password(
    payload: ChangePasswordRequest, request: Request, response: Response,
    identity: Identity = Depends(current_user), auth: AuthService = Depends(limited_auth),
) -> ApiResponse[None]:
    await auth.change_password(identity, payload)
    response.delete_cookie(COOKIE, path=cookie_path(request))
    return ok(request, None, message="密码已修改，请重新登录")
