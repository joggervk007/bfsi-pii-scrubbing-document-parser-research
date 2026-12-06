import os
import json
import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFont
from src.logger import logger
from faker import Faker
import re

# ============================================================
# CONFIG (SIZE OPTIMIZED, DEPLOYMENT SAFE)
# ============================================================

PDF_DPI = int(os.getenv("PDF_DPI", "150"))  # Reduced DPI (safe for Azure & Docker)

# ============================================================
# FAKER (LOCALE AWARE)
# ============================================================

FAKER_BY_LOCALE = {
    "IN": Faker("en_IN"),
    "US": Faker("en_US"),
    "GB": Faker("en_GB"),
}

DEFAULT_LOCALE = "IN"

def get_faker(locale=DEFAULT_LOCALE):
    return FAKER_BY_LOCALE.get(locale, FAKER_BY_LOCALE[DEFAULT_LOCALE])

# ============================================================
# PATHS
# ============================================================

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
os.makedirs(OUTPUT_DIR, exist_ok=True)

# ============================================================
# ID DETECTION HELPERS
# ============================================================

CREDIT_CARD_REGEX = re.compile(r"\b(?:\d[ -]?){13,19}\b")
SSN_REGEX = re.compile(
    r"\b(?!000|666|9\d\d)\d{3}[- ]?(?!00)\d{2}[- ]?(?!0000)\d{4}\b"
)
PHONE_REGEX = re.compile(r"\b[6-9]\d{9}\b")

def luhn_check(card_number: str) -> bool:
    digits = re.sub(r"\D", "", card_number)
    if not 13 <= len(digits) <= 19:
        return False

    total = 0
    reverse_digits = digits[::-1]
    for i, d in enumerate(reverse_digits):
        n = int(d)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0

def detect_id_subtype(text: str) -> str:
    if CREDIT_CARD_REGEX.search(text) and luhn_check(text):
        return "credit_card"
    if SSN_REGEX.search(text):
        return "ssn"
    if PHONE_REGEX.search(text):
        return "phone"
    return "generic"

# ============================================================
# HELPERS (UNCHANGED)
# ============================================================

def _is_normalized_vertex_list(vertices):
    try:
        return all(abs(v.get("x", 0)) <= 1.5 and abs(v.get("y", 0)) <= 1.5 for v in vertices)
    except Exception:
        return False

def is_raster_pdf_page(page) -> bool:
    text = page.get_text("dict")
    return not any(block["type"] == 0 for block in text.get("blocks", []))

def normalize_pdf_font(fontname: str, is_bold: bool) -> str:
    return "Helvetica-Bold" if is_bold else "Helvetica"

def enforce_original_case(original: str, text: str) -> str:
    if original.replace(" ", "").isupper():
        return text.upper()
    if original.replace(" ", "").islower():
        return text.lower()
    return text

def norm(v):
    return int(round(v))

# ============================================================
# FAKE VALUE GENERATION (UNCHANGED)
# ============================================================

def generate_fake_value(ent_type, original, locale=DEFAULT_LOCALE):
    fake = get_faker(locale)
    ent_type = (ent_type or "").lower()

    if ent_type == "person":
        name = f"{fake.first_name()} {fake.last_name()}"
        return enforce_original_case(original, name[:len(original)].rstrip())

    if ent_type == "organization":
        company = fake.company()
        suffix = fake.company_suffix()
        if suffix.lower() not in company.lower():
            company = f"{company} {suffix}"
        return enforce_original_case(original, company[:len(original)].rstrip())

    if ent_type == "email":
        return fake.email()

    if ent_type == "url":
        return fake.url()

    if ent_type == "date_time":
        return fake.date_this_decade().strftime("%Y/%m/%d")

    if ent_type == "id":
        subtype = detect_id_subtype(original)

        if subtype == "credit_card":
            return fake.credit_card_number()
        if subtype == "ssn":
            return fake.ssn()
        if subtype == "phone":
            return fake.phone_number()

        digits = re.sub(r"\D", "", original)
        fake_digits = "".join(str(fake.random_digit()) for _ in digits)

        result = list(original)
        digit_idx = 0
        for i, ch in enumerate(result):
            if ch.isdigit() and digit_idx < len(fake_digits):
                result[i] = fake_digits[digit_idx]
                digit_idx += 1

        return "".join(result)
    if ent_type=="phone":
        return fake.phone_number()

    if ent_type=="address":
        return fake.address().replace("\n",", ")
    

    return fake.word()

# ============================================================
# IMAGE SCRUBBING (SIZE OPTIMIZED, LOGIC UNCHANGED)
# ============================================================

def _get_font():
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None

