import os
import base64
import requests
from dotenv import load_dotenv
from src.logger import logger
from src.config import ALLOWED_FILE_TYPES
import msal
 
# Load environment variables
load_dotenv()
 
# Microsoft Graph (scrubber-specific env names)
SCRUB_GRAPH_TENANT_ID = os.getenv("SCRUB_GRAPH_TENANT_ID")
SCRUB_GRAPH_CLIENT_ID = os.getenv("SCRUB_GRAPH_CLIENT_ID")
SCRUB_GRAPH_CLIENT_SECRET = os.getenv("SCRUB_GRAPH_CLIENT_SECRET")
SCRUB_GRAPH_USER_ID = os.getenv("SCRUB_GRAPH_USER_ID")  # mailbox user e.g. person@example.com
 
GRAPH_AUTHORITY = f"https://login.microsoftonline.com/{SCRUB_GRAPH_TENANT_ID}"
GRAPH_SCOPES = ["https://graph.microsoft.com/.default"]
GRAPH_BASE_URL = "https://graph.microsoft.com/v1.0"
 
# Folder names (inside Inbox)
IMPORT_FOLDER_NAME = "Demo Scrub"
PROCESSED_FOLDER_NAME = "ProcessedScrub"
 
# Local scrubber endpoint (unchanged behavior)
SCRUB_API_URL = os.getenv("SCRUB_API_URL")
SCRUBBER_INTERNAL_API_KEY = os.getenv("SCRUBBER_INTERNAL_API_KEY")
 
# MSAL app
msal_app = msal.ConfidentialClientApplication(
    SCRUB_GRAPH_CLIENT_ID,
    authority=GRAPH_AUTHORITY,
    client_credential=SCRUB_GRAPH_CLIENT_SECRET,
)
 
# cache folder IDs
_import_folder_id = None
_processed_folder_id = None
 
 
# ============================================================
#                    AUTH TOKEN
# ============================================================
def get_access_token():
    try:
        result = msal_app.acquire_token_silent(GRAPH_SCOPES, account=None)
        if not result:
            result = msal_app.acquire_token_for_client(scopes=GRAPH_SCOPES)
 
        if "access_token" not in result:
            logger.error(f"Failed to acquire Graph token: {result.get('error_description')}")
            return None
 
        return result["access_token"]
 
    except Exception as e:
        logger.error(f"Exception while acquiring token: {e}")
        return None
 
 
# ============================================================
#                LOOKUP FOLDERS INSIDE INBOX ONLY
# ============================================================
def get_inbox_folder_id(access_token):
    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{GRAPH_BASE_URL}/users/{SCRUB_GRAPH_USER_ID}/mailFolders/inbox"
 
    resp = requests.get(url, headers=headers)
    if resp.status_code != 200:
        logger.error(f"Failed to get Inbox folder: {resp.status_code} {resp.text}")
        return None
 
    return resp.json().get("id")
 
 
def list_child_folders(access_token, parent_folder_id):
    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{GRAPH_BASE_URL}/users/{SCRUB_GRAPH_USER_ID}/mailFolders/{parent_folder_id}/childFolders"
 
    resp = requests.get(url, headers=headers)
    if resp.status_code != 200:
        logger.error(f"Failed to list child folders: {resp.status_code} {resp.text}")
        return []
 
    return resp.json().get("value", [])
 
 
def get_folder_id_by_name(access_token, target_name):
    logger.info(f"Searching for folder '{target_name}' inside Inbox...")
 
    inbox_id = get_inbox_folder_id(access_token)
    if not inbox_id:
        logger.error("Inbox folder not found.")
        return None
 
    child_folders = list_child_folders(access_token, inbox_id)
 
    for folder in child_folders:
        if folder.get("displayName", "").lower() == target_name.lower():
            folder_id = folder.get("id")
            logger.info(f"Found folder '{target_name}' inside Inbox with ID {folder_id}")
            return folder_id
 
    logger.error(f"Folder '{target_name}' not found inside Inbox.")
    return None
 
 
