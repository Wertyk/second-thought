"""Demo controls, event ingestion, agent turns and evaluation."""

from fastapi import APIRouter

from second_thought.application import dto
from second_thought.interfaces.http.deps import EngineDep

router = APIRouter(prefix="/api", responses={503: {"model": dto.ErrorResponse}})
NOT_FOUND: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {404: {"model": dto.ErrorResponse}}
ACTION_ERRORS: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {
    **NOT_FOUND,
    409: {"model": dto.ErrorResponse},
}


@router.get("/meta", response_model=dto.MetaResponse)
async def meta(engine: EngineDep) -> dto.MetaResponse:
    return engine.meta()


@router.post("/session/reset", response_model=dto.ResetResponse)
async def reset_session(engine: EngineDep) -> dto.ResetResponse:
    return engine.reset()


@router.post(
    "/clock", response_model=dto.ClockResponse, responses={409: {"model": dto.ErrorResponse}}
)
async def clock(body: dto.ClockRequest, engine: EngineDep) -> dto.ClockResponse:
    return engine.clock(body)


@router.post("/events", response_model=dto.EventResponse, responses=NOT_FOUND)
async def ingest(body: dto.EventRequest, engine: EngineDep) -> dto.EventResponse:
    return engine.ingest(body)


@router.post("/events/batch", response_model=dto.BatchEventResponse, responses=NOT_FOUND)
async def ingest_batch(body: dto.BatchEventRequest, engine: EngineDep) -> dto.BatchEventResponse:
    return engine.ingest_batch(body)


@router.post("/chat/turn", response_model=dto.ChatTurnResponse, responses=NOT_FOUND)
async def chat_turn(body: dto.ChatTurnRequest, engine: EngineDep) -> dto.ChatTurnResponse:
    return engine.chat_turn(body)


@router.post("/actions/{id}/resume", response_model=dto.Action, responses=ACTION_ERRORS)
async def resume_action(id: str, engine: EngineDep) -> dto.Action:
    return engine.resume(id)


@router.post("/actions/{id}/cancel", response_model=dto.Action, responses=ACTION_ERRORS)
async def cancel_action(id: str, engine: EngineDep) -> dto.Action:
    return engine.cancel(id)


@router.post("/verify/{tool}", response_model=dto.VerifyResponse, responses=NOT_FOUND)
async def verify(
    tool: dto.LookupTool, body: dto.VerifyRequest, engine: EngineDep
) -> dto.VerifyResponse:
    return engine.verify(tool, body)


@router.get("/sor", response_model=dto.SoRResponse)
async def sor(engine: EngineDep) -> dto.SoRResponse:
    return engine.sor()


@router.post("/sor", response_model=dto.SoRRecord, responses=NOT_FOUND)
async def set_sor(body: dto.SoRRecord, engine: EngineDep) -> dto.SoRRecord:
    return engine.set_sor(body)


@router.get("/calibration", response_model=dto.CalibrationResponse)
async def calibration(engine: EngineDep) -> dto.CalibrationResponse:
    return engine.calibration()


@router.get("/eval/results", response_model=dto.EvalResultsResponse)
async def eval_results(engine: EngineDep) -> dto.EvalResultsResponse:
    return engine.eval_results()


@router.get("/judgments", response_model=dto.JudgmentsResponse, responses=NOT_FOUND)
async def judgments(engine: EngineDep, subject: str | None = None) -> dto.JudgmentsResponse:
    return engine.judgments(subject)
