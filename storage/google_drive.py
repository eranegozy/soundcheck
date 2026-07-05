"""Google Drive and Sheets API client."""

import io
import ssl
import threading

import google.auth
from google.auth.exceptions import DefaultCredentialsError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload

SCOPES = (
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/spreadsheets",
)

DRIVE_API_RETRIES = 3

GOOGLE_APPS_FOLDER = "application/vnd.google-apps.folder"
GOOGLE_APPS_SHORTCUT = "application/vnd.google-apps.shortcut"


class StorageError(Exception):
    """Raised when Google API operations fail."""


class GoogleStorage:
    def __init__(self) -> None:
        self._credentials_obj = None
        self._drive = None
        self._sheets = None
        self._drive_api_lock = threading.Lock()

    @staticmethod
    def _http_error_message(exc: HttpError, context: str) -> str:
        detail = exc.content.decode(errors="replace").strip() if exc.content else ""
        if detail:
            return f"{context}: HTTP {exc.resp.status}: {detail}"
        return f"{context}: HTTP {exc.resp.status}"

    def _credentials(self):
        if self._credentials_obj is None:
            try:
                credentials, _project = google.auth.default(scopes=SCOPES)
            except DefaultCredentialsError as exc:
                raise StorageError(
                    "Application Default Credentials not found. Run "
                    "'gcloud auth application-default login' locally, or "
                    "attach a service account to Cloud Run."
                ) from exc
            self._credentials_obj = credentials
        return self._credentials_obj

    def _drive_service(self):
        if self._drive is None:
            self._drive = build(
                "drive",
                "v3",
                credentials=self._credentials(),
                cache_discovery=False,
            )
        return self._drive

    def _sheets_service(self):
        if self._sheets is None:
            self._sheets = build(
                "sheets",
                "v4",
                credentials=self._credentials(),
                cache_discovery=False,
            )
        return self._sheets

    def _drive_execute(self, request):
        last_exc: Exception | None = None
        for attempt in range(DRIVE_API_RETRIES):
            try:
                with self._drive_api_lock:
                    return request.execute()
            except HttpError:
                raise
            except (ssl.SSLError, OSError) as exc:
                last_exc = exc
                if attempt + 1 >= DRIVE_API_RETRIES:
                    raise StorageError(f"Drive request failed: {exc}") from exc
        raise StorageError(f"Drive request failed: {last_exc}")

    def _download_bytes(self, file_id: str) -> bytes:
        last_exc: Exception | None = None
        for attempt in range(DRIVE_API_RETRIES):
            try:
                with self._drive_api_lock:
                    request = self._drive_service().files().get_media(
                        fileId=file_id,
                        supportsAllDrives=True,
                    )
                    buffer = io.BytesIO()
                    downloader = MediaIoBaseDownload(buffer, request)
                    done = False
                    while not done:
                        _, done = downloader.next_chunk()
                    return buffer.getvalue()
            except HttpError:
                raise
            except (ssl.SSLError, OSError) as exc:
                last_exc = exc
                if attempt + 1 >= DRIVE_API_RETRIES:
                    raise StorageError(f"Drive download failed: {exc}") from exc
        raise StorageError(f"Drive download failed: {last_exc}")

    def download_bytes(self, file_id: str) -> bytes:
        return self._download_bytes(file_id)

    def list_files_in_folder(self, folder_id: str) -> list[dict]:
        files: list[dict] = []
        page_token: str | None = None
        query = f"'{folder_id}' in parents and trashed=false"

        while True:
            try:
                request = (
                    self._drive_service()
                    .files()
                    .list(
                        q=query,
                        fields=(
                            "nextPageToken,"
                            "files(id,name,modifiedTime,md5Checksum,mimeType)"
                        ),
                        pageSize=100,
                        pageToken=page_token,
                        supportsAllDrives=True,
                        includeItemsFromAllDrives=True,
                        corpora="allDrives",
                    )
                )
                response = self._drive_execute(request)
            except HttpError as exc:
                raise StorageError(
                    self._http_error_message(
                        exc,
                        f"Drive list failed for folder {folder_id!r}",
                    )
                ) from exc

            for file_info in response.get("files", []):
                mime_type = file_info.get("mimeType", "")
                if mime_type in (GOOGLE_APPS_FOLDER, GOOGLE_APPS_SHORTCUT):
                    continue
                files.append(
                    {
                        "id": file_info["id"],
                        "name": file_info["name"],
                        "modifiedTime": file_info.get("modifiedTime", ""),
                        "md5Checksum": file_info.get("md5Checksum", ""),
                        "mimeType": mime_type,
                    }
                )

            page_token = response.get("nextPageToken")
            if not page_token:
                break

        return files

    def read_sheet_values(self, spreadsheet_id: str, range_name: str) -> list[list[str]]:
        try:
            request = (
                self._sheets_service()
                .spreadsheets()
                .values()
                .get(
                    spreadsheetId=spreadsheet_id,
                    range=range_name,
                )
            )
            response = self._drive_execute(request)
        except HttpError as exc:
            raise StorageError(
                self._http_error_message(
                    exc,
                    f"Sheets read failed for spreadsheet {spreadsheet_id!r}",
                )
            ) from exc
        return response.get("values", [])

    def batch_get_sheet_values(
        self, spreadsheet_id: str, ranges: list[str]
    ) -> list[list[list[str]]]:
        try:
            request = (
                self._sheets_service()
                .spreadsheets()
                .values()
                .batchGet(
                    spreadsheetId=spreadsheet_id,
                    ranges=ranges,
                )
            )
            response = self._drive_execute(request)
        except HttpError as exc:
            raise StorageError(
                self._http_error_message(
                    exc,
                    f"Sheets batch read failed for spreadsheet {spreadsheet_id!r}",
                )
            ) from exc

        value_ranges = response.get("valueRanges", [])
        return [value_range.get("values", []) for value_range in value_ranges]

    def append_sheet_row(
        self, spreadsheet_id: str, range_name: str, row: list[str]
    ) -> None:
        try:
            request = (
                self._sheets_service()
                .spreadsheets()
                .values()
                .append(
                    spreadsheetId=spreadsheet_id,
                    range=range_name,
                    valueInputOption="RAW",
                    insertDataOption="INSERT_ROWS",
                    body={"values": [row]},
                )
            )
            self._drive_execute(request)
        except HttpError as exc:
            raise StorageError(
                self._http_error_message(
                    exc,
                    f"Sheets append failed for range {range_name!r}",
                )
            ) from exc
