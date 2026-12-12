import re
import os
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any, Dict, Optional
from collections.abc import Mapping

from google.protobuf.struct_pb2 import Struct

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from dotenv import load_dotenv
from supabase import create_client, Client
from fastapi.middleware.cors import CORSMiddleware

from google.cloud import dialogflowcx_v3 as dialogflow
from google.api_core.exceptions import GoogleAPICallError


# ==========================================
# ENVIRONMENT CONFIGURATION
# ==========================================

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_KEY")

DIALOGFLOW_PROJECT_ID = os.getenv("DIALOGFLOW_PROJECT_ID")
DIALOGFLOW_LOCATION = os.getenv(
    "DIALOGFLOW_LOCATION",
    "asia-south1"
)
DIALOGFLOW_AGENT_ID = os.getenv("DIALOGFLOW_AGENT_ID")

if not SUPABASE_URL or not SUPABASE_KEY:
    raise ValueError(
        "Supabase URL or Key is missing in .env file"
    )

if not DIALOGFLOW_PROJECT_ID or not DIALOGFLOW_AGENT_ID:
    raise ValueError(
        "Dialogflow project ID or agent ID is missing in .env file"
    )


# ==========================================
# SUPABASE CONNECTION
# ==========================================

supabase: Client = create_client(
    SUPABASE_URL,
    SUPABASE_KEY
)


# ==========================================
# FASTAPI APPLICATION
# ==========================================

app = FastAPI(
    title="Appointment Management API"
)


# ==========================================
# CORS CONFIGURATION
# ==========================================

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5500",
        "http://127.0.0.1:5500",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==========================================
# REQUEST MODELS
# ==========================================

class ChatRequest(BaseModel):
    message: str
    session_id: Optional[str] = None


class WebhookRequest(BaseModel):
    sessionInfo: Dict[str, Any] = Field(
        default_factory=dict
    )
    fulfillmentInfo: Dict[str, Any] = Field(
        default_factory=dict
    )
    pageInfo: Dict[str, Any] = Field(
        default_factory=dict
    )


class StatusUpdate(BaseModel):
    status: str


# ==========================================
# SESSION STATE
# ==========================================

pending_actions: Dict[str, str] = {}
session_pages: Dict[str, str] = {}


# ==========================================
# INDIA DATE/TIME HELPERS
# ==========================================

def india_now() -> datetime:
    return datetime.now(
        ZoneInfo("Asia/Kolkata")
    )


def india_today() -> date:
    return india_now().date()


# ==========================================
# YEAR-LESS DATE HELPER
# ==========================================

def with_year(parsed: date, today: date) -> date:
    """
    User year cheppakapothe (e.g. "5 january", "5/1"):
    ee year lo aa date already poyite, next year teesukovali.
    """
    candidate = parsed.replace(year=today.year)

    if candidate < today:
        candidate = candidate.replace(year=today.year + 1)

    return candidate


# ==========================================
# SPOKEN APPOINTMENT DATE PARSER
# ==========================================

