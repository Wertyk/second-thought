"""Reliance receipts, erasure receipts and signature verification."""

from fastapi import APIRouter

from second_thought.application import dto
from second_thought.interfaces.http.deps import ENGINE_ERRORS, WRITE_ERRORS, EngineDep

router = APIRouter(tags=["receipts"], responses=ENGINE_ERRORS)
NOT_FOUND: dict[int | str, dict[str, type[dto.ErrorResponse]]] = {404: {"model": dto.ErrorResponse}}


@router.get("/api/receipts/{id}", response_model=dto.Receipt, responses=NOT_FOUND)
def receipt(id: str, engine: EngineDep) -> dto.Receipt:
    return engine.receipt(id)


@router.post(
    "/api/receipts/verify", response_model=dto.VerifyReceiptResponse, responses=WRITE_ERRORS
)
def verify_receipt(body: dto.VerifyReceiptRequest, engine: EngineDep) -> dto.VerifyReceiptResponse:
    return engine.verify_receipt(body)


@router.get("/.well-known/second-thought-signing-key", response_model=dto.SigningKey)
def signing_key(engine: EngineDep) -> dto.SigningKey:
    return engine.signing_key()


@router.post(
    "/api/leak-probe", response_model=dto.LeakProbeResponse, responses={**NOT_FOUND, **WRITE_ERRORS}
)
def leak_probe(body: dto.LeakProbeRequest, engine: EngineDep) -> dto.LeakProbeResponse:
    return engine.leak_probe(body)


@router.get("/api/leak-probe", response_model=dto.LeakProbeResponse, responses=NOT_FOUND)
async def read_leak_probe(
    subject: dto.NonEmpty, engine: EngineDep, receipt_id: dto.NonEmpty | None = None
) -> dto.LeakProbeResponse:
    return engine.leak_probe(dto.LeakProbeRequest(subject=subject, receipt_id=receipt_id))
