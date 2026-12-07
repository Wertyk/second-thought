"""Demo controls, event ingestion, agent turns and evaluation."""

from fastapi import APIRouter, Request

from second_thought.application import dto
from second_thought.interfaces.http.deps import (
    ENGINE_ERRORS,
    WRITE_ERRORS,
    EngineDep,
    check_batch_quota,
    check_message_lengths,
    get_engine,
    request_runtime,
    request_session,
)

router = APIRouter(prefix="/api", responses=ENGINE_ERRORS)
NOT_FOUND: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {404: {"model": dto.ErrorResponse}}
_NOT_FOUND_WRITE = {**NOT_FOUND, **WRITE_ERRORS}


@router.get("/meta", response_model=dto.MetaResponse)
def meta(request: Request) -> dto.MetaResponse:
    sandbox = request_runtime(request).sandbox
    if sandbox is not None and request_session(request) is None:
        return sandbox.initial_meta()
    return get_engine(request).meta()


@router.post("/session/reset", response_model=dto.ResetResponse, responses=WRITE_ERRORS)
def reset_session(request: Request, engine: EngineDep) -> dto.ResetResponse:
    sandbox = request_runtime(request).sandbox
    session = request_session(request)
    if sandbox is not None and session is not None:
        meta = sandbox.pool.reset(session).meta()
        return dto.ResetResponse(now=meta.now, customers=meta.customers)
    result = engine.reset()
    request_runtime(request).clear_fake_reports()
    return result


@router.post("/clock", response_model=dto.ClockResponse, responses=WRITE_ERRORS)
def clock(body: dto.ClockRequest, engine: EngineDep) -> dto.ClockResponse:
    return engine.clock(body)


@router.post("/events", response_model=dto.EventResponse, responses=_NOT_FOUND_WRITE)
def ingest(body: dto.EventRequest, engine: EngineDep, request: Request) -> dto.EventResponse:
    check_message_lengths(request, body.text)
    return engine.ingest(body)


@router.post("/events/batch", response_model=dto.BatchEventResponse, responses=_NOT_FOUND_WRITE)
def ingest_batch(
    body: dto.BatchEventRequest, engine: EngineDep, request: Request
) -> dto.BatchEventResponse:
    check_message_lengths(request, *(event.text for event in body.events))
    check_batch_quota(request, len(body.events))
    return engine.ingest_batch(body)


@router.post("/chat/turn", response_model=dto.ChatTurnResponse, responses=_NOT_FOUND_WRITE)
def chat_turn(
    body: dto.ChatTurnRequest, engine: EngineDep, request: Request
) -> dto.ChatTurnResponse:
    check_message_lengths(request, body.text)
    return engine.chat_turn(body)


@router.post("/actions/{id}/resume", response_model=dto.Action, responses=_NOT_FOUND_WRITE)
def resume_action(id: str, engine: EngineDep) -> dto.Action:
    return engine.resume(id)


@router.post("/actions/{id}/cancel", response_model=dto.Action, responses=_NOT_FOUND_WRITE)
def cancel_action(id: str, engine: EngineDep) -> dto.Action:
    return engine.cancel(id)


@router.post("/verify/{tool}", response_model=dto.VerifyResponse, responses=_NOT_FOUND_WRITE)
def verify(tool: dto.LookupTool, body: dto.VerifyRequest, engine: EngineDep) -> dto.VerifyResponse:
    return engine.verify(tool, body)


@router.get("/sor", response_model=dto.SoRResponse)
def sor(engine: EngineDep) -> dto.SoRResponse:
    return engine.sor()


@router.post("/sor", response_model=dto.SoRRecord, responses=_NOT_FOUND_WRITE)
def set_sor(body: dto.SoRRecord, engine: EngineDep) -> dto.SoRRecord:
    return engine.set_sor(body)


@router.get("/calibration", response_model=dto.CalibrationResponse)
def calibration(request: Request) -> dto.CalibrationResponse:
    runtime = request_runtime(request)
    if runtime.sandbox is not None and request_session(request) is None:
        return runtime.published_calibration()
    return get_engine(request).calibration()


@router.get("/eval/results", response_model=dto.EvalResultsResponse)
def eval_results(request: Request) -> dto.EvalResultsResponse:
    runtime = request_runtime(request)
    if runtime.sandbox is not None:
        return runtime.published_results()
    return get_engine(request).eval_results()


@router.get("/judgments", response_model=dto.JudgmentsResponse, responses=NOT_FOUND)
def judgments(engine: EngineDep, subject: str | None = None) -> dto.JudgmentsResponse:
    return engine.judgments(subject)
