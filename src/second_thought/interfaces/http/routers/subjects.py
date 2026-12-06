"""Memory inspection and subject operations."""

from typing import Annotated

from fastapi import APIRouter, Query

from second_thought.application import dto
from second_thought.interfaces.http.deps import EngineDep

router = APIRouter(
    prefix="/api/subjects/{id}",
    tags=["subjects"],
    responses={404: {"model": dto.ErrorResponse}, 503: {"model": dto.ErrorResponse}},
)


@router.get("/inspector", response_model=dto.InspectorResponse)
async def inspector(
    id: str, query: Annotated[dto.InspectorQuery, Query()], engine: EngineDep
) -> dto.InspectorResponse:
    return engine.inspector(id, query)


@router.get("/beliefs/{attr}", response_model=dto.BeliefResponse)
async def belief(id: str, attr: str, engine: EngineDep) -> dto.BeliefResponse:
    return engine.belief(id, attr)


@router.post(
    "/beliefs/{attr}/confirm",
    response_model=dto.FeedbackResponse,
    responses={409: {"model": dto.ErrorResponse}},
)
async def confirm(
    id: str, attr: str, engine: EngineDep, body: dto.ConfirmRequest | None = None
) -> dto.FeedbackResponse:
    return engine.confirm(id, attr, body if body is not None else dto.ConfirmRequest())


@router.post(
    "/beliefs/{attr}/correct",
    response_model=dto.FeedbackResponse,
    responses={409: {"model": dto.ErrorResponse}},
)
async def correct(
    id: str, attr: str, body: dto.CorrectRequest, engine: EngineDep
) -> dto.FeedbackResponse:
    return engine.correct(id, attr, body)


@router.post("/forget/preview", response_model=dto.ForgetPreview)
async def forget_preview(id: str, body: dto.ForgetRequest, engine: EngineDep) -> dto.ForgetPreview:
    return engine.forget_preview(id, body)


@router.post("/forget", response_model=dto.ForgetResponse)
async def forget(id: str, body: dto.ForgetRequest, engine: EngineDep) -> dto.ForgetResponse:
    return engine.forget(id, body)


@router.post("/restrict", response_model=dto.RestrictionResponse)
async def restrict(
    id: str, body: dto.RestrictRequest, engine: EngineDep
) -> dto.RestrictionResponse:
    return engine.restrict(id, body)


@router.delete("/restrict/{rid}", response_model=dto.RestrictionResponse)
async def lift_restriction(id: str, rid: str, engine: EngineDep) -> dto.RestrictionResponse:
    return engine.lift_restriction(id, rid)


@router.post("/consent/{req}", response_model=dto.ConsentResponse)
async def consent(
    id: str, req: str, body: dto.ConsentRequest, engine: EngineDep
) -> dto.ConsentResponse:
    return engine.consent(id, req, body)


@router.get("/graph", response_model=dto.GraphResponse)
async def graph(
    id: str, query: Annotated[dto.GraphQuery, Query()], engine: EngineDep
) -> dto.GraphResponse:
    return engine.graph(id, query)


@router.get("/asof", response_model=dto.AsOfResponse)
async def as_of(
    id: str, query: Annotated[dto.AsOfQuery, Query()], engine: EngineDep
) -> dto.AsOfResponse:
    return engine.as_of(id, query)


@router.get("/actions", response_model=dto.ActionsResponse)
async def actions(id: str, engine: EngineDep) -> dto.ActionsResponse:
    return engine.actions(id)
