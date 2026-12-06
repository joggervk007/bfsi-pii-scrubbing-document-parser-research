import os
import uuid
import mimetypes
from datetime import datetime, timedelta, timezone

from azure.storage.blob import (
    BlobServiceClient,
    BlobSasPermissions,
    generate_blob_sas,
    ContentSettings,
)
from azure.core.exceptions import ResourceExistsError

from src.logger import logger

# ✅ Now reading from .env
AZURE_STORAGE_CONNECTION_STRING = os.getenv("AZURE_STORAGE_CONNECTION_STRING")


def get_blob_service() -> BlobServiceClient:
    conn_str = AZURE_STORAGE_CONNECTION_STRING.strip() if AZURE_STORAGE_CONNECTION_STRING else ""
    if not conn_str:
        raise EnvironmentError("❌ Missing AZURE_STORAGE_CONNECTION_STRING.")
    return BlobServiceClient.from_connection_string(conn_str)


def ensure_container_exists(blob_service_client: BlobServiceClient, container_name: str):
    container_name = container_name.lower()
    container_client = blob_service_client.get_container_client(container_name)
    try:
        container_client.create_container()
        logger.info(f"📦 Created new container: '{container_name}'")
    except ResourceExistsError:
        pass
    return container_client


def upload_to_blob(local_file_path: str, container_name: str) -> dict:
    if not os.path.exists(local_file_path):
        raise FileNotFoundError(f"File not found: {local_file_path}")

    blob_service_client = get_blob_service()
    ensure_container_exists(blob_service_client, container_name)

    blob_name = f"{uuid.uuid4()}_{os.path.basename(local_file_path)}"
    ext = os.path.splitext(local_file_path)[1].lower()

    content_type = mimetypes.guess_type(local_file_path)[0] or "application/octet-stream"

    blob_client = blob_service_client.get_blob_client(
        container=container_name,
        blob=blob_name,
    )

    file_data = None

    try:
        if ext in [".tif", ".tiff"]:
            from PIL import Image
            import io

            logger.info("🟡 TIFF detected for upload → converting to PNG for Azure blob viewing")

            img = Image.open(local_file_path)
            buffer = io.BytesIO()
            img.save(buffer, format="PNG")
            buffer.seek(0)

            blob_name = blob_name.rsplit(".", 1)[0] + ".png"
            blob_client = blob_service_client.get_blob_client(
                container=container_name,
                blob=blob_name,
            )

            content_type = "image/png"
            file_data = buffer
        else:
            file_data = open(local_file_path, "rb")

        blob_client.upload_blob(
            file_data,
            overwrite=True,
            content_settings=ContentSettings(content_type=content_type),
        )

        logger.info(
            f"✅ Uploaded '{local_file_path}' → '{container_name}/{blob_name}' "
            f"with type {content_type}"
        )

        return {
            "container": container_name,
            "blob_name": blob_name,
            "url": blob_client.url,
        }

    except Exception as e:
        logger.error(f"❌ Upload failed: {e}")
        raise

    finally:
        try:
            if file_data and hasattr(file_data, "close"):
                file_data.close()
        except Exception:
            pass


def list_blobs_in_container(container_name: str):
    try:
        client = get_blob_service().get_container_client(container_name)
        return client.list_blobs()
    except Exception as e:
        logger.error(f"❌ Failed listing blobs in {container_name}: {e}")
        return []


def delete_blob(container_name: str, blob_name: str):
    try:
        blob_client = get_blob_service().get_blob_client(
            container=container_name,
            blob=blob_name,
        )
        blob_client.delete_blob()
        logger.info(f"🗑️ Deleted blob: {container_name}/{blob_name}")
    except Exception as e:
        logger.error(f"❌ Delete failed {container_name}/{blob_name}: {e}")


def delete_old_blobs(hours: int = 4):
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)

    containers = ["scrubber-input-files", "scrubber-scrubbed-files"]

    for container in containers:
        blobs = list_blobs_in_container(container)
        for blob in blobs:
            if blob.last_modified < cutoff:
                delete_blob(container, blob.name)


def generate_sas_url(container_name: str, blob_name: str, expiry_minutes: int = 240) -> str:
    conn_str = AZURE_STORAGE_CONNECTION_STRING.strip() if AZURE_STORAGE_CONNECTION_STRING else ""
    if not conn_str:
        raise EnvironmentError("❌ Missing AZURE_STORAGE_CONNECTION_STRING.")

    try:
        account_name = next(
            p.split("=", 1)[1]
            for p in conn_str.split(";")
            if p.startswith("AccountName=")
        )
        account_key = next(
            p.split("=", 1)[1]
            for p in conn_str.split(";")
            if p.startswith("AccountKey=")
        )

        account_key = account_key.strip().replace("\n", "").replace("\r", "")

        sas_token = generate_blob_sas(
            account_name=account_name,
            container_name=container_name,
            blob_name=blob_name,
            account_key=account_key,
            permission=BlobSasPermissions(read=True),
            expiry=datetime.utcnow() + timedelta(minutes=int(expiry_minutes)),
        )

        return f"https://{account_name}.blob.core.windows.net/{container_name}/{blob_name}?{sas_token}"

    except Exception as e:
        logger.error(f"❌ SAS URL generation failed: {e}")
        raise


# -------------------------------
#   SCRUBBER-SPECIFIC HELPERS
# -------------------------------

def upload_source_file(file_path: str) -> dict:
    return upload_to_blob(file_path, container_name="scrubber-input-files")


def upload_scrubbed_file(file_path: str) -> dict:
    return upload_to_blob(file_path, container_name="scrubber-scrubbed-files")