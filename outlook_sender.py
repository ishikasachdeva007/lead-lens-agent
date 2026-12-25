"""
outlook_sender.py
-----------------
Sends outreach email drafts to Outlook Drafts folder
via Microsoft Graph API using app-only auth (client credentials).

Each Viable lead gets one draft email in the sender's Drafts folder.
The sender reviews and manually clicks Send.

Setup:
  pip install msal requests
  Add to .env:
    GRAPH_TENANT_ID=...
    GRAPH_CLIENT_ID=...
    GRAPH_CLIENT_SECRET=...
    SENDER_EMAIL=sender@example.com
    COMPANY_NAME=...   (used in the email subject; default "Company XYZ")
"""

import os
import requests
from msal import ConfidentialClientApplication
from dotenv import load_dotenv

load_dotenv()

TENANT_ID      = os.getenv("GRAPH_TENANT_ID")
CLIENT_ID      = os.getenv("GRAPH_CLIENT_ID")
CLIENT_SECRET  = os.getenv("GRAPH_CLIENT_SECRET")
SENDER_EMAIL   = os.getenv("SENDER_EMAIL")
COMPANY_NAME   = (os.getenv("COMPANY_NAME") or "").strip() or "Company XYZ"

AUTHORITY      = f"https://login.microsoftonline.com/{TENANT_ID}"
SCOPE          = ["https://graph.microsoft.com/.default"]
GRAPH_ENDPOINT = f"https://graph.microsoft.com/v1.0/users/{SENDER_EMAIL}/messages"


def get_access_token() -> str:
    """
    Fetches an OAuth2 access token using client credentials (app-only auth).
    No user login required — the app authenticates directly.
    """
    app = ConfidentialClientApplication(
        client_id=CLIENT_ID,
        client_credential=CLIENT_SECRET,
        authority=AUTHORITY,
    )
    result = app.acquire_token_for_client(scopes=SCOPE)

    if "access_token" not in result:
        raise RuntimeError(
            f"Failed to get access token: {result.get('error_description', result)}"
        )
    return result["access_token"]


def create_draft(token: str, to_email: str, subject: str, body_text: str) -> dict:
    """
    Creates a single draft email in the sender's Outlook Drafts folder.

    Parameters:
        token     : OAuth2 access token from get_access_token()
        to_email  : recipient email address (leave blank to fill manually)
        subject   : email subject line
        body_text : email body as plain text

    Returns:
        dict with Graph API response (includes draft message id)
    """
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    payload = {
        "subject": subject,
        "isDraft": True,
        "body": {
            "contentType": "Text",
            "content": body_text,
        },
        "toRecipients": [
            {
                "emailAddress": {
                    "address": to_email if to_email else SENDER_EMAIL,
                }
            }
        ],
    }

    response = requests.post(GRAPH_ENDPOINT, headers=headers, json=payload)

    if response.status_code not in (200, 201):
        raise RuntimeError(
            f"Graph API error {response.status_code}: {response.text}"
        )

    return response.json()


def send_drafts_from_viable_leads(viable_leads: list) -> None:
    """
    Takes a list of viable lead dicts and creates one Outlook draft per lead.

    Each dict must have:
        CompanyName       : str
        JobTitle          : str
        OutreachEmailDraft: str
        RecipientEmail    : str (optional — leave blank for manual entry)
    """
    print("Fetching access token...")
    token = get_access_token()
    print(f"Token acquired. Creating {len(viable_leads)} draft(s)...\n")

    success = 0
    errors  = 0

    for lead in viable_leads:
        company   = lead.get("CompanyName", "Unknown Company")
        title     = lead.get("JobTitle", "Unknown Role")
        body      = lead.get("OutreachEmailDraft", "")
        recipient = lead.get("RecipientEmail", "")

        subject = f"{COMPANY_NAME} — {company} ({title})"

        try:
            create_draft(
                token=token,
                to_email=recipient,
                subject=subject,
                body_text=body,
            )
            print(f"  ✓ Draft created: {company} — {title}")
            success += 1

        except Exception as e:
            print(f"  ✗ Failed:        {company} — {title}")
            print(f"    Error: {e}")
            errors += 1

    print(f"\n{'='*50}")
    print(f"  Done. {success} drafts created. {errors} errors.")
    print(f"{'='*50}")


# ── QUICK CREDENTIAL TEST ────────────────────────────────────────────────────
if __name__ == "__main__":
    print("Running credential test with 1 dummy draft...")
    test_leads = [
        {
            "CompanyName":        "Test Company",
            "JobTitle":           "Test Role",
            "OutreachEmailDraft": "This is a test draft from the LAND Agent pipeline. Safe to delete.",
            "RecipientEmail":     "",
        }
    ]
    send_drafts_from_viable_leads(test_leads)
    print("\nIf draft appeared in Outlook Drafts — credentials are working correctly.")
    print("Delete the test draft before running main.py.")