def parse_spoken_appointment_date(
    message: str
) -> Optional[date]:

    raw = str(message or "").strip().lower()

    cleaned = re.sub(
        r"[^a-z0-9/ -]",
        " ",
        raw
    )

    cleaned = re.sub(
        r"\s+",
        " ",
        cleaned
    ).strip()

    today = india_today()

    cleaned = re.sub(
        r"^(?:i can come|i am available|i'm available|"
        r"i will come|i would prefer|i prefer|"
        r"my appointment is|appointment on|on|for)\s+",
        "",
        cleaned
    ).strip()

    # Voice input: "15th december", "december 1st", "15th of december"
    cleaned = re.sub(
        r"\b(\d{1,2})(?:st|nd|rd|th)\b",
        r"\1",
        cleaned
    )
    cleaned = re.sub(r"\bof\b", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    if cleaned == "today":
        return today

    if cleaned == "tomorrow":
        return today + timedelta(days=1)

    if cleaned == "day after tomorrow":
        return today + timedelta(days=2)

    weekdays = {
        "monday": 0,
        "tuesday": 1,
        "wednesday": 2,
        "thursday": 3,
        "friday": 4,
        "saturday": 5,
        "sunday": 6,
    }

    weekday_match = re.search(
        r"\b(?:(this|next)\s+)?"
        r"(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        cleaned
    )

    if weekday_match:
        qualifier, weekday_name = weekday_match.groups()

        delta = (
            weekdays[weekday_name] - today.weekday()
        ) % 7

        if qualifier == "next":
            delta = delta + 7 if delta != 0 else 7

        return today + timedelta(days=delta)

    numeric_formats = [
        "%Y-%m-%d",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d/%m",
        "%d-%m",
    ]

    for fmt in numeric_formats:
        try:
            parsed = datetime.strptime(
                cleaned,
                fmt
            ).date()

            if fmt in ("%d/%m", "%d-%m"):
                parsed = with_year(parsed, today)

            return parsed

        except ValueError:
            continue

    month_formats = [
        "%d %B %Y",
        "%d %b %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%d %B",
        "%d %b",
        "%B %d",
        "%b %d",
    ]

    for fmt in month_formats:
        try:
            parsed = datetime.strptime(
                cleaned,
                fmt
            ).date()

            if fmt in (
                "%d %B",
                "%d %b",
                "%B %d",
                "%b %d",
            ):
                parsed = with_year(parsed, today)

            return parsed

        except ValueError:
            continue

    return None


# ==========================================
# NEW BOOKING DETECTION
# ==========================================

def is_new_booking_request(
    message: str
) -> bool:

    text = re.sub(
        r"\s+",
        " ",
        str(message or "").lower()
    ).strip()

    if re.search(
        r"\b(check|view|see|cancel|reschedule)\b",
        text
    ):
        return False

    return bool(
        re.search(
            r"\b(book|booking|schedule|make)\b.{0,60}"
            r"\b(appointment|appt)\b",
            text
        )
        or re.search(
            r"\b(appointment|appt)\b.{0,40}"
            r"\b(book|booking|schedule)\b",
            text
        )
    )


# ==========================================
# CONVERT DIALOGFLOW VALUES FOR DEBUG LOGS
# ==========================================

def _to_plain_value(value: Any) -> Any:

    if isinstance(value, Mapping):
        return {
            str(key): _to_plain_value(item)
            for key, item in value.items()
        }

    if isinstance(value, (list, tuple)):
        return [
            _to_plain_value(item)
            for item in value
        ]

    if hasattr(value, "items") and callable(value.items):
        try:
            return {
                str(key): _to_plain_value(item)
                for key, item in value.items()
            }
        except Exception:
            pass

    return value


# ==========================================
# PARSE DIALOGFLOW DATE VALUE
# ==========================================

def parse_date_value(value: Any) -> date:

    if isinstance(value, Mapping):
        return date(
            int(value["year"]),
            int(value["month"]),
            int(value["day"])
        )

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    text = str(value).strip()

    try:
        return date.fromisoformat(text)

    except ValueError:
        pass

    formats = [
        "%B %d, %Y",
        "%B %d %Y",
        "%b %d, %Y",
        "%b %d %Y",
        "%d %B %Y",
        "%d %b %Y",
    ]

    for fmt in formats:
        try:
            return datetime.strptime(
                text,
                fmt
            ).date()

        except ValueError:
            continue

    raise ValueError(
        "Invalid appointment date."
    )


# ==========================================
# NORMALIZE APPOINTMENT DATE
# ==========================================

def normalize_date(value: Any) -> str:

    try:
        parsed_date = parse_date_value(value)

    except (
        KeyError,
        TypeError,
        ValueError,
        OverflowError
    ):
        raise ValueError(
            "Invalid appointment date. "
            "Please provide a valid date."
        )

    if parsed_date < india_today():
        raise ValueError(
            "Appointment date cannot be in the past. "
            "Please choose today or a future date."
        )

    return parsed_date.isoformat()


# ==========================================
# NORMALIZE CUSTOMER NAME
# ==========================================

def normalize_name(value: Any) -> str:

    if isinstance(value, Mapping):
        return str(
            value.get("name")
            or value.get("original")
            or ""
        ).strip()

    return str(value or "").strip()


# ==========================================
# NORMALIZE APPOINTMENT TIME
# ==========================================

def normalize_time(value: Any) -> str:

    if isinstance(value, Mapping):
        hours = int(value.get("hours", 0))
        minutes = int(value.get("minutes", 0))
        seconds = int(value.get("seconds", 0))

        return (
            f"{hours:02d}:"
            f"{minutes:02d}:"
            f"{seconds:02d}"
        )

    raw = str(value or "").strip()

    if not raw:
        return ""

    for fmt in (
        "%I:%M %p",
        "%I %p",
        "%H:%M",
        "%H:%M:%S",
    ):
        try:
            parsed = datetime.strptime(
                raw.upper(),
                fmt
            )

            return parsed.strftime(
                "%H:%M:%S"
            )

        except ValueError:
            continue

    return raw


# ==========================================
# NORMALIZE SPOKEN APPOINTMENT TIME
# ==========================================

def parse_spoken_appointment_time(
    message: str
) -> Optional[str]:

    text = str(message or "").lower().strip()

    text = re.sub(
        r"\s+",
        " ",
        text
    )

    # Explicit AM / PM:
    # 8 AM, 8:30 AM, 2 PM, 2:30 p.m.

    explicit_match = re.search(
        r"\b(1[0-2]|0?[1-9])"
        r"(?:\s*:\s*([0-5]\d))?"
        r"\s*(a\.?m\.?|p\.?m\.?)\b",
        text
    )

    if explicit_match:
        hour = int(explicit_match.group(1))
        minute = int(
            explicit_match.group(2) or 0
        )

        period = (
            explicit_match.group(3)
            .replace(".", "")
            .upper()
        )

        try:
            parsed = datetime.strptime(
                f"{hour}:{minute:02d} {period}",
                "%I:%M %p"
            )

            return parsed.strftime(
                "%I:%M %p"
            )

        except ValueError:
            return None

    # morning 8 / morning slot 8
    # afternoon 2 / evening slot 6

    before_context = re.search(
        r"\b(morning|afternoon|evening)\b.*?"
        r"\b(1[0-2]|0?[1-9])"
        r"(?:\s*:\s*([0-5]\d))?\b",
        text
    )

    if before_context:
        period = before_context.group(1)
        hour = int(before_context.group(2))
        minute = int(
            before_context.group(3) or 0
        )

    else:
        # 8 in the morning
        # 2 in the afternoon

        after_context = re.search(
            r"\b(1[0-2]|0?[1-9])"
            r"(?:\s*:\s*([0-5]\d))?"
            r".*?\b(morning|afternoon|evening)\b",
            text
        )

        if not after_context:
            return None

        hour = int(after_context.group(1))
        minute = int(
            after_context.group(2) or 0
        )
        period = after_context.group(3)

    if period == "morning":
        if hour == 12:
            return None

        hour24 = hour

    elif period in ("afternoon", "evening"):
        hour24 = (
            12 if hour == 12 else hour + 12
        )

    else:
        return None

    if hour24 > 23:
        return None

    parsed = datetime.strptime(
        f"{hour24:02d}:{minute:02d}",
        "%H:%M"
    )

    return parsed.strftime(
        "%I:%M %p"
    )


# ==========================================
# NORMALIZE INDIAN PHONE NUMBER
# ==========================================

def normalize_phone(
    value: Any
) -> Optional[str]:

    if value is None:
        return None

    raw_text = str(value).lower().strip()

    word_to_digit = {
        "zero": "0",
        "oh": "0",
        "o": "0",
        "one": "1",
        "two": "2",
        "three": "3",
        "four": "4",
        "five": "5",
        "six": "6",
        "seven": "7",
        "eight": "8",
        "ate": "8",
        "nine": "9",
    }

    tokens = re.findall(
        r"[a-z]+|\d+",
        raw_text
    )

    digits = ""

    for token in tokens:
        if token.isdigit():
            digits += token

        elif token in word_to_digit:
            digits += word_to_digit[token]

    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]

    if (
        len(digits) != 10
        or not digits.isdigit()
        or digits[0] not in "6789"
    ):
        return None

    return digits


