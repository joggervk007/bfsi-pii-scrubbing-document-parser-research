import os
import json
from google.cloud import documentai_v1 as documentai
from google.api_core.client_options import ClientOptions
from src.logger import logger
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv():
        return False
from PIL import Image
from google.oauth2 import service_account

load_dotenv()

ALLOWED_FILE_TYPES={"pdf","jpg","jpeg","tiff","tif","png","bmp","gif"}

def _convert_tiff_to_pdf(input_path: str) -> str:
    """
    Converts a TIFF (single or multi-page) to a PDF WITHOUT changing geometry.
    Uses a safe PIL→PNG→Pixmap path so PyMuPDF never crashes.
    """
    import fitz
    from PIL import Image
    from io import BytesIO
    from src.logger import logger

    logger.info("TIFF detected — converting to PDF with safe geometry-preserving method")

    try:
        tiff = Image.open(input_path)

        frames = []
        try:
            while True:
                frames.append(tiff.copy())
                tiff.seek(tiff.tell() + 1)
        except EOFError:
            pass

        output_pdf_path = input_path + "_converted.pdf"
        pdf = fitz.open()

        for frame in frames:
            frame = frame.convert("RGB")
            w, h = frame.size

            # Save frame to PNG in-memory buffer
            buf = BytesIO()
            frame.save(buf, format="PNG")
            png_bytes = buf.getvalue()

            # Load PNG bytes into Pixmap safely
            pix = fitz.Pixmap(png_bytes)

            # Create a PDF page with exact same dimensions
            page = pdf.new_page(width=w, height=h)
            page.insert_image(page.rect, pixmap=pix)

        pdf.save(output_pdf_path)
        pdf.close()

        logger.info(f"TIFF→PDF conversion complete: {output_pdf_path}")
        return output_pdf_path

    except Exception as e:
        logger.error(f"TIFF conversion FAILED: {e}")
        raise RuntimeError(f"TIFF conversion failed: {e}")

def _google_form_parser_raw(
    file_path: str,
    output_path: str = "output/raw_form_parser_output.json",
    *,
    project_id: str | None = None,
    processor_id: str | None = None,
    location: str | None = None,
    credentials_file: str | None = None,
):

    project_id=project_id or os.getenv("GOOGLE_CLOUD_PROJECT_ID")
    processor_id=processor_id or os.getenv("GOOGLE_FORM_PARSER_ID")
    location=location or os.getenv("GOOGLE_LOCATION","asia-southeast1")
    google_credentials_json=os.getenv("GOOGLE_CREDENTIALS_JSON")

    if not project_id:
        raise ValueError("Missing GOOGLE_CLOUD_PROJECT_ID in .env")
    if not processor_id:
        raise ValueError("Missing GOOGLE_FORM_PARSER_ID in .env")
    if not credentials_file and not google_credentials_json:
        raise ValueError("Missing GOOGLE_CREDENTIALS_JSON in .env")

    if credentials_file:
        credentials=service_account.Credentials.from_service_account_file(credentials_file)
    else:
        try:
            credentials_info=json.loads(google_credentials_json.strip())
        except Exception as e:
            raise ValueError(f"Invalid GOOGLE_CREDENTIALS_JSON in .env: {e}")
        credentials=service_account.Credentials.from_service_account_info(credentials_info)
    
    ext=os.path.splitext(file_path)[1].lower().replace(".","")
    

    if ext not in ALLOWED_FILE_TYPES:
        raise ValueError(f"Unsupported file type '.{ext}'. Allowrd: {','.join(sorted(ALLOWED_FILE_TYPES))}")
    if ext in ["tif", "tiff"]:
        file_path = _convert_tiff_to_pdf(file_path)
        ext = "pdf"
    
    mime_map = {
        "pdf": "application/pdf",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "bmp": "image/bmp",
        "gif": "image/gif",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }
    mime_type = mime_map.get(ext, "application/pdf")
    
    client = documentai.DocumentProcessorServiceClient(
        credentials=credentials,
        client_options=ClientOptions(api_endpoint=f"{location}-documentai.googleapis.com")
    )

    name = f"projects/{project_id}/locations/{location}/processors/{processor_id}"

    with open(file_path, "rb") as f:
        file_bytes = f.read()

    logger.info(f" Sending to Google Form Parser: {os.path.basename(file_path)} ({mime_type})")

    request = {
        "name": name,
        "raw_document": {"content": file_bytes, "mime_type": mime_type},
    }

    try:
        result = client.process_document(request=request, timeout=60)
        doc_json = documentai.Document.to_dict(result.document)

        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(doc_json, f, indent=2)

        logger.info(f" Google Form Parser RAW JSON saved → {output_path}")

        # ⭐ Return both JSON path and FINAL INPUT PDF path
        return output_path, file_path

    except Exception as e:
        logger.error(f" Google Form Parser failed: {e}")
        raise RuntimeError(f"Form Parser failed: {e}")


    
    
                                                                    


