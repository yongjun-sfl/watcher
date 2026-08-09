# parser.py
import os
import time
from typing import Optional, Literal
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

import config

API_KEY = getattr(config, 'GEMINI_API_KEY', None) or os.getenv("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY)


class DriverReport(BaseModel):
    is_work_related: bool = Field(
        description="True ONLY if sent by an authorized active driver reporting an actual movement for themselves. False if sent by dispatcher/manager or if message is a comment/instruction."
    )
    driver_name: Optional[str] = Field(default=None)
    status: Literal["En Route", "Arrived", "Loaded", "Unloaded", "Delayed", "Off Duty", "Unknown"]
    trailer_number: Optional[str] = Field(default=None, description="Trailer ID/number if mentioned (e.g. '77157')")
    load_status: Optional[Literal["Empty", "Loaded"]] = Field(default=None, description="Whether trailer is empty or loaded")
    origin_facility_code: Optional[str] = Field(default=None, description="Origin warehouse code (e.g. '300', '200', 'e2f', 'e2r', 'cash', 'sds')")
    destination_facility_code: Optional[str] = Field(default=None, description="Destination warehouse code (e.g. '200', '300', 'e2f', 'e2r', 'sds', 'pactra')")
    dock_number: Optional[str] = Field(default=None, description="Dock door, bay, or 'Yard' drop location (e.g. 'Yard 06', 'dock 12')")
    raw_location_string: Optional[str] = Field(default=None)
    translated_notes: Optional[str] = Field(default=None, description="English translation or notes about driver-specific mapping")


class ImageExtractionResult(BaseModel):
    is_document: bool = Field(
        description="True if image/file is paper paperwork, receipt, scale ticket, daily log sheet, or official document."
    )
    image_type: Literal[
        "BOL_Shipper_Only", 
        "BOL_Fully_Signed", 
        "Daily_Paper_Log", 
        "Other_Document", 
        "Trailer_Photo", 
        "Seal_Photo", 
        "Under_Trailer_Photo", 
        "Unknown"
    ]
    log_date: Optional[str] = Field(
        default=None, 
        description="Date written on the daily paper log sheet (YYYY-MM-DD or MM/DD/YYYY) if image_type == 'Daily_Paper_Log'"
    )
    cargo_type: Literal["RM", "FG", "Unknown"] = Field(
        default="Unknown", 
        description="RM = Raw Materials, FG = Finished Goods / Carpet / Finished Flooring"
    )
    doc_ref_type: Optional[Literal["BOL", "DELIVERY_NO", "RESERVATION_NO", "DAILY_LOG", "SCALE_TICKET", "UNKNOWN"]] = "UNKNOWN"
    doc_ref_no: Optional[str] = Field(default=None)
    trailer_number: Optional[str] = Field(default=None)
    shipper_signed: bool = Field(default=False, description="True if Shipper / Driver signature box is signed")
    receiver_signed: bool = Field(default=False, description="True if Receiver / Consignee signature box is signed")
    missing_signature_warning: Optional[str] = Field(
        default=None, 
        description="Flag if FG delivery BOL is missing receiver signature"
    )


def parse_message_with_llm(
    message_text: str, 
    driver_id: Optional[str] = None, 
    driver_name: Optional[str] = None,
    max_retries: int = 4
) -> DriverReport:
    """
    Parses driver text messages into structured dispatch data using semantic intent rules.
    Enforces ALLOWED_DRIVER_IDS whitelist dynamically from config.py.
    """
    # Dynamically read allowed driver IDs from config on each function call
    raw_allowed_ids = getattr(config, 'ALLOWED_DRIVER_IDS', [])
    allowed_ids = []
    for item in raw_allowed_ids:
        try:
            allowed_ids.append(int(item))
        except (ValueError, TypeError):
            pass

    try:
        numeric_driver_id = int(driver_id) if driver_id else None
    except (ValueError, TypeError):
        numeric_driver_id = None

    # HARD TELEGRAM ID WHITELIST CHECK
    if allowed_ids and numeric_driver_id not in allowed_ids:
        print(f"🛑 Non-driver / Dispatcher message detected (Sender ID: {driver_id}, Name: {driver_name}). Setting is_work_related = False.")
        return DriverReport(
            is_work_related=False,
            driver_name=driver_name,
            status="Unknown",
            translated_notes=f"Ignored non-driver sender ID {driver_id}"
        )

    driver_context = f"Sender ID: {driver_id} | Sender Name: {driver_name or 'Unknown'}"

    prompt = f"""
    You are an expert freight logistics parser. Analyze the intent and semantics of driver updates in English and Korean.

    CONTEXT:
    {driver_context}

    1. WORK-RELATED CLASSIFICATION:
       - `is_work_related = true` ONLY if this driver reports an active, real-time movement or status update for themselves.
       - `is_work_related = false` for general chatter, questions, order instructions, or dispatcher comments.

    2. SEMANTIC LOAD STATUS INFERENCE (CRITICAL):
       - **LOADED:** Infer `load_status = "Loaded"` whenever the message implies handling freight or cargo. This includes phrases mentioning "load", "loaded", "cargo", "freight", "full", "상차", "짐", or picking up an active load.
       - **EMPTY:** Infer `load_status = "Empty"` ONLY if the driver explicitly indicates an unladen trailer, bobtail, or empty equipment ("empty", "공차", "엠티").
       - **DEFAULT:** Do not return "Unknown" if the message clearly describes freight movement—deduce whether it is Empty or Loaded based on the core action.

    3. SEMANTIC ACTION INFERENCE:
       - **Loaded:** Driver is picking up, loading, or departing with freight.
       - **Unloaded:** Driver is dropping a trailer, unloading cargo, or delivering.
       - **Arrived:** Driver has reached a facility, gate, dock, or yard.
       - **En Route:** Driver is driving or departing toward a facility.

    4. DRIVER-SPECIFIC MAPPINGS:
       - **Sukwhan Yun / 윤석환 (ID '6619801377'):** "pactra" / "팩트라" refers to SDS warehouse at facility code "200".
       - **All Other Driver IDs:** "pactra" refers to facility code "PACTRA".

    5. FACILITY CODES & DOCKS:
       - "E2" = Eagle 2 Factory. Docks: "e2f" = E2 Front (Raw Materials), "e2r" = E2 Rear (Finished Goods).
       - "DO [No]" / "[Facility]yard" / "Dock [No]" -> Extract facility code and set dock_number (e.g. "Yard 06", "Yard").

    Driver Message: "{message_text}"
    """

    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model='gemini-3.5-flash',
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=DriverReport,
                ),
            )
            #return DriverReport.model_validate_json(response.text)
            report = DriverReport.model_validate_json(response.text)
            
            # Post-parse safety: If load_status is missing/Unknown but message implies movement, default to Loaded
            if not report.load_status or report.load_status == "Unknown":
                text_lower = message_text.lower()
                if any(kw in text_lower for kw in ["empty", "공차", "엠티"]):
                    report.load_status = "Empty"
                elif report.is_work_related:
                    report.load_status = "Loaded"
                    
            return report

        except Exception as e:
            if ("503" in str(e) or "UNAVAILABLE" in str(e) or "resource" in str(e).lower()) and attempt < max_retries - 1:
                wait_time = (attempt + 1) * 3
                print(f"⚠️ Gemini 503 Rate Spike. Retrying in {wait_time}s... (Attempt {attempt+1}/{max_retries})")
                time.sleep(wait_time)
            else:
                raise e