# ==========================================
# PHONE SEARCH FORMATS
# ==========================================

def phone_search_values(
    phone: str
) -> list:

    return [
        phone,
        "91" + phone,
        "+91" + phone,
    ]


# ==========================================
# CHECK APPOINTMENT IN SUPABASE
# ==========================================

def check_appointment_by_phone(
    phone: str
):

    response = (
        supabase.table("appointments")
        .select("*")
        .in_(
            "phone_number",
            phone_search_values(phone)
        )
        .eq("status", "Confirmed")
        .order("created_at", desc=True)
        .execute()
    )

    return response.data


# ==========================================
# CANCEL APPOINTMENT IN SUPABASE
# ==========================================

def cancel_appointment_by_phone(
    phone: str
):

    response = (
        supabase.table("appointments")
        .update({"status": "Cancelled"})
        .in_(
            "phone_number",
            phone_search_values(phone)
        )
        .eq("status", "Confirmed")
        .execute()
    )

    return response.data
# ==========================================
# HOME ENDPOINT
# ==========================================

@app.get("/")
def home():

    return {
        "message": "Appointment Management API is running"
    }


# ==========================================
# DIALOGFLOW CX CHAT ENDPOINT
# ==========================================

@app.post("/chat")
def chat_with_dialogflow(data: ChatRequest):

    user_message = str(data.message or "").strip()

    if not user_message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty"
        )

    session_id = data.session_id or str(uuid.uuid4())

    previous_page = session_pages.get(
        session_id,
        ""
    )

    # ======================================
    # CHECK / CANCEL PHONE NUMBER FALLBACK
    # ======================================

    pending_action = pending_actions.get(session_id)

    if pending_action:

        phone = normalize_phone(user_message)

        if not phone:
            return {
                "reply": (
                    "Please enter a valid 10-digit "
                    "Indian mobile number."
                ),
                "session_id": session_id,
                "intent": pending_action + "_appointment",
                "match_type": "PHONE_VALIDATION",
                "current_page": "Phone Number Collection"
            }

        try:

            if pending_action == "check":

                appointments = check_appointment_by_phone(
                    phone
                )

                if appointments:

                    appointment = appointments[0]

                    reply = (
                        "Your appointment details: "
                        f"Name: {appointment.get('customer_name', '')}, "
                        f"Date: {appointment.get('appointment_date', '')}, "
                        f"Time: {appointment.get('appointment_time', '')}."
                    )

                else:

                    reply = (
                        "No confirmed appointment found "
                        "for this phone number."
                    )

            elif pending_action == "cancel":

                cancelled = cancel_appointment_by_phone(
                    phone
                )

                if cancelled:

                    reply = (
                        "Your appointment has been "
                        "cancelled successfully!"
                    )

                else:

                    reply = (
                        "No active appointment found "
                        "for this phone number."
                    )

            else:

                reply = "Please try again."

            pending_actions.pop(
                session_id,
                None
            )

            print("\n========== DIRECT CHAT ACTION ==========")
            print("SESSION ID:", session_id)
            print("ACTION:", pending_action)
            print("PHONE:", phone)
            print("REPLY:", reply)
            print("=========================================\n")

            return {
                "reply": reply,
                "session_id": session_id,
                "intent": pending_action + "_appointment",
                "match_type": "DIRECT_SUPABASE_FALLBACK",
                "current_page": "Direct Supabase Action"
            }

        except Exception as error:

            print(
                "DIRECT CHECK/CANCEL ERROR:",
                repr(error)
            )

            raise HTTPException(
                status_code=500,
                detail=(
                    "Unable to process your appointment request."
                )
            )

    # ======================================
    # DIALOGFLOW CX REQUEST
    # ======================================

    try:

        client = dialogflow.SessionsClient(
            client_options={
                "api_endpoint": (
                    f"{DIALOGFLOW_LOCATION}-dialogflow.googleapis.com"
                )
            }
        )

        session = client.session_path(
            project=DIALOGFLOW_PROJECT_ID,
            location=DIALOGFLOW_LOCATION,
            agent=DIALOGFLOW_AGENT_ID,
            session=session_id
        )

        dialogflow_message = user_message
        spoken_date = None
        spoken_time = None

        # ======================================
        # DATE NORMALIZATION
        # ======================================

        if "date collection" in previous_page.lower():

            message_lower = user_message.lower()

            if re.search(
                r"\byesterday\b",
                message_lower
            ):

                spoken_date = (
                    india_today() - timedelta(days=1)
                )

            else:

                spoken_date = parse_spoken_appointment_date(
                    user_message
                )

            # Reject past date locally.

            if (
                spoken_date is not None
                and spoken_date < india_today()
            ):

                print("\n========== DATE VALIDATION ==========")
                print("USER MESSAGE:", user_message)
                print("REJECTED DATE:", spoken_date)
                print("TODAY:", india_today())
                print("======================================\n")

                return {
                    "reply": (
                        "That date is in the past. "
                        "Please choose today or a future date."
                    ),
                    "session_id": session_id,
                    "intent": "appointment_date_validation",
                    "match_type": "LOCAL_DATE_VALIDATION",
                    "current_page": previous_page
                }

            if spoken_date is not None:

                dialogflow_message = spoken_date.strftime(
                    "%B %d, %Y"
                )

                print(
                    "VOICE DATE NORMALIZED:",
                    repr(user_message),
                    "->",
                    dialogflow_message
                )

        # ======================================
        # TIME NORMALIZATION
        # ======================================

        if "time collection" in previous_page.lower():

            spoken_time = parse_spoken_appointment_time(
                user_message
            )

            if spoken_time is not None:

                dialogflow_message = spoken_time

                print(
                    "VOICE TIME NORMALIZED:",
                    repr(user_message),
                    "->",
                    dialogflow_message
                )

            else:

                print(
                    "TIME NOT LOCALLY NORMALIZED. "
                    "SENDING ORIGINAL MESSAGE TO DIALOGFLOW:",
                    user_message
                )

        # ======================================
        # CREATE QUERY INPUT
        # ======================================

        text_input = dialogflow.TextInput(
            text=dialogflow_message
        )

        query_input = dialogflow.QueryInput(
            text=text_input,
            language_code="en"
        )

        # ======================================
        # QUERY PARAMETERS
        # ======================================

        query_parameters = {}

        if is_new_booking_request(user_message):

            query_parameters.update({
                "customer_name": None,
                "phone_number": None,
                "appointment_date": None,
                "appointment_time": None
            })

            print(
                "NEW BOOKING DETECTED: "
                "clearing previous booking parameters"
            )

        # NOTE: appointment_date ni query parameter ga override cheyyatledu.
        # Date message ni (December 14, 2026) Dialogflow ye parse chestundi,
        # console lo la ne, appudu form sari ga move avtundi.

        query_params = None

        if query_parameters:

            parameter_struct = Struct()
            parameter_struct.update(
                query_parameters
            )

            query_params = dialogflow.QueryParameters(
                parameters=parameter_struct
            )

        # ======================================
        # DETECT INTENT
        # ======================================

        detect_intent_args = {
            "session": session,
            "query_input": query_input
        }

        if query_params is not None:

            detect_intent_args["query_params"] = (
                query_params
            )

        request = dialogflow.DetectIntentRequest(
            **detect_intent_args
        )

        response = client.detect_intent(
            request=request
        )

        query_result = response.query_result

        # ======================================
        # ACTUAL DIALOGFLOW PAGE
        # ======================================

        current_page = ""

        if query_result.current_page:

            current_page = (
                query_result.current_page.display_name
            )

        # Only save the actual page returned by CX.
        session_pages[session_id] = current_page

        print(
            "ACTUAL DIALOGFLOW PAGE:",
            current_page
        )

        # ======================================
        # EXTRACT BOT RESPONSE
        # ======================================

        response_messages = []

        for message in query_result.response_messages:

            if message.text and message.text.text:

                response_messages.extend(
                    message.text.text
                )

        reply = "\n".join(
            response_messages
        ).strip()

        if not reply:

            reply = (
                "Sorry, I could not understand that. "
                "Please try again."
            )

        # ======================================
        # EXTRACT INTENT AND MATCH TYPE
        # ======================================

        matched_intent = ""
        match_type = ""

        if query_result.match:

            match_type = str(
                query_result.match.match_type
            )

            if query_result.match.intent:

                matched_intent = (
                    query_result.match.intent.display_name
                )

        if (
            not matched_intent
            and query_result.intent
        ):

            matched_intent = (
                query_result.intent.display_name
            )

        # ======================================
        # DIALOGFLOW PARAMETER / FORM DEBUG
        # ======================================

        try:

            extracted_parameters = _to_plain_value(
                query_result.parameters
            )

            print(
                "\n========== DIALOGFLOW PARAMETERS =========="
            )

            print("USER MESSAGE:", user_message)
            print(
                "DIALOGFLOW MESSAGE:",
                dialogflow_message
            )
            print("SESSION ID:", session_id)
            print(
                "SESSION PARAMETERS:",
                extracted_parameters
            )

            if isinstance(
                extracted_parameters,
                dict
            ):

                print(
                    "EXTRACTED APPOINTMENT DATE:",
                    extracted_parameters.get(
                        "appointment_date"
                    )
                )

                print(
                    "EXTRACTED APPOINTMENT TIME:",
                    extracted_parameters.get(
                        "appointment_time"
                    )
                )

            page_form = getattr(
                query_result.current_page,
                "form",
                None
            )

            if (
                page_form
                and page_form.parameters
            ):

                print("PAGE FORM PARAMETERS:")

                for form_parameter in page_form.parameters:

                    parameter_name = (
                        form_parameter.display_name
                    )

                    parameter_value = None

                    if isinstance(
                        extracted_parameters,
                        dict
                    ):

                        parameter_value = (
                            extracted_parameters.get(
                                parameter_name
                            )
                        )

                    print(
                        "PARAMETER:",
                        parameter_name,
                        "| REQUIRED:",
                        form_parameter.required,
                        "| VALUE:",
                        parameter_value
                    )

            else:

                print(
                    "NO FORM PARAMETERS CONFIGURED "
                    "ON CURRENT PAGE"
                )

            print(
                "============================================\n"
            )

        except Exception as debug_error:

            print(
                "PARAMETER / FORM DEBUG ERROR:",
                repr(debug_error)
            )

        # ======================================
        # STORE CHECK / CANCEL ACTION
        # ======================================

        intent_lower = matched_intent.lower()

        if (
            "check" in intent_lower
            and "appointment" in intent_lower
        ):

            pending_actions[session_id] = "check"

            print(
                "PENDING ACTION SAVED:",
                session_id,
                "check"
            )

        elif (
            "cancel" in intent_lower
            and "appointment" in intent_lower
        ):

            pending_actions[session_id] = "cancel"

            print(
                "PENDING ACTION SAVED:",
                session_id,
                "cancel"
            )

        # ======================================
        # FINAL DEBUG
        # ======================================

        print("\n========== DIALOGFLOW CHAT DEBUG ==========")
        print("USER MESSAGE:", user_message)
        print(
            "DIALOGFLOW MESSAGE:",
            dialogflow_message
        )
        print("SESSION ID:", session_id)
        print("MATCHED INTENT:", matched_intent)
        print("MATCH TYPE:", match_type)
        print("CURRENT PAGE:", current_page)
        print("BOT REPLY:", reply)
        print("===========================================\n")

        # ======================================
        # FINAL RESPONSE
        # ======================================

        return {
            "reply": reply,
            "session_id": session_id,
            "intent": matched_intent,
            "match_type": match_type,
            "current_page": current_page
        }

    except GoogleAPICallError as error:

        print(
            "DIALOGFLOW API ERROR:",
            repr(error)
        )

        raise HTTPException(
            status_code=502,
            detail="Dialogflow API request failed."
        )

    except Exception as error:

        print(
            "CHAT ENDPOINT ERROR:",
            repr(error)
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to process the chat request."
        )
    # ==========================================
