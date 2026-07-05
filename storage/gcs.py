"""Google Cloud Storage client for image serving."""

import os
import threading
import urllib.error
import urllib.request
from urllib.parse import quote

from google.cloud import storage
from google.cloud.exceptions import NotFound

from storage.google_drive import StorageError

IMAGES_VERSION_OBJECT = "_images-version"
IMAGE_CACHE_CONTROL = "public, max-age=31536000, immutable"
IMAGES_VERSION_HTTP_TIMEOUT = 5


def read_images_version(images_base_url: str) -> str:
    """Return the global image cache-bust version, or '' if not written yet."""
    url = f"{images_base_url.rstrip('/')}/{quote(IMAGES_VERSION_OBJECT, safe='/')}"
    try:
        request = urllib.request.Request(url)
        with urllib.request.urlopen(
            request, timeout=IMAGES_VERSION_HTTP_TIMEOUT
        ) as response:
            return response.read().decode().strip()
    except urllib.error.HTTPError as exc:
        # Missing marker is normal before the first admin refresh.
        if exc.code == 404:
            return ""
        raise StorageError(
            f"Failed to read images version from {url}: HTTP {exc.code}"
        ) from exc
    except urllib.error.URLError as exc:
        raise StorageError(
            f"Failed to read images version from {url}: {exc.reason}"
        ) from exc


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
            metadata = blob.metadata or {}
            result[blob.name] = {
                "md5Hash": blob.md5_hash or "",
                "source_md5": metadata.get("source-md5", ""),
                "proc_version": metadata.get("proc-version", ""),
            }
        return result

    def upload_object(
        self,
        bucket_name: str,
        name: str,
        data: bytes,
        content_type: str,
        metadata: dict[str, str] | None = None,
    ) -> None:
        bucket = self._storage_client().bucket(bucket_name)
        blob = bucket.blob(name)
        blob.cache_control = IMAGE_CACHE_CONTROL
        if metadata:
            blob.metadata = metadata
        blob.upload_from_string(data, content_type=content_type)

    def delete_object(self, bucket_name: str, name: str) -> None:
        bucket = self._storage_client().bucket(bucket_name)
        blob = bucket.blob(name)
        try:
            blob.delete()
        except NotFound:
            pass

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
