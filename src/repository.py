"""Soundcheck data access: domain logic over Google storage."""

import logging
import os
import threading
from collections.abc import Iterator
from datetime import date, datetime, timezone

from auth import normalize_kerberos
from imaging import PROCESSOR_VERSION, optimize_image
from inventory import apply_image_urls, parse_inventory_rows
from storage import GcsStorage, GoogleStorage, StorageError
from storage.gcs import gcs_images_base_url, read_images_version
from transactions import (
    ItemState,
    TransactionError,
    apply_action_to_state,
    local_today,
    parse_transaction_rows,
    replay_actions,
    replay_all_items,
    row_to_sheet_values,
    validate_and_normalize_row,
)

logger = logging.getLogger(__name__)

_repository: "SoundcheckRepository | None" = None


def _normalize_drive_id(value: str) -> str:
    value = value.strip()
    if "/folders/" in value:
        return value.split("/folders/", 1)[1].split("/")[0].split("?")[0]
    return value


def _parse_admin_rows(values: list[list[str]]) -> frozenset[str]:
    """Return the kerberos names listed in the Admins tab."""
    headers = [header.strip().lower() for header in values[0]] if values else []
    admins: set[str] = set()
    if "kerberos" in headers:
        column = headers.index("kerberos")
        for line_number, row in enumerate(values[1:], start=2):
            raw = row[column].strip() if column < len(row) else ""
            if not raw:
                continue
            kerberos = normalize_kerberos(raw)
            if kerberos is None:
                logger.warning("Admins tab line %d is not a kerberos", line_number)
                continue
            admins.add(kerberos)
    if not admins:
        logger.warning("Admins tab lists no admins; nobody can use /admin pages")
    return frozenset(admins)


def _needs_upload(drive_file: dict, gcs_object: dict[str, str] | None) -> bool:
    if gcs_object is None:
        return True

    # Compare against the source identity recorded when the image was last
    # processed, not the GCS content hash: recompression changes the stored
    # bytes, so a content-hash compare would re-upload every image forever.
    drive_md5 = drive_file.get("md5Checksum") or ""
    stored_source_md5 = gcs_object.get("source_md5") or ""
    stored_proc_version = gcs_object.get("proc_version") or ""

    if not drive_md5:
        # Drive did not report a checksum; be conservative and re-upload.
        return True
    return not (
        stored_source_md5 == drive_md5
        and stored_proc_version == PROCESSOR_VERSION
    )