# DIALOGFLOW CX WEBHOOK
# ==========================================

@app.post("/webhook")
def dialogflow_webhook(data: WebhookRequest):

    print("\n========== WEBHOOK RECEIVED ==========")

    request_data = data.dict()

    print("FULL REQUEST:", request_data)

    parameters = (
        data.sessionInfo.get("parameters", {})
        or {}
    )

    tag = data.fulfillmentInfo.get(
        "tag",
        ""
    )

    page_info = data.pageInfo or {}

    print("WEBHOOK TAG:", tag)
    print("PARAMETERS:", parameters)
    print("PAGE INFO:", page_info)

    # ======================================
    # VALIDATE APPOINTMENT DATE
    # ======================================

    
    # ======================================
    # VALIDATE APPOINTMENT DATE
    # ======================================

    if tag == "validate_appointment_date":

        appointment_date = parameters.get(
            "appointment_date"
        )


        # Fallback: read date from page form info.

        if appointment_date is None:

            form_info = page_info.get(
                "formInfo",
                {}
            ) or {}

            parameter_info_list = form_info.get(
                "parameterInfo",
                []
            ) or []

            for parameter_info in parameter_info_list:

                if (
                    parameter_info.get("displayName")
                    == "appointment_date"
                ):

                    appointment_date = parameter_info.get(
                        "value"
                    )

                    break

        print(
            "RAW APPOINTMENT DATE:",
            appointment_date
        )

        print(
            "INDIA TODAY:",
            india_today()
        )

        try:

            if appointment_date is None:

                raise ValueError(
                    "Please provide an appointment date."
                )

            valid_date = normalize_date(
                appointment_date
            )

            print(
                "APPOINTMENT DATE VALID:",
                valid_date
            )

            if isinstance(valid_date, str):
                 valid_date = date.fromisoformat(valid_date)

            # Valid date: move to Time Collection Page.

            time_collection_page = (
    "projects/payment-reminder-ai-2026/"
    "locations/asia-south1/"
    "agents/51737774-a268-4a7b-ab7f-be3c7da38056/"
    "flows/00000000-0000-0000-0000-000000000000/"
    "pages/1b3f053d-016a-4f35-a81a-bc5eb0cd31eb"
)
            return {
                "fulfillmentResponse": {
                    "messages": [
                        {
                            "text": {
                                "text": [
                                    "Thank you! Your preferred date has been received."
                                ]
                            }
                        }
                    ]
                },
                "targetPage": time_collection_page,
                "sessionInfo": {
                    "parameters": {
                        "appointment_date": {
                            "year": valid_date.year,
                            "month": valid_date.month,
                            "day": valid_date.day
                        }
                    }
                }
            }

        except (
            ValueError,
            TypeError,
            KeyError
        ) as error:

            print(
                "APPOINTMENT DATE REJECTED:",
                str(error)
            )

            return {
                "fulfillmentResponse": {
                    "messages": [
                        {
                            "text": {
                                "text": [
                                    str(error)
                                ]
                            }
                        }
                    ]
                },
                "pageInfo": {
                    "formInfo": {
                        "parameterInfo": [
                            {
                                "displayName": "appointment_date",
                                "required": True,
                                "state": "INVALID"
                            }
                        ]
                    }
                },
                "sessionInfo": {
                    "parameters": {
                        "appointment_date": None
                    }
                }
            }


    # ======================================
    # CREATE APPOINTMENT
    # ======================================

    elif tag == "create_appointment":

        try:

            customer_name = parameters.get(
                "customer_name"
            )

            phone_number = parameters.get(
                "phone_number"
            )

            appointment_date = parameters.get(
                "appointment_date"
            )

            appointment_time = parameters.get(
                "appointment_time"
            )

            missing_fields = []

            if not customer_name:
                missing_fields.append(
                    "customer_name"
                )

            if not phone_number:
                missing_fields.append(
                    "phone_number"
                )

            if not appointment_date:
                missing_fields.append(
                    "appointment_date"
                )

            if not appointment_time:
                missing_fields.append(
                    "appointment_time"
                )

            if missing_fields:

                message = (
                    "Booking failed. Missing parameters: "
                    + ", ".join(missing_fields)
                )

            else:

                formatted_name = normalize_name(
                    customer_name
                )

                formatted_phone = normalize_phone(
                    phone_number
                )

                if not formatted_name:

                    message = (
                        "Please provide your name "
                        "so I can continue the booking."
                    )

                elif not formatted_phone:

                    message = (
                        "That phone number is not valid. "
                        "Please enter a valid 10-digit "
                        "Indian mobile number."
                    )

                else:

                    formatted_date = normalize_date(
                        appointment_date
                    )

                    formatted_time = normalize_time(
                        appointment_time
                    )

                    if not formatted_time:

                        raise ValueError(
                            "Please provide a valid appointment time."
                        )

                    appointment_data = {
                        "customer_name": formatted_name,
                        "phone_number": formatted_phone,
                        "appointment_date": formatted_date,
                        "appointment_time": formatted_time,
                        "status": "Confirmed"
                    }

                    print(
                        "SUPABASE INSERT DATA:",
                        appointment_data
                    )

                    insert_response = (
                        supabase.table("appointments")
                        .insert(appointment_data)
                        .execute()
                    )

                    print(
                        "SUPABASE INSERT RESPONSE:",
                        insert_response.data
                    )

                    message = (
                        "Your appointment has been "
                        "booked successfully!"
                    )

        except ValueError as error:

            print(
                "BOOKING VALIDATION ERROR:",
                repr(error)
            )

            message = str(error)

        except Exception as error:

            print(
                "BOOKING ERROR:",
                repr(error)
            )

            message = (
                "I couldn't complete the booking due to a "
                "system error. Please try again."
            )

    # ======================================
    # CHECK APPOINTMENT
    # ======================================

    elif tag == "check_appointment":

        phone = parameters.get(
            "phone_number"
        )

        try:

            formatted_phone = (
                normalize_phone(phone)
                if phone
                else None
            )

            if not formatted_phone:

                message = (
                    "That phone number is not valid. "
                    "Please enter a valid 10-digit "
                    "Indian mobile number."
                )

            else:

                appointments = check_appointment_by_phone(
                    formatted_phone
                )

                print(
                    "CHECK APPOINTMENT RESPONSE:",
                    appointments
                )

                if appointments:

                    appointment = appointments[0]

                    message = (
                        "Your appointment details: "
                        f"Name: {appointment.get('customer_name', '')}, "
                        f"Date: {appointment.get('appointment_date', '')}, "
                        f"Time: {appointment.get('appointment_time', '')}."
                    )

                else:

                    message = (
                        "No confirmed appointment found "
                        "for this phone number."
                    )

        except Exception as error:

            print(
                "CHECK APPOINTMENT ERROR:",
                repr(error)
            )

            message = (
                "Unable to check your appointment right now."
            )

    # ======================================
    # CANCEL APPOINTMENT
    # ======================================

    elif tag == "cancel_appointment":

        phone = parameters.get(
            "phone_number"
        )

        try:

            formatted_phone = (
                normalize_phone(phone)
                if phone
                else None
            )

            if not formatted_phone:

                message = (
                    "That phone number is not valid. "
                    "Please enter a valid 10-digit "
                    "Indian mobile number."
                )

            else:

                cancelled = cancel_appointment_by_phone(
                    formatted_phone
                )

                print(
                    "CANCEL APPOINTMENT RESPONSE:",
                    cancelled
                )

                if cancelled:

                    message = (
                        "Your appointment has been "
                        "cancelled successfully!"
                    )

                else:

                    message = (
                        "No active appointment found "
                        "for this phone number."
                    )

        except Exception as error:

            print(
                "CANCEL APPOINTMENT ERROR:",
                repr(error)
            )

            message = (
                "Unable to cancel your appointment right now."
            )

    # ======================================
    # UNKNOWN WEBHOOK TAG
    # ======================================

    else:

        print(
            "UNKNOWN WEBHOOK TAG:",
            tag
        )

        message = (
            "Webhook request received successfully!"
        )

    print(
        "FINAL WEBHOOK MESSAGE:",
        message
    )

    print(
        "========== WEBHOOK COMPLETED ==========\n"
    )

    # ======================================
    # DIALOGFLOW CX WEBHOOK RESPONSE
    # ======================================

    return {
        "fulfillmentResponse": {
            "messages": [
                {
                    "text": {
                        "text": [
                            message
                        ]
                    }
                }
            ]
        }
    }