def ensure_folder_ids(access_token):
    global _import_folder_id, _processed_folder_id
 
    if not _import_folder_id:
        _import_folder_id = get_folder_id_by_name(access_token, IMPORT_FOLDER_NAME)
 
    if not _processed_folder_id:
        _processed_folder_id = get_folder_id_by_name(access_token, PROCESSED_FOLDER_NAME)
 
    return _import_folder_id, _processed_folder_id
 
 
# ============================================================
#            GET UNREAD MESSAGES FROM IMPORT FOLDER
# ============================================================
def get_unread_messages_from_import_folder(access_token, folder_id, top=25):
    headers = {"Authorization": f"Bearer {access_token}"}
    params = {
        "$filter": "isRead eq false",
        "$select": "id,subject,from,hasAttachments",
        "$orderby": "receivedDateTime desc",
        "$top": str(top)
    }
 
    url = f"{GRAPH_BASE_URL}/users/{SCRUB_GRAPH_USER_ID}/mailFolders/{folder_id}/messages"
    resp = requests.get(url, headers=headers, params=params)
 
    if resp.status_code != 200:
        logger.error(f"Failed to fetch messages from {IMPORT_FOLDER_NAME}: {resp.status_code} {resp.text}")
        return []
 
    data = resp.json()
    return data.get("value", [])
 
 
# ============================================================
#                      ATTACHMENTS
# ============================================================
def extract_attachments_from_graph(message_id, access_token):
    headers = {"Authorization": f"Bearer {access_token}"}
    url = f"{GRAPH_BASE_URL}/users/{SCRUB_GRAPH_USER_ID}/messages/{message_id}/attachments"
 
    resp = requests.get(url, headers=headers)
    if resp.status_code != 200:
        logger.error(f"Failed to fetch attachments: {resp.status_code} {resp.text}")
        return []
 
    attachments = []
    for att in resp.json().get("value", []):
        if att.get("@odata.type") != "#microsoft.graph.fileAttachment":
            continue
 
        filename = att.get("name")
        if not filename:
            continue
 
        ext = filename.split(".")[-1].lower()
        if ext not in ALLOWED_FILE_TYPES:
            logger.info(f"Skipping unsupported attachment: {filename}")
            continue
 
        content_b64 = att.get("contentBytes")
        if not content_b64:
            continue
 
        file_bytes = base64.b64decode(content_b64)
        attachments.append((filename, file_bytes))
 
    return attachments
 
 
# ============================================================
#               MOVE MESSAGE TO PROCESSED FOLDER
# ============================================================
def move_message_to_processed(message_id, access_token, processed_folder_id):
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    url = f"{GRAPH_BASE_URL}/users/{SCRUB_GRAPH_USER_ID}/messages/{message_id}/move"
    body = {"destinationId": processed_folder_id}
 
    resp = requests.post(url, headers=headers, json=body)
    if resp.status_code not in (200, 201):
        logger.error(f"Failed to move message {message_id} to {PROCESSED_FOLDER_NAME}: {resp.status_code} {resp.text}")
    else:
        logger.info(f"Moved message {message_id} to {PROCESSED_FOLDER_NAME}")
 
 
