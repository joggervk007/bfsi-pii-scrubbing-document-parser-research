import json
import os
import shutil
import tempfile
import threading
import time

import fitz
import requests
import uvicorn

from dotenv import load_dotenv
from PyPDF2 import PdfReader

from fastapi import FastAPI, File, UploadFile, HTTPException, Request,Header
from fastapi.responses import (
    JSONResponse,
    HTMLResponse,
    FileResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from src.logger import logger
from src.form_parser import _google_form_parser_raw
from src.entity_detector import extract_entities_from_google_form_json
from src.scrubber import scrub_pdf
from src.config import ALLOWED_FILE_TYPES, MAX_FILE_SIZE, MAX_PAGES

# Email listener (Graph-based)
from email_listener.email_listener import process_inbox

# Azure helpers
from src.azure_utils import (
    upload_source_file,
    upload_scrubbed_file,
    generate_sas_url,
    delete_old_blobs,
)


# ============================================================
# ENVIRONMENT CONFIGURATION
# ============================================================

load_dotenv()

SESSION_SECRET_KEY = os.getenv("SESSION_SECRET_KEY")

if not SESSION_SECRET_KEY:
    raise ValueError(
        "SESSION_SECRET_KEY is not set in the environment variables."
    )




app = FastAPI(
    title="Document Scrubbing API",
    docs_url="/scrubber/docs",
    redoc_url="/scrubber/redoc",
    openapi_url="/scrubber/openapi.json"
)


app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET_KEY,
    max_age=1800,       # 30 minutes
    same_site="lax",
    https_only=False,   # Change to True when deployed with HTTPS
)


VALIDATE_TOKEN_URL = (
    "https://softivait-api-e3djh9f8had5bwcx.centralindia-01.azurewebsites.net"
    "/api/Website/validate-token"
)


def email_listener_loop():
    while True:
        try:
            logger.info(
                "Checking Demo Scrub folder for new attachments..."
            )
            process_inbox()

        except Exception as e:
            logger.error(f"Email listener error: {e}")

        time.sleep(60)




def cleanup_scheduler():
    while True:
        try:
            logger.info(
                "Running scheduled cleanup for scrubber blobs..."
            )

            delete_old_blobs(hours=4)

        except Exception as e:
            logger.error(f"Cleanup error: {e}")

        time.sleep(1800)


@app.on_event("startup")
def start_background_tasks():

    threading.Thread(
        target=email_listener_loop,
        daemon=True
    ).start()

    threading.Thread(
        target=cleanup_scheduler,
        daemon=True
    ).start()

    logger.info("Background tasks started.")




app.mount(
    "/scrubber/ui/css",
    StaticFiles(directory="frontend/css"),
    name="css"
)

app.mount(
    "/scrubber/ui/js",
    StaticFiles(directory="frontend/js"),
    name="js"
)

app.mount(
    "/scrubber/ui/assets",
    StaticFiles(directory="frontend"),
    name="assets"
)




OUTPUT_DIR = os.path.join(
    os.path.dirname(__file__),
    "output"
)

os.makedirs(
    OUTPUT_DIR,
    exist_ok=True
)

app.mount(
    "/output",
    StaticFiles(directory=OUTPUT_DIR),
    name="output"
)


@app.get("/scrubber")
async def root(
    request: Request,
    code: str = None
):


    if not code and request.session.get("authenticated"):
        return RedirectResponse(url="/scrubber/ui")


    if not code:
        return HTMLResponse(
            "<h2>Unauthorized Access</h2>"
            "<p>Please login from the main portal.</p>",
            status_code=401
        )


    try:

        response = requests.post(
            VALIDATE_TOKEN_URL,
            json={
                "code": code
            },
            timeout=10
        )

        logger.info(
            f"Token validation status: {response.status_code}"
        )

    except requests.RequestException as ex:

        logger.error(
            f"Validation API error: {ex}"
        )

        return HTMLResponse(
            "<h2>Authentication Service Unavailable</h2>"
            "<p>Please try again later.</p>",
            status_code=503
        )

  

    if response.status_code != 200:

        logger.warning(
            f"Token validation failed. "
            f"Status: {response.status_code}"
        )

        return HTMLResponse(
            "<h2>Unauthorized</h2>"
            "<p>Invalid or expired login token.</p>",
            status_code=401
        )



    # Clear any previous session
    request.session.clear()

    # Create authenticated session
    request.session["authenticated"] = True

    logger.info(
        "User successfully authenticated."
    )

    return RedirectResponse(
        url="/scrubber/ui",
        status_code=302
    )


