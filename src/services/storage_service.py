from __future__ import annotations

from functools import lru_cache
from io import BytesIO
from typing import BinaryIO

import boto3
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from src.config import Settings, get_settings


class StorageError(RuntimeError):
    """Lỗi khi thao tác với object storage."""


class StorageService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.bucket_name = settings.r2_bucket_name

        if not all(
            [
                settings.r2_account_id,
                settings.r2_access_key_id,
                settings.r2_secret_access_key,
                settings.r2_bucket_name,
            ]
        ):
            raise StorageError("Cloudflare R2 chưa được cấu hình đầy đủ")

        self.client: BaseClient = boto3.client(
            "s3",
            endpoint_url=(
                f"https://{settings.r2_account_id}"
                ".r2.cloudflarestorage.com"
            ),
            aws_access_key_id=settings.r2_access_key_id,
            aws_secret_access_key=settings.r2_secret_access_key,
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                retries={
                    "max_attempts": 3,
                    "mode": "standard",
                },
            ),
        )

    def check_connection(self) -> bool:
        try:
            self.client.head_bucket(Bucket=self.bucket_name)
            return True
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(
                "Không thể kết nối tới bucket Cloudflare R2"
            ) from exc

    def upload_file(
        self,
        *,
        file_obj: BinaryIO,
        object_key: str,
        content_type: str,
    ) -> str:
        try:
            self.client.upload_fileobj(
                Fileobj=file_obj,
                Bucket=self.bucket_name,
                Key=object_key,
                ExtraArgs={
                    "ContentType": content_type,
                },
            )
            return object_key
        except (BotoCoreError, ClientError) as exc:
            raise StorageError("Upload file lên R2 thất bại") from exc

    def download_file(self, object_key: str) -> bytes:
        """Tải nguyên file về bộ nhớ — dùng khi worker AI cần file thật trên đĩa để chạy STT
        (PhoWhisper đọc trực tiếp từ path, không nhận URL)."""
        try:
            buf = BytesIO()
            self.client.download_fileobj(
                Bucket=self.bucket_name,
                Key=object_key,
                Fileobj=buf,
            )
            return buf.getvalue()
        except (BotoCoreError, ClientError) as exc:
            raise StorageError("Không thể tải file từ R2") from exc

    def create_download_url(
        self,
        object_key: str,
        expires_in: int | None = None,
    ) -> str:
        try:
            return self.client.generate_presigned_url(
                ClientMethod="get_object",
                Params={
                    "Bucket": self.bucket_name,
                    "Key": object_key,
                },
                ExpiresIn=(
                    expires_in
                    or self.settings.r2_presigned_url_expire_seconds
                ),
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(
                "Không thể tạo URL tải file từ R2"
            ) from exc

    def delete_file(self, object_key: str) -> None:
        try:
            self.client.delete_object(
                Bucket=self.bucket_name,
                Key=object_key,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError("Xóa file trên R2 thất bại") from exc
    

@lru_cache
def get_storage_service() -> StorageService:
    return StorageService(get_settings())