from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.application.use_cases.manage_memory import ManageMemoryUseCase
from app.presentation.api.dependencies import get_manage_memory_use_case
from app.presentation.api.schemas.memory import (
    MemoryFactCreate,
    MemoryFactPinUpdate,
    MemoryFactResponse,
    MemoryListResponse,
)

router = APIRouter(prefix="/memory", tags=["Memory"])


@router.get("", response_model=MemoryListResponse)
@router.get("/", response_model=MemoryListResponse, include_in_schema=False)
async def list_memory_facts(
    category: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    use_case: ManageMemoryUseCase = Depends(get_manage_memory_use_case),
) -> MemoryListResponse:
    facts = await use_case.list_facts(category=category, limit=limit)
    items = [MemoryFactResponse.model_validate(f) for f in facts]
    return MemoryListResponse(total=len(items), facts=items)


@router.post("", response_model=MemoryFactResponse, status_code=status.HTTP_201_CREATED)
@router.post(
    "/",
    response_model=MemoryFactResponse,
    status_code=status.HTTP_201_CREATED,
    include_in_schema=False,
)
async def create_or_update_memory_fact(
    payload: MemoryFactCreate,
    use_case: ManageMemoryUseCase = Depends(get_manage_memory_use_case),
) -> MemoryFactResponse:
    try:
        fact = await use_case.save_fact(
            category=payload.category,
            key=payload.key,
            content=payload.content,
            importance=payload.importance,
            is_pinned=payload.is_pinned,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return MemoryFactResponse.model_validate(fact)


@router.patch("/{key}/pin", response_model=MemoryFactResponse)
async def toggle_memory_fact_pin(
    key: str,
    payload: MemoryFactPinUpdate,
    use_case: ManageMemoryUseCase = Depends(get_manage_memory_use_case),
) -> MemoryFactResponse:
    try:
        fact = await use_case.set_pinned(key=key, is_pinned=payload.is_pinned)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    if fact is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"El recuerdo con key='{key}' no existe.",
        )
    return MemoryFactResponse.model_validate(fact)


@router.delete("/{fact_id}")
async def delete_memory_fact(
    fact_id: int,
    use_case: ManageMemoryUseCase = Depends(get_manage_memory_use_case),
) -> dict[str, bool | int]:
    deleted = await use_case.delete_fact(fact_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"El recuerdo con id={fact_id} no existe.",
        )
    return {"deleted": True, "id": fact_id}
