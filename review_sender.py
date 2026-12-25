"""
review_sender.py
----------------
After a human reviews the "Review Required" tab in lead_generation_output.xlsx
and marks leads as Y or N in the "Is Viable (Y/N)" column, this script:

  1. Reads the Review Required tab
  2. Filters for rows marked Y
  3. Generates the outreach email for each
  4. Pushes them to Outlook Drafts via Microsoft Graph API

Usage (run this AFTER filling in the Review tab):
  python review_sender.py

This means the human review → Outlook push is fully automated.
You only need to open the Excel, mark Y or N, save, then run this script.
"""

import os
import pandas as pd
from dotenv import load_dotenv
from outlook_sender import send_drafts_from_viable_leads

load_dotenv()

COMPANY_NAME = (os.getenv("COMPANY_NAME") or "").strip() or "Company XYZ"
SENDER_NAME  = (os.getenv("SENDER_NAME") or "").strip() or "[Your Name]"

OUTPUT_FILE   = "lead_generation_output.xlsx"
REVIEW_SHEET  = "👁 Review Required"
VIABLE_COL    = "Is Viable (Y/N)"


def generate_email(company: str, title: str, row: dict) -> str:
    """Email draft for a Review lead that a person approved."""
    skills_text = row.get("KeySkillsExtracted", "") or row.get("Pitch_Keywords", "") or "finance and analytical workflows"

    return f"""Hi [Name],

I hope you are doing well!

I recently came across your company's job posting for {title}, and it immediately caught my attention.

{COMPANY_NAME} supports private equity and advisory firms with their investment and operational workflows. We provide on-demand support across {skills_text}.

I've attached our brochure to give you a quick overview of our services and capabilities. Would you be open to a brief call to explore how we can support your team?

Regards,
{SENDER_NAME}"""


def run():
    if not os.path.exists(OUTPUT_FILE):
        print(f"ERROR: {OUTPUT_FILE} not found. Run main.py first.")
        return

    try:
        df = pd.read_excel(OUTPUT_FILE, sheet_name=REVIEW_SHEET)
    except Exception as e:
        print(f"ERROR reading Review Required tab: {e}")
        return

    if VIABLE_COL not in df.columns:
        print(f"ERROR: Column '{VIABLE_COL}' not found in Review Required tab.")
        print("Please add this column and mark each row Y or N before running.")
        return

    df = df.fillna("")
    approved = df[df[VIABLE_COL].astype(str).str.strip().str.upper() == "Y"]

    if approved.empty:
        print("No leads marked Y in the Review Required tab. Nothing to send.")
        return

    print(f"Found {len(approved)} approved review lead(s). Generating drafts...")

    leads_to_send = []
    for _, row in approved.iterrows():
        company = str(row.get("CompanyName", "")).strip()
        title   = str(row.get("JobTitle", "")).strip()
        email   = generate_email(company, title, row.to_dict())

        leads_to_send.append({
            "CompanyName":        company,
            "JobTitle":           title,
            "OutreachEmailDraft": email,
            "RecipientEmail":     str(row.get("RecipientEmail", "")).strip(),
        })

    send_drafts_from_viable_leads(leads_to_send)
    print("\nDone. Check Outlook Drafts for the approved review leads.")


if __name__ == "__main__":
    run()
