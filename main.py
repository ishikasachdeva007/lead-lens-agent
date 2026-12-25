"""
main.py
-------
Run the Intelligent Cascade Lead Identification System.

HOW TO RUN:
  python main.py

  Or with custom file paths:
  python main.py --jobs new_jobs.xlsx --output results.xlsx

All 4 input Excel files must be in the SAME folder as this script.
An AI key must be set in a .env file: a standard OpenAI key, or Azure OpenAI.
See .env.example.
"""

import argparse
import logging
import sys
import time
from pathlib import Path


def setup_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler("pipeline.log", mode="w", encoding="utf-8"),
        ],
    )


def _check_api_key() -> bool:
    """Check there is an AI key before starting. Outlook (Graph) keys are optional."""
    import os
    from dotenv import load_dotenv
    load_dotenv()

    azure = ["AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT",
             "AZURE_OPENAI_DEPLOYMENT_NAME", "AZURE_OPENAI_API_VERSION"]
    if os.getenv("AZURE_OPENAI_API_KEY"):
        missing = [k for k in azure if not os.getenv(k)]
        if missing:
            print(f"\n❌ Missing in your .env file: {missing}\n")
            return False
        print(f"   AI: Azure OpenAI ({os.getenv('AZURE_OPENAI_DEPLOYMENT_NAME')})")
    elif os.getenv("OPENAI_API_KEY"):
        print(f"   AI: OpenAI ({os.getenv('OPENAI_MODEL') or 'gpt-4o'})")
    else:
        print("\n❌ No AI key in your .env file. Add OPENAI_API_KEY, or the four")
        print("   AZURE_OPENAI_... settings (see .env.example).\n")
        return False

    if not _outlook_ready():
        print("   Outlook keys not set: email drafts will be in the Excel output only.")
    return True


def _outlook_ready() -> bool:
    """True if all four Outlook (Microsoft Graph) settings are in .env."""
    import os
    return all(os.getenv(k) for k in (
        "GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "SENDER_EMAIL"))


def main():
    setup_logging()

    parser = argparse.ArgumentParser(description="Lead Identification System")
    parser.add_argument("--jobs",      help="Jobs Excel file path")
    parser.add_argument("--output",    help="Output Excel file path")
    parser.add_argument("--keywords",  help="Keywords Excel file path")
    parser.add_argument("--offerings", help="Service offerings Excel file path")
    parser.add_argument("--excluded",  help="Excluded companies Excel file path")
    parser.add_argument(
        "--skip-ai", action="store_true",
        help="Skip OpenAI enrichment (pipeline only, no AI decisions)",
    )
    args = parser.parse_args()

    try:
        from config import (
            JOBS_FILE, KEYWORDS_FILE, SERVICE_OFFERINGS_FILE,
            EXCLUDED_COMPANIES_FILE, OUTPUT_FILE, PSS_DESCRIPTION,
        )
        from data_loader import (
            load_jobs, load_keywords, load_service_offerings,
            load_excluded_companies, build_excluded_lookup,
        )
        from pipeline import LeadPipeline
        from output_writer import write_output
    except ImportError as e:
        print(f"\n❌ Import error: {e}")
        print("Run: pip install -r requirements.txt\n")
        sys.exit(1)

    jobs_path      = args.jobs      or JOBS_FILE
    keywords_path  = args.keywords  or KEYWORDS_FILE
    offerings_path = args.offerings or SERVICE_OFFERINGS_FILE
    excluded_path  = args.excluded  or EXCLUDED_COMPANIES_FILE
    output_path    = args.output    or OUTPUT_FILE

    # Validate input files
    all_ok = True
    for path, label in [
        (jobs_path,      "Jobs file"),
        (keywords_path,  "Keywords file"),
        (offerings_path, "Service offerings file"),
        (excluded_path,  "Excluded companies file"),
    ]:
        if not Path(path).exists():
            print(f"❌ {label} not found: '{path}'")
            all_ok = False
    if not all_ok:
        sys.exit(1)

    print("\n" + "═" * 55)
    print("  INTELLIGENT CASCADE LEAD IDENTIFICATION SYSTEM")
    print("═" * 55)

    run_ai = not args.skip_ai
    if run_ai:
        print("\n🔑 Checking the AI key...")
        if not _check_api_key():
            print("   Tip: run with --skip-ai to run pipeline without AI.")
            sys.exit(1)

    start = time.time()

    print("\n📂 Loading files...")
    jobs_df           = load_jobs(jobs_path)
    keywords          = load_keywords(keywords_path)
    service_offerings = load_service_offerings(offerings_path, PSS_DESCRIPTION)
    excluded_df       = load_excluded_companies(excluded_path)
    excluded_lookup   = build_excluded_lookup(excluded_df)

    print(f"   JDs to process     : {len(jobs_df)}")
    print(f"   Excluded companies : {len(excluded_df)}")

    print("\n🔄 Running pipeline (Stages 1–3)...")
    pipeline = LeadPipeline(keywords, service_offerings, excluded_lookup)
    detail_df, exclusions_df = pipeline.run(jobs_df)

    if run_ai:
        print(f"\n🤖 Running the AI step ({len(detail_df)} JDs)...")
        print(f"   AI is now the PRIMARY viability decision maker.")
        print(f"   PE/VC/HF/IB/Family Office companies are protected from hard discard.\n")
        try:
            from openai_enricher import enrich_dataframe
            detail_df = enrich_dataframe(detail_df)
        except ImportError:
            print("⚠️  openai_enricher.py not found — skipping AI enrichment.")
        except Exception as e:
            print(f"⚠️  AI enrichment error: {e} — continuing without AI columns.")
    else:
        print("\n⏭  Skipping AI enrichment (--skip-ai flag set)")

    print("\n💾 Writing output...")
    write_output(detail_df, exclusions_df, output_path)

    # ── STEP 5: Push Viable leads to Outlook Drafts ───────────────────────
    # Only Viable leads are pushed automatically.
    # Review leads need human decision first — use review_sender.py after
    # filling in the "Is Viable (Y/N)" column in the Review Required tab.
    drafts_in_outlook = run_ai and _outlook_ready()
    if drafts_in_outlook:
        try:
            from outlook_sender import send_drafts_from_viable_leads

            viable_df = detail_df[detail_df["IsViable"] == True].copy()
            if len(viable_df) > 0:
                print(f"\n📧 Pushing {len(viable_df)} viable lead draft(s) to Outlook...")
                viable_leads = viable_df.to_dict(orient="records")
                send_drafts_from_viable_leads(viable_leads)
            else:
                print("\n📧 No viable leads to push to Outlook.")
        except Exception as e:
            print(f"\n⚠️  Outlook push failed: {e}")
            print("   Check your Graph API credentials in .env and re-run outlook_sender.py manually.")

    elapsed = time.time() - start
    print(f"\n⏱  Completed in {elapsed:.1f}s")
    print(f"📁 Open: {output_path}")
    if drafts_in_outlook:
        print("📬 Check Outlook Drafts for outreach emails.")
    print(f"👁  For Review leads: fill 'Is Viable (Y/N)' in the Review tab, then run: python review_sender.py\n")


if __name__ == "__main__":
    main()
