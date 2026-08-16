"""Dọn dữ liệu smoke test PR3 của tính năng hợp đồng.

Mặc định chỉ xem trước. Truyền ``--confirm`` để xoá R2 trước rồi xoá các mẫu trong
``contract_templates``; các bảng con được Postgres tự xoá qua FK cascade.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import bindparam, text  # noqa: E402

from src.db.session import Session, SessionLocal  # noqa: E402
from src.services.storage_service import (  # noqa: E402
    StorageService,
    get_storage_service,
)

TEMPLATE_IDS = (
    uuid.UUID("87a80b89-50f5-4ae1-ba1d-a892e75bb11d"),
    uuid.UUID("a166e49e-a661-4399-8cca-f561ed343ad5"),
    uuid.UUID("ddddb13f-f682-4cff-9d9f-745be5639755"),
    uuid.UUID("bc6c875a-d842-4179-831e-38f77bb574af"),
    uuid.UUID("26d71b87-e9e2-4446-9ca6-af553fd5d8cc"),
    uuid.UUID("22928284-6391-4e87-9931-85ed278300b2"),
    uuid.UUID("fe68a58f-7011-4df5-bdea-ca70f77535a2"),
    uuid.UUID("0ceb6e16-0724-47dd-a0ce-227ca09f824a"),
)


@dataclass(frozen=True, slots=True)
class CleanupPreview:
    template_ids_found: tuple[uuid.UUID, ...]
    filled_document_ids: tuple[uuid.UUID, ...]
    object_keys: tuple[str, ...]
    table_counts: dict[str, int]


class ContractSmokeTestDataCleanup:
    __slots__ = ("db",)

    def __init__(self, db: Session) -> None:
        self.db = db

    def preview(self) -> CleanupPreview:
        template_rows = self.db.execute(
            text(
                """
                SELECT id, storage_object_key
                FROM contract_templates
                WHERE id IN :template_ids
                ORDER BY id
                """
            ).bindparams(bindparam("template_ids", expanding=True)),
            {"template_ids": TEMPLATE_IDS},
        ).all()
        filled_rows = self.db.execute(
            text(
                """
                SELECT id, exported_object_key
                FROM filled_documents
                WHERE template_id IN :template_ids
                ORDER BY id
                """
            ).bindparams(bindparam("template_ids", expanding=True)),
            {"template_ids": TEMPLATE_IDS},
        ).all()

        template_ids_found = tuple(row.id for row in template_rows)
        filled_document_ids = tuple(row.id for row in filled_rows)
        object_keys = tuple(
            key
            for key in (
                *(row.storage_object_key for row in template_rows),
                *(row.exported_object_key for row in filled_rows),
            )
            if key
        )

        table_counts = {
            "contract_templates": len(template_rows),
            "template_fields": self._count(
                "SELECT count(*) FROM template_fields WHERE template_id IN :template_ids"
            ),
            "filled_documents": len(filled_rows),
            "filled_document_fields": self._count(
                """
                SELECT count(*)
                FROM filled_document_fields
                WHERE filled_document_id IN (
                    SELECT id FROM filled_documents WHERE template_id IN :template_ids
                )
                """
            ),
            "filled_document_field_candidates": self._count(
                """
                SELECT count(*)
                FROM filled_document_field_candidates
                WHERE filled_document_field_id IN (
                    SELECT fdf.id
                    FROM filled_document_fields AS fdf
                    JOIN filled_documents AS fd ON fd.id = fdf.filled_document_id
                    WHERE fd.template_id IN :template_ids
                )
                """
            ),
        }
        return CleanupPreview(
            template_ids_found=template_ids_found,
            filled_document_ids=filled_document_ids,
            object_keys=object_keys,
            table_counts=table_counts,
        )

    def delete(self, preview: CleanupPreview, storage: StorageService) -> None:
        if not preview.template_ids_found:
            print("Không có gì để dọn.")
            return

        deleted_object_count = 0
        for object_key in preview.object_keys:
            storage.delete_file(object_key)
            deleted_object_count += 1

        result = self.db.execute(
            text("DELETE FROM contract_templates WHERE id IN :template_ids").bindparams(
                bindparam("template_ids", expanding=True)
            ),
            {"template_ids": TEMPLATE_IDS},
        )
        self.db.commit()
        print("\nĐã xoá thật:")
        print(f"  contract_templates: {result.rowcount}")
        print(f"  filled_documents: {preview.table_counts['filled_documents']}")
        print(f"  R2 objects: {deleted_object_count}")

    def _count(self, sql: str) -> int:
        statement = text(sql).bindparams(bindparam("template_ids", expanding=True))
        return int(self.db.scalar(statement, {"template_ids": TEMPLATE_IDS}) or 0)


def print_preview(preview: CleanupPreview, *, confirm: bool) -> None:
    mode = "CONFIRM — sẽ xoá thật" if confirm else "DRY-RUN — không xoá dữ liệu"
    print(mode)
    print("\n8 contract_template UUID được nhắm tới:")
    for template_id in TEMPLATE_IDS:
        suffix = "" if template_id in preview.template_ids_found else " (không tìm thấy)"
        print(f"  {template_id}{suffix}")

    print("\nSố dòng liên quan sẽ bị xoá qua cascade:")
    for table_name, count in preview.table_counts.items():
        print(f"  {table_name}: {count}")

    print("\nfilled_document UUID:")
    if preview.filled_document_ids:
        for document_id in preview.filled_document_ids:
            print(f"  {document_id}")
    else:
        print("  (không có)")

    print("\nR2 object key:")
    if preview.object_keys:
        for object_key in preview.object_keys:
            print(f"  {object_key}")
    else:
        print("  (không có)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Xoá thật các R2 object rồi xoá contract_templates (mặc định: dry-run).",
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        cleanup = ContractSmokeTestDataCleanup(db)
        preview = cleanup.preview()
        print_preview(preview, confirm=args.confirm)
        if args.confirm:
            cleanup.delete(preview, get_storage_service())
        else:
            print("\nKhông có dữ liệu nào bị thay đổi. Chạy lại với --confirm để xoá thật.")
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
