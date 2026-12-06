import json
import os
from typing import List,Dict
from src.logger import logger
import re

# Regex definitions kept but no longer used for ID filtering
def luhn_check(card_number: str)-> bool:
    num=re.sub(r"\D","",card_number)
    if len(num)<13 or len(num)>19:
        return False
    total=0
    reverse_digits=num[::-1]

    for i, d in enumerate(reverse_digits):
        n=int(d)
        if i%2==1:
            n*=2
            if n>9:
                n-=9
        total +=n
    return total%10==0

CREDIT_CARD_REGEX=re.compile(r"\b(?:\d[-]?){13,19}\b")
SSN_REGEX = re.compile(
    r"\b(?!000|666|9\d\d)\d{3}[- ]?(?!00)\d{2}[- ]?(?!0000)\d{4}\b"
)

PHONE_REGEX=re.compile(r"\b[6-9]\d{9}\b")

def _normalize_box(box_candidate):
    if not box_candidate:
        return[]
    if isinstance(box_candidate,list):
        verts=[v for v in box_candidate if isinstance(v,dict) and ("x" in v or "y" in v)]
        return verts[:4] if verts else []
    return []

def extract_entities_from_google_form_json(input_json_path: str,output_path: str=None):

    if not os.path.exists(input_json_path):
        raise FileNotFoundError(f"Input JSON not found {input_json_path}")
    
    with open(input_json_path,"r",encoding="utf-8") as f:
        data=json.load(f)

    extracted_entities=[]

    # ⭐ ADDED date_time
    target_types={"organization","person","id","email","url","date_time","phone","address"}

    seen = set()
    for entity in data.get("entities", []):
        # Form Parser can return generic entities at the top level as well as
        # nested properties. The original loop silently discarded top-level PII.
        for prop in [entity, *entity.get("properties", [])]:

            ent_type = prop.get("type") or prop.get("type_", "")
            ent_type = ent_type.lower()

            if ent_type not in target_types:
                continue

            anchor = prop.get("textAnchor") or prop.get("text_anchor") or {}
            mention_text = prop.get("mentionText") or prop.get("mention_text") or anchor.get("content", "")
            if not mention_text.strip():
                continue

            # ⭐ NEW: REMOVE ALL ID VALIDATION — scrub ALL IDs
            if ent_type == "id":
                text = mention_text.strip()
                # no validation → keep all IDs
                pass

            # ⭐ NEW: date_time just passes through
            if ent_type == "date_time":
                pass

            # Extract bounding box
            page_anchor = prop.get("pageAnchor") or prop.get("page_anchor", {})
            page_refs = page_anchor.get("pageRefs") or page_anchor.get("page_refs") or []
            box = []
            page_index = 0

            if page_refs:
                ref = page_refs[0]
                page_index = int(ref.get("page", 0))
                bp = ref.get("boundingPoly") or ref.get("bounding_poly", {})
                box = (
                    bp.get("normalizedVertices")
                    or bp.get("normalized_vertices")
                    or bp.get("vertices")
                    or []
                )

            box = _normalize_box(box)

            key = (ent_type, mention_text.strip(), page_index, json.dumps(box, sort_keys=True))
            if key in seen:
                continue
            seen.add(key)
            extracted_entities.append({
                "type": ent_type,
                "text": mention_text.strip(),
                "box": box,
                "page_index": page_index,
                "confidence": prop.get("confidence"),
            })

    logger.info(f" Extracted {len(extracted_entities)} entities for scrubbing.")

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    output_dir = os.path.join(base_dir, "output")
    os.makedirs(output_dir, exist_ok=True)

    if output_path is None:
        output_path = os.path.join(output_dir, "filtered_entities.json")

    with open(output_path, "w", encoding="utf-8") as out:
        json.dump(extracted_entities, out, indent=2)

    logger.info(f"💾 Entities saved to: {output_path}")
    return output_path