# ==========================================
# ADMIN: GET ALL APPOINTMENTS
# ==========================================

@app.get("/appointments")
def get_appointments():

    try:

        response = (
            supabase.table("appointments")
            .select("*")
            .order(
                "created_at",
                desc=True
            )
            .execute()
        )

        return response.data

    except Exception as error:

        print(
            "FETCH APPOINTMENTS ERROR:",
            repr(error)
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to fetch appointments"
        )


# ==========================================
# ADMIN: UPDATE APPOINTMENT STATUS
# ==========================================

@app.patch("/appointments/{appointment_id}")
def update_appointment_status(
    appointment_id: int,
    data: StatusUpdate
):

    allowed_statuses = [
        "Pending",
        "Confirmed",
        "Cancelled"
    ]

    if data.status not in allowed_statuses:

        raise HTTPException(
            status_code=400,
            detail="Invalid appointment status"
        )

    try:

        response = (
            supabase.table("appointments")
            .update({
                "status": data.status
            })
            .eq(
                "id",
                appointment_id
            )
            .execute()
        )

        if not response.data:

            raise HTTPException(
                status_code=404,
                detail="Appointment not found"
            )

        return {
            "message": (
                "Appointment status updated successfully"
            ),
            "appointment": response.data[0]
        }

    except HTTPException:
        raise

    except Exception as error:

        print(
            "UPDATE APPOINTMENT ERROR:",
            repr(error)
        )

        raise HTTPException(
            status_code=500,
            detail="Unable to update appointment status"
        )


# ==========================================
# TEST SUPABASE CONNECTION
# ==========================================

@app.get("/test-db")
def test_database():

    try:

        supabase.table(
            "appointments"
        ).select(
            "*"
        ).limit(1).execute()

        return {
            "status": "success",
            "message": "Supabase connected successfully!"
        }

    except Exception as error:

        print(
            "DATABASE ERROR:",
            repr(error)
        )

        raise HTTPException(
            status_code=500,
            detail="Supabase connection failed"
        )