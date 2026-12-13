"""Change live model access for the current signed visitor session."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import ConfigDict, Field, SecretStr, ValidationError

from second_thought.application import dto
from second_thought.bootstrap import JudgeThrottled
from second_thought.interfaces.http.deps import (
    ENGINE_ERRORS,
    WRITE_ERRORS,
    request_runtime,
    request_session,
    visitor_ip,
)
from second_thought.interfaces.http.sessions import JUDGE_SESSION

router = APIRouter(
    responses={
        **ENGINE_ERRORS,
        **WRITE_ERRORS,
        403: {"model": dto.ErrorResponse},
        404: {"model": dto.ErrorResponse},
        415: {"model": dto.ErrorResponse},
    }
)


class JudgeCredentials(dto.Contract):
    model_config = ConfigDict(hide_input_in_errors=True)
    login: str = Field(repr=False)
    password: SecretStr = Field(repr=False)


class JudgeStatus(dto.Contract):
    judge_sign_in_available: bool
    is_judge: bool


@router.post(
    JUDGE_SESSION,
    responses={400: {"model": dto.ErrorResponse}, 401: {"model": dto.ErrorResponse}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": JudgeCredentials.model_json_schema()}},
        }
    },
)
async def judge_sign_in(request: Request) -> JudgeStatus:
    sandbox = request_runtime(request).sandbox
    session = request_session(request)
    if sandbox is None or sandbox.judge_sign_in is None or session is None:
        raise HTTPException(404, "Not found")
    # FastAPI's default request validation can include the submitted input in a 422.
    try:
        body = JudgeCredentials.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(400, "Invalid sign-in request.") from None
    try:
        accepted = sandbox.judge_sign_in.check(
            visitor_ip(request),
            body.login,
            body.password.get_secret_value(),
            now=sandbox.now().timestamp(),
        )
    except JudgeThrottled as error:
        raise HTTPException(
            429,
            "Too many attempts. Try again in a few minutes.",
            headers={"Retry-After": str(error.retry_after)},
        ) from None
    if not accepted:
        raise HTTPException(401, "Login or password is incorrect.")
    session.budget.is_judge = True
    return JudgeStatus(judge_sign_in_available=True, is_judge=True)


@router.delete(JUDGE_SESSION)
def judge_sign_out(request: Request) -> JudgeStatus:
    session = request_session(request)
    if session is None or not session.budget.judge_available:
        raise HTTPException(404, "Not found")
    session.budget.is_judge = False
    return JudgeStatus(judge_sign_in_available=True, is_judge=False)
