"""One image in, one validated weekly menu out."""

import argparse
import io
import os
from pathlib import Path
from typing import Literal, get_args

from google import genai
from google.genai import errors, types
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

ROOT = Path(__file__).resolve().parent
VERSION = "v1"
PROMPT = (ROOT / f"prompt-{VERSION}.txt").read_text(encoding="utf8")
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
Day = Literal["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag"]
DAYS = get_args(Day)


class Meal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    day: Day
    text: str
    ingredients: list[str]
    status: Literal["readable", "missing", "ambiguous", "unreadable"]

    @model_validator(mode="after")
    def consistent(self):
        if self.status == "readable" and not self.text.strip():
            raise ValueError("Empty readable meal")
        if self.status == "missing" and self.text.strip():
            raise ValueError("Unexpected text")
        if any(not item.strip() or not self.text.strip() for item in self.ingredients):
            raise ValueError("Invalid ingredient")
        return self


class Menu(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    meals: list[Meal] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def unique(self):
        if {m.day for m in self.meals} != set(DAYS):
            raise ValueError("Expected each weekday once")
        return self


class Failure(Exception):
    """Only fixed, safe messages may reach the console."""


class RequestFailure(Failure):
    """A request may have been sent, even without an HTTP response."""


class ApiFailure(RequestFailure):
    """Only copy numeric HTTP status and locally defined categories."""

    def __init__(self, code, *, invalid_key=False):
        self.http_status = code if type(code) is int and 400 <= code <= 599 else None
        fallback = "unknown"
        if self.http_status:
            fallback = "server_error" if code >= 500 else "client_error"
        self.category = {
            400: "bad_request",
            401: "authentication",
            403: "permission_denied",
            404: "not_found",
            408: "request_timeout",
            413: "payload_too_large",
            415: "unsupported_media_type",
            429: "rate_or_quota_limit",
            500: "internal_error",
            502: "bad_gateway",
            503: "service_unavailable",
            504: "gateway_timeout",
        }.get(self.http_status, fallback)
        if invalid_key:
            self.category = "authentication"
        super().__init__(
            f"Gemini API request failed (HTTP {self.http_status or 'unknown'}, {self.category})"
        )


def image_part(path: Path | bytes):
    """Validate a local file or an in-memory browser upload."""
    try:
        size = len(path) if isinstance(path, bytes) else path.stat().st_size
        if size > 14_000_000:
            raise Failure("Image exceeds 14 MB")
        data = path if isinstance(path, bytes) else path.read_bytes()
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as im:
            if im.width * im.height > 25_000_000:
                raise Failure("Image exceeds 25 megapixels")
            im.load()
            return types.Part.from_bytes(data=data, mime_type=Image.MIME[im.format])
    except FileNotFoundError:
        raise Failure("Missing image") from None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise Failure("Invalid or inaccessible JPEG/PNG") from None


def infer(path, model=MODEL):
    part = image_part(path)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        raise Failure("Missing GEMINI_API_KEY")
    try:
        options = types.HttpOptions(
            timeout=60000, retry_options=types.HttpRetryOptions(attempts=1)
        )
        with genai.Client(api_key=key, vertexai=False, http_options=options) as client:
            response = client.models.generate_content(
                model=model,
                contents=[PROMPT, part],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_json_schema=Menu.model_json_schema(),
                    max_output_tokens=4096,
                    automatic_continuation=False,
                ),
            )
            return response.text or ""
    except errors.APIError as exc:
        raise ApiFailure(exc.code, invalid_key="API_KEY_INVALID" in str(exc)) from None
    except Exception:
        raise RequestFailure(
            "SDK configuration, timeout or transport failure"
        ) from None


def extract(path):
    try:
        return Menu.model_validate_json(infer(path))
    except ValidationError:
        raise Failure("Invalid Gemini JSON or menu schema") from None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("image", type=Path)
    try:
        print(extract(parser.parse_args().image).model_dump_json(indent=2))
    except Failure as exc:
        raise SystemExit(str(exc)) from None
