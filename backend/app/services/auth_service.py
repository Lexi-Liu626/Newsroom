import asyncio
import hashlib
import secrets
import time
from collections import deque
from dataclasses import dataclass
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import AppError, ConflictError
from app.models.user import AuthSession, User
from app.schemas.auth import ChangePasswordRequest, LoginRequest, LoginResult, RegisterRequest, UserInfo

LIFETIME = 8 * 3600
HASHER = PasswordHasher(memory_cost=19456, time_cost=2, parallelism=1)
DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))


def unauthorized() -> AppError:
    return AppError(1002, "请重新登录", 401)


def digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def matches(encoded: str, password: str) -> bool:
    try:
        return HASHER.verify(encoded, password)
    except VerifyMismatchError:
        return False


@dataclass(frozen=True)
class Identity:
    user: UserInfo
    session_id: str
    expires_at: int


class AuthService:
    def __init__(self, factory: async_sessionmaker[AsyncSession], settings: Settings):
        self.factory = factory
        secret = settings.jwt_secret
        if not secret and settings.environment in {"development", "test"}:
            self.key = secrets.token_bytes(32)
        elif secret and len(secret.get_secret_value().encode()) >= 32:
            self.key = secret.get_secret_value().encode()
        else:
            raise RuntimeError("请为 JWT_SECRET 配置至少 32 字节的独立随机密钥")
        self.attempts: dict[str, deque[float]] = {}
        self.workers = asyncio.Semaphore(4)

    def limit(self, address: str) -> None:
        now = time.monotonic()
        if len(self.attempts) >= 1024:
            self.attempts = {k: v for k, v in self.attempts.items() if v[-1] > now - 60}
        attempts = self.attempts.setdefault(address, deque())
        while attempts and attempts[0] <= now - 60:
            attempts.popleft()
        if len(attempts) >= 20:
            raise AppError(1004, "请求过于频繁，请稍后再试", 429)
        attempts.append(now)

    async def register(self, payload: RegisterRequest) -> UserInfo:
        async with self.workers:
            encoded = await asyncio.to_thread(HASHER.hash, payload.password.get_secret_value())
        user = User(username=payload.username, display_name=payload.display_name, password_hash=encoded)
        try:
            async with self.factory.begin() as db:
                db.add(user)
        except IntegrityError as exc:
            raise ConflictError("该用户名已被使用") from exc
        return UserInfo.model_validate(user, from_attributes=True)

    def result(self, identity: Identity) -> LoginResult:
        token = jwt.encode({
            "sub": str(identity.user.id), "jti": identity.session_id, "exp": identity.expires_at,
        }, self.key, algorithm="HS256")
        return LoginResult(access_token=token, user=identity.user,
                           expires_in=max(0, identity.expires_at - int(time.time())))

    async def login(self, payload: LoginRequest) -> tuple[LoginResult, str]:
        async with self.factory() as db:
            user = await db.scalar(select(User).where(User.username == payload.username))
        async with self.workers:
            valid = await asyncio.to_thread(
                matches, user.password_hash if user else DUMMY_HASH, payload.password.get_secret_value()
            )
        if not user or not valid or not user.is_active:
            raise AppError(1002, "用户名或密码错误，或账号不可用", 401)
        raw = secrets.token_urlsafe(32)
        now = int(time.time())
        session = AuthSession(id=uuid4().hex, user_id=user.id, restore_digest=digest(raw),
                              password_version=user.password_version, expires_at=now + LIFETIME)
        async with self.factory.begin() as db:
            await db.execute(delete(AuthSession).where(AuthSession.expires_at <= now))
            db.add(session)
        info = UserInfo.model_validate(user, from_attributes=True)
        return self.result(Identity(info, session.id, session.expires_at)), raw

    async def identify(self, *, bearer: str = "", restore: str = "") -> Identity:
        if bearer:
            try:
                claims = jwt.decode(bearer, self.key, algorithms=["HS256"],
                                    options={"require": ["sub", "jti", "exp"]})
                condition = AuthSession.id == claims["jti"]
            except jwt.InvalidTokenError as exc:
                raise unauthorized() from exc
        elif restore:
            condition = AuthSession.restore_digest == digest(restore)
        else:
            raise unauthorized()
        async with self.factory() as db:
            row = (await db.execute(
                select(AuthSession, User).join(User).where(
                    condition, AuthSession.expires_at > int(time.time()), User.is_active.is_(True),
                    AuthSession.password_version == User.password_version,
                )
            )).first()
        if not row or (bearer and claims["sub"] != str(row.User.id)):
            raise unauthorized()
        session, user = row
        return Identity(UserInfo.model_validate(user, from_attributes=True), session.id, session.expires_at)

    async def logout(self, identity: Identity) -> None:
        async with self.factory.begin() as db:
            await db.execute(delete(AuthSession).where(AuthSession.id == identity.session_id))

    async def change_password(self, identity: Identity, payload: ChangePasswordRequest) -> None:
        async with self.factory() as db:
            user = await db.get(User, identity.user.id)
        old = payload.old_password.get_secret_value()
        new = payload.new_password.get_secret_value()
        async with self.workers:
            if not user or not await asyncio.to_thread(matches, user.password_hash, old):
                raise AppError(1001, "原密码错误")
            if new == old:
                raise AppError(1001, "新密码不能与原密码相同")
            encoded = await asyncio.to_thread(HASHER.hash, new)
        async with self.factory.begin() as db:
            changed = await db.execute(update(User).where(
                User.id == user.id, User.password_version == user.password_version,
                User.id.in_(select(AuthSession.user_id).where(AuthSession.id == identity.session_id)),
            ).values(password_hash=encoded, password_version=user.password_version + 1))
            if changed.rowcount != 1:
                raise unauthorized()
            await db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
