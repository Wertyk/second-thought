"""Reliance receipts, erasure receipts and signature verification."""

from fastapi import APIRouter, Request

from second_thought.application import dto
from second_thought.interfaces.http.deps import (
    ENGINE_ERRORS,
    WRITE_ERRORS,
    EngineDep,
    get_engine,
    request_runtime,
)

router = APIRouter(tags=["receipts"], responses=ENGINE_ERRORS)
NOT_FOUND: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {404: {"model": dto.ErrorResponse}}


@router.get("/api/receipts/{id}", response_model=dto.Receipt, responses=NOT_FOUND)
def receipt(id: str, engine: EngineDep, include_transcript: bool = False) -> dto.Receipt:
    return engine.receipt(id, include_transcript=include_transcript)


@router.post(
    "/api/receipts/verify", response_model=dto.VerifyReceiptResponse, responses=WRITE_ERRORS
)
def verify_receipt(body: dto.VerifyReceiptRequest, engine: EngineDep) -> dto.VerifyReceiptResponse:
    return engine.verify_receipt(body)


@router.get("/.well-known/second-thought-signing-key", response_model=dto.SigningKey)
def signing_key(request: Request) -> dto.SigningKey:
    sandbox = request_runtime(request).sandbox
    if sandbox is not None:
        return sandbox.signer.public_key
    return get_engine(request).signing_key()


@router.post(
    "/api/leak-probe", response_model=dto.LeakProbeResponse, responses={**NOT_FOUND, **WRITE_ERRORS}
)
def leak_probe(
    body: dto.LeakProbeRequest, engine: EngineDep, request: Request
) -> dto.LeakProbeResponse:
    return request_runtime(request).probe_report(engine, body, run=True)


@router.get("/api/leak-probe", response_model=dto.LeakProbeResponse, responses=NOT_FOUND)
def read_leak_probe(
    subject: dto.NonEmpty,
    engine: EngineDep,
    request: Request,
    receipt_id: dto.NonEmpty | None = None,
) -> dto.LeakProbeResponse:
    body = dto.LeakProbeRequest(subject=subject, receipt_id=receipt_id)
    return request_runtime(request).probe_report(engine, body)
