from typing import Annotated, Literal

from pydantic import Field, SecretStr, StringConstraints, AfterValidator

from app.schemas.base import StrictModel

Username = Annotated[str, StringConstraints(
    strip_whitespace=True, to_lower=True, pattern=r"^[a-zA-Z0-9_.-]{3,64}$"
)]


def not_blank(value: SecretStr) -> SecretStr:
    if not value.get_secret_value().strip():
        raise ValueError("密码不能全为空白")
    return value


Password = Annotated[SecretStr, Field(min_length=8, max_length=128), AfterValidator(not_blank)]


class LoginRequest(StrictModel):
    username: Username
    password: SecretStr = Field(min_length=1, max_length=128)


class RegisterRequest(StrictModel):
    username: Username
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
    password: Password


class ChangePasswordRequest(StrictModel):
    old_password: SecretStr = Field(min_length=1, max_length=128)
    new_password: Password


class UserInfo(StrictModel):
    id: int
    username: str
    display_name: str
    role: Literal["user", "admin"]


class LoginResult(StrictModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserInfo
