from fastapi import APIRouter, HTTPException, status

from src.services.storage_service import (
    StorageError,
    get_storage_service,
)

router = APIRouter(
    prefix="/storage",
    tags=["storage"],
)


@router.get("/health")
def storage_health() -> dict[str, str]:
    try:
        storage = get_storage_service()
        storage.check_connection()

        return {
            "status": "ok",
            "bucket": storage.bucket_name,
        }
    except StorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