@app.get("/scrubber/ui")
async def ui(request: Request):
    authenticated = request.session.get("authenticated")
    print("===== UI AUTH CHECK =====")
    print("Session:", dict(request.session))
    print("Authenticated:", authenticated)
    print("=========================")


    if not request.session.get("authenticated"):

        return HTMLResponse(
            "<h2>Unauthorized</h2>"
            "<p>Please login from the main portal.</p>",
            status_code=401
        )

    return FileResponse(
        "frontend/index.html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }
    )



@app.get("/scrubber/logout")
async def logout(request: Request):
    print("Session BEFORE logout:", dict(request.session))


    request.session.clear()
    print("Session AFTER logout:", dict(request.session))

    logger.info(
        "User session cleared."
    )

    response= HTMLResponse(
        "<h2>Logged Out</h2>"
        "<p>Please login again from the main portal.</p>",
        status_code=200
    )
    response.headers["Cache-Control"] = "no-store"
    return response





def validate_file(
    input_bytes,
    ext,
    file_obj
):

    from PIL import Image



    if ext == "pdf":

        try:
            pdf = fitz.open(
                stream=input_bytes,
                filetype="pdf"
            )

        except Exception:
            raise HTTPException(
                400,
                "PDF is corrupted or unreadable."
            )

        pages = len(pdf)

        if pages > MAX_PAGES:
            raise HTTPException(
                400,
                f"PDF has {pages} pages, "
                f"max allowed is {MAX_PAGES}."
            )

        return

 
    if ext in ["tiff", "tif"]:

        try:
            img = Image.open(file_obj)

            tiff_pages = getattr(
                img,
                "n_frames",
                1
            )

        except Exception:
            raise HTTPException(
                400,
                "TIFF file is unreadable or corrupted."
            )

        if tiff_pages > MAX_PAGES:
            raise HTTPException(
                400,
                f"TIFF has {tiff_pages} pages, "
                f"max allowed is {MAX_PAGES}."
            )

        return



    if ext == "gif":

        try:
            img = Image.open(file_obj)

            gif_frames = getattr(
                img,
                "n_frames",
                1
            )

        except Exception:
            raise HTTPException(
                400,
                "GIF is unreadable or corrupted."
            )

        if gif_frames > MAX_PAGES:
            raise HTTPException(
                400,
                f"GIF has {gif_frames} frames, "
                f"max allowed is {MAX_PAGES}."
            )

        return


    if ext in [
        "jpg",
        "jpeg",
        "png",
        "bmp"
    ]:

        try:
            Image.open(file_obj)

        except Exception:
            raise HTTPException(
                400,
                "Image is unreadable or corrupted."
            )

        if MAX_PAGES < 1:
            raise HTTPException(
                400,
                "Images are not allowed."
            )

        return

    raise HTTPException(
        400,
        "Unsupported or unreadable file type."
    )




