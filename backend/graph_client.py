"""
graph_client.py

The Microsoft Graph API client, handles all communication with the Microsoft Graph API for fetching email folders and messages from the signed-in
user's mailbox. All requests use a delegated access token obtained via MSAL in the frontend and forwarded to the backend with each call.
Tokens are never stored server side.

All requests are scoped to the signed-in user's own mailbox via the
Mail.Read permission. The relevant endpoints used are:

GET /me/mailFolders — list mail folders
GET /me/mailFolders/{id}/messages — list messages in a folder
GET /me/messages/{id} — fetch a single message by ID
"""

import requests
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


# Base URL for all Microsoft Graph API v1.0 requests
GRAPH_ROOT = "https://graph.microsoft.com/v1.0"


def _headers(access_token: str) -> Dict[str, str]:
    """Build the Authorization header for a Graph API request."""
    return {"Authorization": f"Bearer {access_token}"}


def list_folders(access_token: str) -> List[Dict[str, Any]]:
    """
    Fetch all mail folders from the signed-in user's mailbox. Returns up to 200 folders with the fields needed for the folder picker in the UI.
    """
    url = f"{GRAPH_ROOT}/me/mailFolders?$top=200&$select=id,displayName,parentFolderId,childFolderCount,totalItemCount"
    r = requests.get(url, headers=_headers(access_token), timeout=30)
    r.raise_for_status()
    return r.json().get("value", [])


def list_messages(access_token: str, folder_id: str, top: int = 25) -> Dict[str, Any]:
    """
    Fetch a page of messages from a specific mail folder, ordered newest first. Requests the full body content rather than just bodyPreview,
    since the Graph API truncates bodyPreview to 255 characters which is not enough for indexing.
    """
    select_fields = "id,subject,bodyPreview,body,webLink,receivedDateTime,from"
    url = (
        f"{GRAPH_ROOT}/me/mailFolders/{folder_id}/messages"
        f"?$top={top}&$select={select_fields}&$orderby=receivedDateTime desc"
    )
    r = requests.get(url, headers=_headers(access_token), timeout=30)
    r.raise_for_status()
    return r.json()


def get_messages_by_ids(access_token: str, ids: List[str]) -> List[Dict[str, Any]]:
    """
    Fetch full message objects for a list of specific message IDs.

    Each message is fetched individually since the Graph API doesn't support batch fetching by arbitrary ID list in the delegated auth flow.
    Used during ingestion to retrieve complete email content for the messages the user selected.
    """
    out = []
    for mid in ids:
        url = f"{GRAPH_ROOT}/me/messages/{mid}?$select=id,subject,bodyPreview,body,webLink,receivedDateTime,from"
        r = requests.get(url, headers=_headers(access_token), timeout=30)
        r.raise_for_status()
        out.append(r.json())
    return out


def list_messages_page(
    access_token: str,
    folder_id: Optional[str],
    top: int = 25,
    next_link: Optional[str] = None
) -> Dict[str, Any]:
    """
    Fetch a single page of messages with support for cursor-based pagination.

    When next_link is provided it is used directly as the request URL to fetch
    the next page. When not provided, a fresh request is built from folder_id.

    The next_link URL is validated against graph.microsoft.com before use to
    prevent SSRF attacks where a crafted URL could cause the backend to make
    requests to internal or arbitrary external addresses.
    """
    if next_link:
        # Validate the next_link host before following it
        parsed = urlparse(next_link)
        if parsed.scheme != "https" or parsed.netloc.lower() != "graph.microsoft.com":
            raise ValueError("Invalid next_link host.")
        url = next_link
    else:
        if not folder_id:
            raise ValueError("folder_id is required when next_link is not provided.")
        select_fields = "id,subject,bodyPreview,body,webLink,receivedDateTime,from"
        url = (
            f"{GRAPH_ROOT}/me/mailFolders/{folder_id}/messages"
            f"?$top={top}&$select={select_fields}&$orderby=receivedDateTime desc"
        )

    r = requests.get(url, headers=_headers(access_token), timeout=30)
    r.raise_for_status()
    return r.json()


def get_message_weblink(access_token: str, message_id: str) -> str:
    """
    Fetch a fresh webLink URL for a specific message.

    Stored webLinks can go stale when emails are moved between folders in Outlook.
    This fetches a current link at the point the user clicks open in the UI,
    so the link reliably opens the right email in Outlook on the web.
    """
    url = f"{GRAPH_ROOT}/me/messages/{message_id}?$select=webLink"
    r = requests.get(url, headers=_headers(access_token), timeout=30)
    r.raise_for_status()
    return r.json().get("webLink") or ""