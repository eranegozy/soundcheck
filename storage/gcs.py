"""Google Cloud Storage client for image serving."""

import os
import threading
from urllib.parse import quote

from google.cloud import storage
from google.cloud.exceptions import NotFound

from storage.google_drive import StorageError

IMAGES_VERSION_OBJECT = "_images-version"
IMAGE_CACHE_CONTROL = "public, max-age=31536000, immutable"


class GcsStorage:
    def __init__(self) -> None:
        self._client: storage.Client | None = None
        self._lock = threading.Lock()

    def _storage_client(self) -> storage.Client:
        if self._client is None:
            with self._lock:
                if self._client is None:
                    try:
                        self._client = storage.Client()
                    except Exception as exc:
                        raise StorageError(f"GCS client failed: {exc}") from exc
        return self._client

    def list_objects(self, bucket_name: str) -> dict[str, dict[str, str]]:
        bucket = self._storage_client().bucket(bucket_name)
        result: dict[str, dict[str, str]] = {}
        for blob in bucket.list_blobs():
            if blob.name == IMAGES_VERSION_OBJECT:
                continue
            result[blob.name] = {
                "updated": blob.updated.isoformat() if blob.updated else "",
                "md5Hash": blob.md5_hash or "",
            }
        return result

    def upload_object(
        self,
        bucket_name: str,
        name: str,
        data: bytes,
        content_type: str,
    ) -> None:
        bucket = self._storage_client().bucket(bucket_name)
        blob = bucket.blob(name)
        blob.cache_control = IMAGE_CACHE_CONTROL
        blob.upload_from_string(data, content_type=content_type)

    def delete_object(self, bucket_name: str, name: str) -> None:
        bucket = self._storage_client().bucket(bucket_name)
        blob = bucket.blob(name)
        try:
            blob.delete()
        except NotFound:
            pass

    def read_images_version(self, bucket_name: str) -> str:
        bucket = self._storage_client().bucket(bucket_name)
        blob = bucket.blob(IMAGES_VERSION_OBJECT)
        try:
            return blob.download_as_text().strip()
        except NotFound:
            return ""

    def write_images_version(self, bucket_name: str, version: str) -> None:
        bucket = self._storage_client().bucket(bucket_name)
        blob = bucket.blob(IMAGES_VERSION_OBJECT)
        blob.upload_from_string(version, content_type="text/plain")


def gcs_images_base_url(bucket: str) -> str:
    custom = os.environ.get("GCS_IMAGES_BASE_URL", "").strip().rstrip("/")
    if custom:
        return custom
    return f"https://storage.googleapis.com/{bucket}"


def public_image_url(base: str, filename: str, version: str) -> str:
    encoded_name = quote(filename, safe="/")
    if version:
        return f"{base}/{encoded_name}?v={quote(version, safe='')}"
    return f"{base}/{encoded_name}"
