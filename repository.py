"""Soundcheck data access: domain logic over Google storage."""

import mimetypes
import os
import threading
from datetime import date, datetime, timezone

from inventory import apply_image_urls, parse_inventory_rows
from storage import GcsStorage, GoogleStorage, StorageError
from storage.gcs import gcs_images_base_url, read_images_version
from transactions import (
    ItemState,
    TransactionError,
    apply_action_to_state,
    parse_transaction_rows,
    replay_all_items,
    replay_actions,
    row_to_sheet_values,
    validate_and_normalize_row,
)

_repository: "SoundcheckRepository | None" = None


def _normalize_drive_id(value: str) -> str:
    value = value.strip()
    if "/folders/" in value:
        return value.split("/folders/", 1)[1].split("/")[0].split("?")[0]
    return value


def _needs_upload(drive_file: dict, gcs_object: dict[str, str] | None) -> bool:
    if gcs_object is None:
        return True

    drive_md5 = drive_file.get("md5Checksum") or ""
    gcs_md5 = gcs_object.get("md5Hash") or ""
    return not (drive_md5 and gcs_md5 and drive_md5 == gcs_md5)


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
    ) -> None:
        self._google = google
        self._gcs = gcs
        self._images_folder_id = images_folder_id
        self._images_bucket = images_bucket
        self._images_base_url = images_base_url
        self._sheet_id = sheet_id
        self._sheet_range = sheet_range
        self._transactions_range = transactions_range

        self._lock = threading.Lock()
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
        drive_files = self._google.list_files_in_folder(self._images_folder_id)
        gcs_objects = self._gcs.list_objects(self._images_bucket)
        drive_names = {drive_file["name"] for drive_file in drive_files}

        for drive_file in drive_files:
            name = drive_file["name"]
            if _needs_upload(drive_file, gcs_objects.get(name)):
                data = self._google.download_bytes(drive_file["id"])
                mime_type, _ = mimetypes.guess_type(name)
                self._gcs.upload_object(
                    self._images_bucket,
                    name,
                    data,
                    mime_type or "application/octet-stream",
                )

        for gcs_name in gcs_objects:
            if gcs_name not in drive_names:
                self._gcs.delete_object(self._images_bucket, gcs_name)

        version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self._gcs.write_images_version(self._images_bucket, version)
        self._images_version = version
        return version

    def _fetch_all(self) -> list[dict]:
        inventory_values, transaction_values = self._google.batch_get_sheet_values(
            self._sheet_id,
            [self._sheet_range, self._transactions_range],
        )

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
            self._inventory = None
            self._items_by_id = {}
            self._transaction_rows = None
            self._transactions_by_item = {}
            self._item_states = None
            self._item_states_date = None
            self._images_version = ""
            self.sync_images_from_drive()
            return self._fetch_all()

    def _transaction_lock(self, item_id: str) -> threading.Lock:
        with self._transaction_locks_guard:
            lock = self._transaction_locks.get(item_id)
            if lock is None:
                lock = threading.Lock()
                self._transaction_locks[item_id] = lock
            return lock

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
                replay_actions(existing + [normalized], date.today())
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
