"""Thin client for the Regulations.gov API v4."""

import os
import re
from typing import Any

import requests
from dotenv import load_dotenv

from src.models import DOCKET_ID_PATTERN, DOCUMENT_ID_PATTERN
from src.strict_json import unique_object

load_dotenv()

BASE_URL = "https://api.regulations.gov/v4"
API_KEY: str | None = os.getenv("REGULATIONS_API_KEY")


class RegulationsClientError(Exception):
    """Raised when the Regulations.gov API returns an error."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status

    def public_error(self) -> dict:
        """Allow only controlled messages across the MCP boundary."""
        code, message = {
            403: ("ACCESS_DENIED", "Access denied."),
            429: ("RATE_LIMITED", "Rate limit reached. Please wait and retry."),
        }.get(self.status, ("UPSTREAM_ERROR", "Government data unavailable."))
        if isinstance(self, DocumentNotFoundError):
            code, message = "NOT_FOUND", "Record not found."
        return {"error_code": code, "http_status": self.status, "message": message}


class DocumentNotFoundError(RegulationsClientError):
    """Raised when a requested document or docket does not exist.

    Separated from the general client error so the tool layer can return
    a specific "not found" message to the agent rather than an opaque
    API failure. A missing record is an expected outcome, not a fault.
    """


class InvalidRecordError(RegulationsClientError):
    """A successful HTTP response failed the evidence contract."""

    def __init__(self):
        super().__init__("Invalid upstream record", 200)

    def public_error(self) -> dict:
        return {
            "error_code": "INVALID_UPSTREAM_RECORD",
            "http_status": 200,
            "message": "Incomplete or inconsistent government record. Abstain from conclusions.",
        }


def validate_payload(payload, resource, identifier):
    """Check the entire response before exposing any record or source link."""
    if not isinstance(payload, dict) or payload.get("errors"):
        raise InvalidRecordError()
    data = payload.get("data")
    if identifier is None:
        meta = payload.get("meta", {})
        if not isinstance(data, list) or not isinstance(meta, dict):
            raise InvalidRecordError()
        total = meta.get("totalElements", len(data))
        if type(total) is not int or total < len(data) or (not data and total):
            raise InvalidRecordError()
        records = data
    else:
        records = [data]

    pattern = DOCUMENT_ID_PATTERN if resource == "documents" else DOCKET_ID_PATTERN
    for record in records:
        if not isinstance(record, dict):
            raise InvalidRecordError()
        actual = record.get("id")
        attrs = record.get("attributes")
        if (
            not isinstance(actual, str)
            or not re.fullmatch(pattern, actual)
            or (identifier is not None and actual != identifier)
            or record.get("type", resource)
            not in (resource, resource.removesuffix("s"))
            or not isinstance(attrs, dict)
            or not attrs
        ):
            raise InvalidRecordError()
        title = attrs.get("title")
        if not isinstance(title, str) or not title.strip():
            raise InvalidRecordError()
        for key in (
            "openForComment",
            "withinCommentPeriod",
            "allowLateComments",
            "withdrawn",
        ):
            if attrs.get(key) is not None and type(attrs[key]) is not bool:
                raise InvalidRecordError()
        for key in (
            "documentType",
            "postedDate",
            "subtype",
            "agencyId",
            "docketId",
            "frDocNum",
            "frVolNum",
            "commentStartDate",
            "commentEndDate",
            "docketType",
            "shortTitle",
            "program",
            "rin",
            "effectiveDate",
            "modifyDate",
        ):
            if attrs.get(key) is not None and not isinstance(attrs[key], str):
                raise InvalidRecordError()
        keywords = attrs.get("keywords")
        if keywords is not None and (
            not isinstance(keywords, list)
            or not all(isinstance(k, str) for k in keywords)
        ):
            raise InvalidRecordError()
        count = attrs.get("pageCount")
        if count is not None and (type(count) is not int or count < 0):
            raise InvalidRecordError()


def _headers() -> dict[str, str]:
    """Build request headers with the API key."""
    if not API_KEY:
        raise RegulationsClientError(
            "REGULATIONS_API_KEY not found. Check your .env file."
        )
    return {"X-Api-Key": API_KEY}


def search_documents(
    search_term: str,
    agency_id: str | None = None,
    document_type: str | None = None,
    page_size: int = 10,
) -> dict[str, Any]:
    """Search rulemaking documents. Returns raw API JSON."""
    params: dict[str, str | int] = {
        "filter[searchTerm]": search_term,
        "page[size]": page_size,
    }
    if agency_id:
        params["filter[agencyId]"] = agency_id
    if document_type:
        params["filter[documentType]"] = document_type

    return _get("documents", params=params)


def get_document(document_id: str) -> dict[str, Any]:
    return _get("documents", document_id)


def get_docket(docket_id: str) -> dict[str, Any]:
    return _get("dockets", docket_id)


def _get(resource, identifier=None, params=None):
    path = resource if identifier is None else f"{resource}/{identifier}"
    try:
        resp = requests.get(
            f"{BASE_URL}/{path}",
            headers=_headers(),
            params=params,
            timeout=10,
            allow_redirects=False,
        )
        if resp.status_code == 200:
            payload = resp.json(object_pairs_hook=unique_object)
            validate_payload(payload, resource, identifier)
            return payload
    except (requests.RequestException, ValueError):
        raise RegulationsClientError("Government data unavailable.") from None

    status = resp.status_code
    if status == 404 and identifier is not None:
        raise DocumentNotFoundError(f"No record found with ID '{identifier}'.", status)
    if status == 429:
        raise RegulationsClientError(
            "Rate limit reached. Please wait and retry.", status
        )
    raise RegulationsClientError(f"API error {status}", status)