def extract_info_from_image(
    image_bytes: bytes, 
    mime_type: str = "image/jpeg",
    max_retries: int = 4
) -> ImageExtractionResult:
    """
    Extracts structured paperwork/photo audit data from images.
    """
    prompt = """
    Analyze this uploaded file/image for freight dispatch audit:
    
    1. DOCUMENT vs PHOTO CLASSIFICATION:
       - Set `is_document = true` if this is paperwork (BOL, Daily Paper Log Sheet, Scale Ticket).
       - Set `is_document = false` if it is a photo of a trailer, seal, undercarriage, or truck.

    2. DETAILED IMAGE TYPE:
       - "Daily_Paper_Log": A filled-out daily paper driver log sheet or shift recap document.
       - "BOL_Shipper_Only": Bill of lading with ONLY shipper/driver signature.
       - "BOL_Fully_Signed": Bill of lading with BOTH shipper AND receiver signatures.
       - "Other_Document": Scale tickets, work orders, interchange receipts.
       - "Trailer_Photo": Physical trailer exterior/door photo.
       - "Seal_Photo": Close-up photo of trailer door lock/bolt seal.
       - "Under_Trailer_Photo": Undercarriage / underneath safety inspection photo.

    3. CARGO TYPE & SIGNATURE AUDIT:
       - Detect if cargo is RM (Raw Materials) vs FG (Finished Goods / Carpet).
       - Check `shipper_signed`: Look at origin/shipper signature section.
       - Check `receiver_signed`: Look at destination/consignee signature section.
       - SPECIAL FG RULE: If Cargo is FG and document is a delivery proof, `receiver_signed` MUST be true. If missing, set `missing_signature_warning = "FG BOL MISSING RECEIVER SIGNATURE"`.

    4. DAILY PAPER LOG HANDLING:
       - If `image_type == "Daily_Paper_Log"`, extract the written shift date into `log_date`.

    5. EXTRACT REFERENCE NUMBERS:
       - Extract BOL #, Delivery #, or Trailer # if clearly visible into `doc_ref_no`.
    """

    for attempt in range(max_retries):
        try:
            response = client.models.generate_content(
                model='gemini-3.5-flash',
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    prompt
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ImageExtractionResult,
                ),
            )
            return ImageExtractionResult.model_validate_json(response.text)
        except Exception as e:
            if ("503" in str(e) or "UNAVAILABLE" in str(e) or "resource" in str(e).lower()) and attempt < max_retries - 1:
                wait_time = (attempt + 1) * 4
                print(f"⚠️ Gemini 503 Rate Spike on image extract. Retrying in {wait_time}s... (Attempt {attempt+1}/{max_retries})")
                time.sleep(wait_time)
            else:
                raise e