class SoundcheckRepository:
    def __init__(
        self,
        google: GoogleStorage,
        gcs: GcsStorage,
        *,
        images_folder_id: str,
        images_bucket: str,
        images_base_url: str,
        sheet_id: str,
        sheet_range: str,
        transactions_range: str,
        admins_range: str,
    ) -> None:
        self._google = google
        self._gcs = gcs
        self._images_folder_id = images_folder_id
        self._images_bucket = images_bucket
        self._images_base_url = images_base_url
        self._sheet_id = sheet_id
        self._sheet_range = sheet_range
        self._transactions_range = transactions_range
        self._admins_range = admins_range

        self._lock = threading.Lock()
        self._admins: frozenset[str] | None = None
        self._inventory: list[dict] | None = None
        self._items_by_id: dict[str, dict] = {}
        self._transaction_rows: list[dict[str, str]] | None = None
        self._transactions_by_item: dict[str, list[dict[str, str]]] = {}
        self._item_states: dict[str, ItemState] | None = None
        self._item_states_date: date | None = None
        self._images_version: str = ""
        self._transaction_locks: dict[str, threading.Lock] = {}
        self._transaction_locks_guard = threading.Lock()

    @classmethod
    def from_env(
        cls,
        google: GoogleStorage | None = None,
        gcs: GcsStorage | None = None,
    ) -> "SoundcheckRepository":
        images_folder_id = os.environ.get("GOOGLE_DRIVE_IMAGES_FOLDER_ID", "").strip()
        images_bucket = os.environ.get("GCS_IMAGES_BUCKET", "").strip()
        sheet_id = os.environ.get("GOOGLE_SHEET_ID", "").strip()
        sheet_range = os.environ.get("GOOGLE_SHEET_RANGE", "Inventory!A:J").strip()
        transactions_range = os.environ.get(
            "GOOGLE_TRANSACTIONS_RANGE", "Transactions!A:K"
        ).strip()
        admins_range = os.environ.get("GOOGLE_ADMINS_RANGE", "Admins!A:B").strip()

        missing = [
            name
            for name, value in (
                ("GOOGLE_DRIVE_IMAGES_FOLDER_ID", images_folder_id),
                ("GCS_IMAGES_BUCKET", images_bucket),
                ("GOOGLE_SHEET_ID", sheet_id),
            )
            if not value
        ]
        if missing:
            raise StorageError(
                "Missing required environment variables: " + ", ".join(missing)
            )

        return cls(
            google=google or GoogleStorage(),
            gcs=gcs or GcsStorage(),
            images_folder_id=_normalize_drive_id(images_folder_id),
            images_bucket=images_bucket,
            images_base_url=gcs_images_base_url(images_bucket),
            sheet_id=sheet_id,
            sheet_range=sheet_range or "Inventory!A:J",
            transactions_range=transactions_range or "Transactions!A:K",
            admins_range=admins_range or "Admins!A:B",
        )

    def _load_images_version_from_gcs(self) -> str:
        version = read_images_version(self._images_base_url)
        self._images_version = version
        return version

    def _get_images_version(self) -> str:
        if self._images_version:
            return self._images_version
        return self._load_images_version_from_gcs()

    def sync_images_from_drive(self) -> str:
        # Drain the streaming implementation for callers that don't need
        # progress events.
        for event in self._sync_images_stream():
            if event.get("phase") == "images-done":
                return event["version"]
        return self._images_version

    def _sync_images_stream(self) -> Iterator[dict]:
        drive_files = self._google.list_files_in_folder(self._images_folder_id)
        gcs_objects = self._gcs.list_objects(self._images_bucket)
        drive_names = {drive_file["name"] for drive_file in drive_files}

        total = len(drive_files)
        yield {"phase": "listing", "total": total}

        uploaded = 0
        skipped = 0
        for index, drive_file in enumerate(drive_files, start=1):
            name = drive_file["name"]
            if _needs_upload(drive_file, gcs_objects.get(name)):
                data = self._google.download_bytes(drive_file["id"])
                optimized, content_type = optimize_image(data, name)
                self._gcs.upload_object(
                    self._images_bucket,
                    name,
                    optimized,
                    content_type,
                    metadata={
                        "source-md5": drive_file.get("md5Checksum", ""),
                        "proc-version": PROCESSOR_VERSION,
                    },
                )
                uploaded += 1
                action = "uploaded"
            else:
                skipped += 1
                action = "skipped"
            yield {
                "phase": "image",
                "current": index,
                "total": total,
                "name": name,
                "action": action,
            }

        deleted = 0
        for gcs_name in gcs_objects:
            if gcs_name not in drive_names:
                self._gcs.delete_object(self._images_bucket, gcs_name)
                deleted += 1
        if deleted:
            yield {"phase": "cleanup", "deleted": deleted}

        version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self._gcs.write_images_version(self._images_bucket, version)
        self._images_version = version
        yield {
            "phase": "images-done",
            "version": version,
            "uploaded": uploaded,
            "skipped": skipped,
            "deleted": deleted,
        }

    def _fetch_all(self) -> list[dict]:
        inventory_values, transaction_values, admin_values = (
            self._google.batch_get_sheet_values(
                self._sheet_id,
                [self._sheet_range, self._transactions_range, self._admins_range],
            )
        )

        # Set first, so admins can still refresh when the other tabs are invalid.
        self._admins = _parse_admin_rows(admin_values)

        items = parse_inventory_rows(inventory_values)
        apply_image_urls(items, self._images_base_url, self._get_images_version())
        transaction_rows, by_item = parse_transaction_rows(transaction_values)

        self._inventory = items
        self._items_by_id = {item["item_id"]: item for item in items}
        self._transaction_rows = transaction_rows
        self._transactions_by_item = by_item
        self._item_states = None
        self._item_states_date = None
        return items

    def _ensure_loaded(self) -> None:
        if self._inventory is None or self._transaction_rows is None:
            self._fetch_all()

    def load_inventory(self) -> list[dict]:
        with self._lock:
            if self._inventory is not None:
                return self._inventory
            return self._fetch_all()

    def refresh_inventory(self) -> list[dict]:
        with self._lock:
            self._reset_caches()
            self.sync_images_from_drive()
            return self._fetch_all()

    def refresh_inventory_stream(self) -> Iterator[dict]:
        """Refresh inventory, yielding progress events for streaming to UI."""
        with self._lock:
            self._reset_caches()

            uploaded = skipped = deleted = 0
            for event in self._sync_images_stream():
                if event.get("phase") == "images-done":
                    uploaded = event["uploaded"]
                    skipped = event["skipped"]
                    deleted = event["deleted"]
                else:
                    yield event

            yield {"phase": "sheets"}
            self._fetch_all()

            yield {
                "phase": "done",
                "uploaded": uploaded,
                "skipped": skipped,
                "deleted": deleted,
            }

    def _reset_caches(self) -> None:
        self._admins = None
        self._inventory = None
        self._items_by_id = {}
        self._transaction_rows = None
        self._transactions_by_item = {}
        self._item_states = None
        self._item_states_date = None
        self._images_version = ""

    def _transaction_lock(self, item_id: str) -> threading.Lock:
        with self._transaction_locks_guard:
            lock = self._transaction_locks.get(item_id)
            if lock is None:
                lock = threading.Lock()
                self._transaction_locks[item_id] = lock
            return lock

    def is_admin(self, kerberos: str) -> bool:
        with self._lock:
            if self._admins is None:
                self._fetch_all()
            assert self._admins is not None
            return kerberos in self._admins

    def get_item(self, item_id: str) -> dict | None:
        with self._lock:
            self._ensure_loaded()
            return self._items_by_id.get(item_id)

    def load_transactions(self, item_id: str) -> list[dict[str, str]]:
        with self._lock:
            self._ensure_loaded()
            return list(self._transactions_by_item.get(item_id, []))

    def load_all_item_states(self, on_date: date) -> dict[str, ItemState]:
        with self._lock:
            self._ensure_loaded()
            if (
                self._item_states is not None
                and self._item_states_date == on_date
            ):
                return self._item_states

            assert self._transaction_rows is not None
            states = replay_all_items(self._transaction_rows, on_date)
            self._item_states = states
            self._item_states_date = on_date
            return states

    def load_item_state(self, item_id: str, on_date: date) -> ItemState:
        states = self.load_all_item_states(on_date)
        return states.get(item_id, ItemState())

    def append_transaction(self, item_id: str, row: dict[str, str]) -> None:
        with self._transaction_lock(item_id):
            with self._lock:
                self._ensure_loaded()
                existing = list(self._transactions_by_item.get(item_id, []))

            sheet_row = {**row, "item_id": item_id}
            try:
                normalized = validate_and_normalize_row(sheet_row)
                replay_actions(existing + [normalized], local_today())
            except TransactionError as exc:
                raise StorageError(f"Invalid transaction row for {item_id}") from exc

            self._google.append_sheet_row(
                self._sheet_id,
                self._transactions_range,
                row_to_sheet_values(normalized),
            )

            with self._lock:
                assert self._transaction_rows is not None
                self._transaction_rows.append(normalized)
                self._transactions_by_item.setdefault(item_id, []).append(normalized)

                if self._item_states is not None and self._item_states_date is not None:
                    state = self._item_states.get(item_id, ItemState())
                    apply_action_to_state(state, normalized, self._item_states_date)
                    self._item_states[item_id] = state


def get_repository() -> SoundcheckRepository:
    global _repository
    if _repository is None:
        _repository = SoundcheckRepository.from_env()
    return _repository