def _scrub_image_object(image: Image.Image, entities):
    draw = ImageDraw.Draw(image)
    w, h = image.size

    TARGET = {"person", "organization", "id", "email", "url", "date_time","phone","address"}
    font_path = _get_font()

    for ent in entities:
        etype = (ent.get("type") or "").lower()
        if etype not in TARGET:
            continue

        box = ent.get("box", [])
        if len(box) < 4:
            continue

        if _is_normalized_vertex_list(box):
            box = [{"x": v["x"] * w, "y": v["y"] * h} for v in box]

        x0, y0 = norm(box[0]["x"]), norm(box[0]["y"])
        x1, y1 = norm(box[2]["x"]), norm(box[2]["y"])

        draw.rectangle([x0, y0, x1, y1], fill="white")

        fake_text = generate_fake_value(etype, ent.get("text", ""))
        font_size = max(8, y1 - y0)
        font = ImageFont.truetype(font_path, font_size) if font_path else ImageFont.load_default()

        ascent, descent = font.getmetrics()
        text_y = y0 + max(0, (y1 - y0 - ascent - descent) // 2)
        draw.text((x0 + 1, text_y), fake_text, fill="black", font=font)

    return image

# ============================================================
# MAIN SCRUBBER (SIZE OPTIMIZED)
# ============================================================

def scrub_pdf(input_pdf_path, entities_json_path, locale=DEFAULT_LOCALE):
    logger.info("🧽 Starting scrubbing pipeline")

    with open(entities_json_path, "r", encoding="utf-8") as f:
        entities = json.load(f)

    original_filename = os.path.basename(input_pdf_path)
    name, ext = os.path.splitext(original_filename)

    output_pdf_path = os.path.join(
        OUTPUT_DIR,
        f"{name}_scrubbed{ext}"
     )

    doc = fitz.open(input_pdf_path)
    new_doc = fitz.open()

    for page_index in range(len(doc)):
        page = doc[page_index]

        if is_raster_pdf_page(page):
            pix = page.get_pixmap(dpi=PDF_DPI, alpha=False)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            img = _scrub_image_object(img, entities)

            tmp = os.path.join(OUTPUT_DIR, f"_raster_{page_index}.jpg")
            img.save(
                tmp,
                format="JPEG",
                quality=85,
                optimize=True,
                subsampling=2,
            )

            scale = 72 / PDF_DPI
            page_w = img.width * scale
            page_h = img.height * scale

            p = new_doc.new_page(width=page_w, height=page_h)
            p.insert_image(p.rect, filename=tmp)
            os.remove(tmp)
            continue

        pw, ph = page.rect.width, page.rect.height
        new_page = new_doc.new_page(width=pw, height=ph)
        new_page.show_pdf_page(new_page.rect, doc, page_index)

        for ent in entities:
            if ent.get("page_index") != page_index:
                continue

            etype = (ent.get("type") or "").lower()
            if etype not in {"person", "organization", "id", "email", "url", "date_time","phone","address"}:
                continue

            box = ent.get("box", [])
            if len(box) < 4:
                continue

            rect = fitz.Rect(
                box[0]["x"] * pw,
                box[0]["y"] * ph,
                box[2]["x"] * pw,
                box[2]["y"] * ph,
            )

            fake_text = generate_fake_value(etype, ent.get("text", ""), locale)

            fontsize = 0
            raw_font = None

            for block in page.get_text("dict")["blocks"]:
                if block["type"] != 0:
                    continue
                for line in block["lines"]:
                    for span in line["spans"]:
                        if fitz.Rect(span["bbox"]).intersects(rect):
                            if span["size"] > fontsize:
                                fontsize = span["size"]
                                raw_font = span["font"]

            if fontsize == 0:
                fontsize = rect.height

            safe_font = normalize_pdf_font(raw_font, is_bold=fontsize > 14)

            new_page.draw_rect(rect, fill=(1, 1, 1), color=None)

            while fitz.get_text_length(fake_text, fontsize=fontsize, fontname=safe_font) > rect.width:
                fontsize -= 0.5
                if fontsize < 4:
                    break

            text_y = rect.y0 + (rect.height - fontsize) / 2 + fontsize * 0.85

            new_page.insert_text(
                (rect.x0 + 1, text_y),
                fake_text,
                fontsize=fontsize,
                fontname=safe_font,
                color=(0, 0, 0),
            )

    new_doc.save(
        output_pdf_path,
        deflate=True,
        garbage=4,
        clean=True,
    )

    new_doc.close()
    doc.close()

    logger.info(f"✔ Scrubbed PDF saved: {output_pdf_path}")
    return output_pdf_path