@app.post("/scrubber/api/scrub")
async def scrub_file(
    request: Request,
    file: UploadFile = File(...),
    x_internal_api_key:str |None=Header(default=None)
):
    internal_api_key = os.getenv("SCRUBBER_INTERNAL_API_KEY")

    email_authenticated=(internal_api_key and x_internal_api_key==internal_api_key is not None and x_internal_api_key==internal_api_key)

    ui_authenitcated=request.session.get("authenticated") is True

 
    if not ui_authenitcated and not email_authenticated:

        raise HTTPException(
            status_code=401,
            detail=(
                "Unauthorized. "
                "Please login from the main portal."
            )
        )
    if email_authenticated:
        logger.info("Scrub API request authenticated via EMAIL listener.")
    else:
        logger.info("Scrub API request authenticated via UI session.")



    logger.info(
        "Starting validation checks..."
    )

    file_bytes = await file.read()

    file.file.seek(0)

    filename = file.filename

    ext = (
        os.path.splitext(filename)[1]
        .lower()
        .replace(".", "")
    )

    size_mb = (
        len(file_bytes) /
        (1024 * 1024)
    )

    logger.info(
        f"Uploaded: {filename}, "
        f"size={size_mb:.2f} MB, "
        f".{ext}"
    )

 

    if ext not in ALLOWED_FILE_TYPES:

        raise HTTPException(
            400,
            f"Unsupported file type '.{ext}'."
        )


    if size_mb > MAX_FILE_SIZE:

        raise HTTPException(
            400,
            f"File too large. "
            f"Max {MAX_FILE_SIZE} MB allowed."
        )


    validate_file(
        file_bytes,
        ext,
        file.file
    )

    file.file.seek(0)

    logger.info(
        "Validation passed."
    )


    temp_dir = tempfile.mkdtemp()

    try:

      

        input_path = os.path.join(
            temp_dir,
            filename
        )

        with open(
            input_path,
            "wb"
        ) as f:

            f.write(
                file_bytes
            )

        logger.info(
            f"Saved file: {input_path}"
        )

     

        blob_orig = upload_source_file(
            input_path
        )

        sas_original = generate_sas_url(
            blob_orig["container"],
            blob_orig["blob_name"],
            expiry_minutes=240
        )

        # -

        raw_json_path, final_input_pdf = (
            _google_form_parser_raw(
                input_path
            )
        )
        with open(raw_json_path, "r",encoding="utf-8") as f:
            
            raw_form_parser_json = json.load(f)
            logger.info(f"Parser JSON:{raw_json_path}")
            logger.info(f"Parser PDF:{final_input_pdf}")

        logger.info(
            f"Parser JSON: {raw_json_path}"
        )

        logger.info(
            f"Parser PDF: {final_input_pdf}"
        )


        entities_json_path = (
            extract_entities_from_google_form_json(
                raw_json_path
            )
        )

        if not entities_json_path:

            raise HTTPException(
                500,
                "Entity extraction failed."
            )

        logger.info(
            f"Entities JSON: {entities_json_path}"
        )

    

        scrubbed_pdf_path = scrub_pdf(
            final_input_pdf,
            entities_json_path
        )

        if not scrubbed_pdf_path:

            raise HTTPException(
                500,
                "Scrubbing failed."
            )

        logger.info(
            f"Scrubbed PDF: {scrubbed_pdf_path}"
        )



        blob_scrubbed = upload_scrubbed_file(
            scrubbed_pdf_path
        )

        sas_scrubbed = generate_sas_url(
            blob_scrubbed["container"],
            blob_scrubbed["blob_name"],
            expiry_minutes=240
        )


        try:

            reader = PdfReader(
                final_input_pdf
            )

            pages = len(
                reader.pages
            )

        except Exception:

            pages = None

       

        return JSONResponse({
            "filename": filename,
            "pages": pages,
            "message": "File scrubbed successfully.",
            "original_file_sas_url": sas_original,
            "redacted_file_sas_url": sas_scrubbed,
            "raw_parser_json": raw_form_parser_json,
        })

    except HTTPException:
        # Preserve existing FastAPI HTTP status codes
        raise

    except Exception as e:

        logger.error(
            f"Pipeline error: {e}"
        )

        raise HTTPException(
            500,
            "An error occurred while processing the document."
        )

    finally:

        shutil.rmtree(
            temp_dir,
            ignore_errors=True
        )

        logger.info(
            f"Cleaned temp folder {temp_dir}"
        )


@app.get("/cicd-testing")
def test_cicd():
    return "Test Successful"

if __name__ == "__main__":

    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8001,
        reload=True
    )

    #Test
