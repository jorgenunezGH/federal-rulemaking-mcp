"""Thin client for the Regulations.gov API v4."""

import os
from typing import Any

import requests
from dotenv import load_dotenv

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
            payload = resp.json()
            if not isinstance(payload, dict):
                raise RegulationsClientError("Invalid API response")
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