# ============================================================
#           SEND EMAIL REPLY (Graph /sendMail)
# ============================================================
def send_email_reply(to_email, pdf_bytes, original_filename, access_token):
    """
    Sends reply using app-only Graph /sendMail on behalf of the mailbox user.
    The visible 'from' is SCRUB_GRAPH_USER_ID (mailbox user). If you need an alias,
    configure it in Exchange and set the 'from' address here accordingly.
    """
    try:
        headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
        attachment_content_b64 = base64.b64encode(pdf_bytes).decode("utf-8")
 
        message = {
            "message": {
                "subject": f"Scrubbed file: {original_filename}",
                "from": {"emailAddress": {"address": SCRUB_GRAPH_USER_ID}},
                "replyTo": [{"emailAddress": {"address": SCRUB_GRAPH_USER_ID}}],
                "body": {
                    "contentType": "Text",
                    "content": "Thank You for Choosing Softiva!\nYour document has been successfully scrubbed.\n\nRegards,\nScrubbing Service"
                },
                "toRecipients": [{"emailAddress": {"address": to_email}}],
                "attachments": [
                    {
                        "@odata.type": "#microsoft.graph.fileAttachment",
                        "name": f"scrubbed_{original_filename}.pdf",
                        "contentType": "application/pdf",
                        "contentBytes": attachment_content_b64,
                    }
                ],
            },
            "saveToSentItems": True,
        }
 
        url = f"{GRAPH_BASE_URL}/users/{SCRUB_GRAPH_USER_ID}/sendMail"
        resp = requests.post(url, headers=headers, json=message)
 
        if resp.status_code not in (200, 202):
            logger.error(f"Failed to send email: {resp.status_code} {resp.text}")
        else:
            logger.info(f"Sent scrubbed file to {to_email}")
 
    except Exception as e:
        logger.error(f"Exception sending reply: {e}")
 
 
# ============================================================
#           CALL SCRUB API (local)
# ============================================================
def call_scrub_api(filename, file_bytes):
    try:
        files = {"file": (filename, file_bytes)}
        headers={"X-Internal-API-Key": SCRUBBER_INTERNAL_API_KEY}  # Internal API key for authentication
        logger.info(f"Sending file to scrubber API: {filename}")
 
        response = requests.post(SCRUB_API_URL, files=files, headers=headers)
        response.raise_for_status()
 
        result = response.json()
 
        # Scrubber API returns SAS URLs, similar to redaction
        sas_url = result.get("redacted_file_sas_url")
        if not sas_url:
            logger.error("Scrubber API did not return redacted_file_sas_url")
            return None
 
        logger.info("Downloading scrubbed PDF from SAS URL...")
        pdf_bytes = requests.get(sas_url).content
        return pdf_bytes
 
    except Exception as e:
        logger.error(f"Scrubbing API error: {e}")
        return None
 
 
# ============================================================
#                     MAIN PROCESS FUNCTION
# ============================================================
def process_inbox():
    """
    Called by main.py background thread.
    Only scans Inbox -> Demo Scrub folder for unread messages.
    """
    try:
        access_token = get_access_token()
        if not access_token:
            logger.error("No access token available - skipping cycle")
            return
 
        import_folder_id, processed_folder_id = ensure_folder_ids(access_token)
        if not import_folder_id or not processed_folder_id:
            logger.error("Missing folder IDs - ensure Demo Scrub and ProcessedScrub exist inside Inbox")
            return
 
        messages = get_unread_messages_from_import_folder(access_token, import_folder_id)
        if not messages:
            logger.info(f"{IMPORT_FOLDER_NAME} folder is empty.")
            return
 
        logger.info(f"Found {len(messages)} unread email(s) in {IMPORT_FOLDER_NAME}")
 
        for msg in messages:
            msg_id = msg.get("id")
            subject = msg.get("subject", "(no subject)")
            sender = msg.get("from", {}).get("emailAddress", {}).get("address", "(unknown)")
 
            logger.info(f"Processing email from {sender}: {subject}")
 
            attachments = extract_attachments_from_graph(msg_id, access_token)
            if not attachments:
                logger.info("No supported attachments found. Moving to processed folder.")
                move_message_to_processed(msg_id, access_token, processed_folder_id)
                continue
 
            for filename, file_bytes in attachments:
                logger.info(f"Processing attachment: {filename}")
                scrubbed_pdf = call_scrub_api(filename, file_bytes)
                if scrubbed_pdf:
                    send_email_reply(sender, scrubbed_pdf, filename, access_token)
                else:
                    logger.error("Scrubbing failed for this attachment")
 
            move_message_to_processed(msg_id, access_token, processed_folder_id)
 
    except Exception as e:
        logger.error(f"Graph inbox processing error: {e}")
