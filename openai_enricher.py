"""
openai_enricher.py — v16
------------------------
Uses pre_filter.py to handle clear cases deterministically.
AI only runs on genuinely ambiguous companies.

KEY CHANGES IN v16:
  - Two email templates: Senior (Draft 1) and Junior/Mid (Draft 2)
  - Top 4 keywords extracted from JD matched against keywords file — no AI filling
  - Team classification: deal team vs finance team (for Senior draft)
  - Pain point and outreach angle columns removed from all outputs
  - TopKeywords and KeywordCount added instead
  - Company description = confirmation tool only, label in prompt
  - BDS merged into PSS
  - AI rules rewritten: connect the dots, accommodative not restrictive
"""

import os, json, logging, time, re, sys
sys.dont_write_bytecode = True  # Never write .pyc cache — always read fresh .py files
from typing import Optional, List
from openai import AzureOpenAI, OpenAI
from dotenv import load_dotenv
from pre_filter import pre_filter

load_dotenv()
logger = logging.getLogger(__name__)

# ── Company and sender names ──────────────────────────────────────────────
# The code and examples.json say "Company XYZ". Your company name and the email
# sender's name are read from .env (COMPANY_NAME, SENDER_NAME) and swapped in at
# run time, so the AI instructions and email drafts use your names while no
# company is named anywhere in the code.
_PLACEHOLDER = "Company XYZ"
COMPANY_NAME = (os.getenv("COMPANY_NAME") or "").strip() or _PLACEHOLDER
SENDER_NAME  = (os.getenv("SENDER_NAME") or "").strip() or "[Your Name]"

def _brand(text: str) -> str:
    """Replace the 'Company XYZ' placeholder with COMPANY_NAME from .env."""
    return (text.replace(_PLACEHOLDER.upper(), COMPANY_NAME.upper())
                .replace(_PLACEHOLDER, COMPANY_NAME))

# ── AI client ─────────────────────────────────────────────────────────────
# Works with a standard OpenAI key (OPENAI_API_KEY, model in OPENAI_MODEL, default
# gpt-4o) or with Azure OpenAI. If both are in .env, the Azure settings are used.
if not os.getenv("AZURE_OPENAI_API_KEY") and os.getenv("OPENAI_API_KEY"):
    AI_PROVIDER     = "openai"
    client          = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    DEPLOYMENT_NAME = os.getenv("OPENAI_MODEL") or "gpt-4o"
else:
    AI_PROVIDER     = "azure"
    client = AzureOpenAI(
        api_key        = os.getenv("AZURE_OPENAI_API_KEY"),
        azure_endpoint = os.getenv("AZURE_OPENAI_ENDPOINT"),
        api_version    = os.getenv("AZURE_OPENAI_API_VERSION"),
    )
    DEPLOYMENT_NAME = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME")

# ── Config ────────────────────────────────────────────────────────────────
TEMPERATURE  = 0.1
MAX_TOKENS   = 1200
MAX_RETRIES  = 3
BATCH_PAUSE  = 1.0
BATCH_SIZE   = 20

# ── Load examples ─────────────────────────────────────────────────────────
_EXAMPLES_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "examples.json"
)

def _load_examples() -> str:
    try:
        with open(_EXAMPLES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        logger.warning(f"Could not load examples.json: {e}")
        return ""
    lines = ["EXAMPLES:\nVIABLE:"]
    for ex in data.get("viable", []):
        lines.append(f"✅ {ex.get('company','')} | {ex.get('title','')} → {ex.get('decision','Viable')}. {ex.get('reason','')}")
    lines.append("\nNOT VIABLE:")
    for ex in data.get("not_viable", []):
        kw = ", ".join(ex.get("key_signals", [])[:3])
        reason_text = ex.get("exclusion") or ex.get("reason") or "No reason recorded"
        lines.append(f"❌ {ex.get('company','')} | {ex.get('title','')} → NOT VIABLE. {reason_text} [{kw}]")
    return _brand("\n".join(lines))


# ── Keywords loading ──────────────────────────────────────────────────────
_KEYWORDS_CACHE = None

def _load_keywords() -> dict:
    """Load service line keywords file once and cache. BDS merged into PSS."""
    global _KEYWORDS_CACHE
    if _KEYWORDS_CACHE is not None:
        return _KEYWORDS_CACHE
    keywords_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "service_line_keywords.xlsx"
    )
    try:
        import pandas as pd
        kw = pd.read_excel(keywords_path)
        kw.columns = [str(c).strip() for c in kw.columns]
        result = {}
        for _, row in kw.iterrows():
            sl  = str(row.get('service_line', '')).strip().upper()
            typ = str(row.get('type', '')).strip().lower()
            kwd = str(row.get('keyword', '')).strip()
            if not sl or not kwd or kwd == 'nan':
                continue
            if sl == 'BDS':
                sl = 'PSS'  # BDS is part of PSS
            if sl not in result:
                result[sl] = {'inclusion': [], 'exclusion': []}
            if 'inclusion' in typ:
                result[sl]['inclusion'].append(kwd.lower())
        _KEYWORDS_CACHE = result
        logger.info(f"Keywords loaded for service lines: {[k for k in result if k != 'ALL']}")
    except Exception as e:
        logger.warning(f"Could not load keywords file: {e}")
        _KEYWORDS_CACHE = {}
    return _KEYWORDS_CACHE


def _extract_top_keywords(jd: str, n: int = 4) -> List[str]:
    """
    Extract top N keywords from JD.
    Pass 1: exact match against keywords file (longer/more specific first)
    Pass 2: if fewer than n found, supplement with core financial terms from JD
    Returns up to n keywords, most specific first.
    """
    if not jd or not jd.strip():
        return []

    jd_lower = jd.lower()
    keywords = _load_keywords()

    # Build all inclusion keyword terms including abbreviations
    all_kws = []
    seen_terms = set()
    for sl, types in keywords.items():
        for kw in types.get('inclusion', []):
            if not kw or kw in seen_terms:
                continue
            seen_terms.add(kw)
            all_kws.append(kw)
            # Also add abbreviations from parentheses e.g. "(DCF)" → "dcf"
            abbrevs = re.findall(r'\(([^)]+)\)', kw)
            for ab in abbrevs:
                ab_clean = ab.strip().lower()
                if len(ab_clean) >= 2 and ab_clean not in seen_terms:
                    seen_terms.add(ab_clean)
                    all_kws.append(ab_clean)
            # Also add cleaned version without parenthetical
            cleaned = re.sub(r'\s*\(.*?\)', '', kw).strip()
            if cleaned != kw and cleaned not in seen_terms:
                seen_terms.add(cleaned)
                all_kws.append(cleaned)

    # Find matches
    found = [kw for kw in all_kws if kw in jd_lower]
    found.sort(key=lambda x: -len(x))

    # Deduplicate
    final = []
    for kw in found:
        if not any(kw in existing for existing in final):
            final.append(kw)
        if len(final) >= n:
            break

    # Pass 2 — if fewer than n found, supplement with core financial concepts
    if len(final) < n:
        core_concepts = [
            "financial modeling", "financial modelling", "financial analysis",
            "due diligence", "valuation", "underwriting", "dcf", "lbo",
            "portfolio analytics", "portfolio monitoring", "investor reporting",
            "lp reporting", "budget analysis", "variance analysis",
            "fp&a", "forecasting", "budgeting", "reconciliation",
            "cash flow", "irr", "capital markets", "deal screening",
            "acquisition analysis", "market research", "credit analysis",
            "data analytics", "dashboard", "sql", "power bi", "tableau",
            "crm management", "pitchbook", "capital iq",
        ]
        for concept in core_concepts:
            if concept in jd_lower:
                # Only add if not already covered by existing results
                if not any(concept in existing or existing in concept
                           for existing in final):
                    final.append(concept)
            if len(final) >= n:
                break

    return [k.strip() for k in final[:n]]


def _classify_team(title: str, jd: str) -> str:
    """Returns 'deal team' or 'finance team' based on role signals."""
    text = (title + " " + jd).lower()
    deal_kws = [
        "investment", "private equity", "venture capital", " vc ", "m&a",
        "deal", "transaction", "acquisition", "mergers", "capital markets",
        "fundraising", "lbo", "dcf", "valuation", "due diligence",
        "portfolio company", "buyout", "growth equity",
    ]
    finance_kws = [
        "fp&a", "financial planning", "accounting", "reporting", "controller",
        "cfo", "bookkeeping", "reconciliation", "budgeting", "forecasting",
        "month-end", "year-end", "accounts payable", "accounts receivable",
    ]
    deal_score    = sum(1 for s in deal_kws if s in text)
    finance_score = sum(1 for s in finance_kws if s in text)
    return "deal team" if deal_score > finance_score else "finance team"


def _is_senior(seniority: str, title: str) -> bool:
    """True if Senior or Executive → use Draft 1."""
    if seniority in ("Senior", "Executive"):
        return True
    t = title.lower()
    return any(s in t for s in [
        "vice president", " vp ", "director", "managing director", " md ",
        "partner", "principal", "cfo", "chief financial", "controller",
        "head of", "svp", "evp", "senior vice president",
    ])


# ── Outreach email — two templates ────────────────────────────────────────
def _email(company: str, title: str, seniority: str, jd: str,
           keywords: List[str]) -> str:
    """
    Draft 1 — Senior (VP, Director, MD, CFO, Controller, Partner, Principal, Head of):
      References deal team or finance team. Clean and short.

    Draft 2 — Junior/Mid (Analyst, Associate, Manager, Senior Analyst):
      References top 4 most relevant JD keywords matched from service_line_keywords.xlsx.

    Keywords note added to email if fewer than 4 found.
    """
    team   = _classify_team(title, jd)
    senior = _is_senior(seniority, title)
    kw_count = len(keywords)

    # Keywords formatting
    if kw_count == 0:
        skills_text = "finance and analytical workflows"
        kw_note = "[NOTE: No keywords matched from JD — please update manually]"
    elif kw_count < 4:
        skills_text = ", ".join(keywords)
        kw_note = f"[NOTE: Only {kw_count}/4 keyword(s) found from JD]"
    else:
        skills_text = f"{', '.join(keywords[:3])} and {keywords[3]}"
        kw_note = ""

    if senior:
        # Draft 1 — Senior
        body = (
            f"Subject: {COMPANY_NAME} — {company} ({title})\n\n"
            f"Hi [Name],\n\n"
            f"I hope you are doing well!\n\n"
            f"I see that you are temporarily without a {title}, and I wanted to see if we "
            f"could bridge the gap with any outstanding work. As background, we provide "
            f"on-demand research and finance support to help with {team} workflows. "
            f"I've attached our brochure to give you a quick overview of our services and "
            f"capabilities. Would you be open to a quick conversation about how we can take "
            f"this pressure off your plate?\n\n"
            f"Regards,\n"
            f"{SENDER_NAME}"
        )
    else:
        # Draft 2 — Junior/Mid
        body = (
            f"Subject: {COMPANY_NAME} — {company} ({title})\n\n"
            f"Hi [First Name],\n\n"
            f"I recently came across your company's job posting for {title}, and it "
            f"immediately caught my attention.\n\n"
            f"{COMPANY_NAME} supports private equity and advisory firms with their investment "
            f"and operational workflows. We provide on-demand support across {skills_text}.\n\n"
            f"I've attached our brochure to provide you an overview of our services and "
            f"capabilities. Would you be open to a brief call to explore how we can "
            f"support your team?\n\n"
            f"Regards,\n"
            f"{SENDER_NAME}"
        )

    if kw_note:
        body += f"\n\n{kw_note}"

    return body


# ── Make default result ───────────────────────────────────────────────────
def _default(dec, conf, score, tier, sl, reason, sen):
    return {
        "ai_decision":               dec,
        "ai_confidence":             conf,
        "ai_viability_score":        score,
        "ai_viability_tier":         tier,
        "ai_best_service_line":      sl,
        "ai_service_line_confidence": conf,
        "seniority_tier":            sen,
        "ai_reasoning":              reason,
        "ai_review_note":            "",
        "ai_personalisation_note":   "",
        "jd_keywords":               "",
        "pitch_keywords":            "",
        "service_match":             "",
    }


# ── AI system prompt ──────────────────────────────────────────────────────
_SERVICE_LINES = """RIS: research, investment analysis, pitch books, financial modelling, valuation.
CFO: FP&A, financial reporting, accounting, budgeting, controller support.
DIG: data engineering, analytics, dashboards, SQL, Python, BI tools.
PSS: CRM, PitchBook, Bloomberg, Capital IQ, deal tracking, IR support."""

_RULES = """You are evaluating job descriptions for Company XYZ — a professional services outsourcing firm.
Company XYZ provides NON-FIDUCIARY, NON-DISCRETIONARY execution and analytics support.

SERVICE LINES:
- RIS: financial research, investment analysis, pitch books, financial modelling, valuation, deal screening, portfolio analytics
- CFO: FP&A, financial reporting, accounting, budgeting, forecasting, reconciliation, board reporting, controller support, interim CFO
- DIG: data engineering, analytics, dashboards, SQL, Python, BI tools, ETL, Power BI, Tableau
- PSS: CRM, PitchBook, Bloomberg, Capital IQ, Preqin, data rooms, deal tracking, IR support, LP reporting

COMPANY XYZ SCOPE — WHAT WE DO:
FP&A, financial modeling, management and investor reporting (non-filing), budgeting, forecasting,
variance analysis, internal reconciliations, analytical materials supporting decision-making.
All judgment, approval and accountability stays with the client.

OUT OF SCOPE:
Regulatory compliance filings (10-K, 10-Q, 8-K), tax preparation, personal financial planning,
discretionary portfolio management for individuals, primary asset management with external authority.

═══════════════════════════════════════════════════════════
DECISION FRAMEWORK — READ EVERY RULE BEFORE DECIDING
═══════════════════════════════════════════════════════════

GUIDING PRINCIPLE — CONNECT THE DOTS:
Read company type + role title + JD responsibilities together as a whole picture.
Never exclude based on a single word or phrase in isolation.
A registered broker-dealer mention does not make an M&A Analyst role Not Viable.
An investment office serving families does not make a PE Analyst role personal wealth.
A vertically integrated RE firm does not make a Financial Analyst role an operator exclusion.
Ask: what will this person actually DO day-to-day? That is what matters.
Company Description is CONTEXT to CONFIRM your decision — never additional grounds to exclude.

RULE 1 — WHEN IN DOUBT → REVIEW, NEVER NOT VIABLE:
The Not Viable tab is never checked by anyone. If uncertain → always return "Review".
Only return "Not Viable" when completely certain with zero doubt.
Only return "Viable" when completely certain this is a correct lead.

RULE 2 — JD IS THE SOURCE OF TRUTH:
Evaluate what the ROLE requires the person to DO.
Company description language in the JD is context only, not an exclusion signal.
If the JD only describes the company with no role responsibilities → return Review.

RULE 3 — SHORT JD:
If the JD contains fewer than 60 meaningful words → return Review.
Do not attempt to classify from company description alone.

RULE 4 — COMPANY TYPE:
Company type alone NEVER excludes (except Exclusion 1 direct competitors).
PE, VC, HF, AM, IB, REIT, family office, institutional RE manager → Viable if role matches.
Broker-dealers → Not Viable if role is client-facing brokerage. Viable if role is analytical.
Retail banks / credit unions → Not Viable.
Crypto / Web3 / DeFi firms → Not Viable unless managing external institutional capital.
Non-financial companies hiring FP&A / financial modelling / data analytics → Viable.
Fintech / lending platforms with internal finance roles → Viable.
Large financial lenders with internal Credit Analyst / Finance Analyst roles → Viable.

RULE 5 — M&A ADVISORY — CONNECT THE DOTS:
"Company provides M&A advisory" does NOT mean the role is Not Viable.
Only exclude when the SPECIFIC ROLE = the advisory product delivered to clients.

VIABLE at M&A advisory firms:
- Analyst / Associate doing: financial modelling, valuation, DCF, CIM prep, due diligence,
  industry research, deal support, investor screening, supporting senior bankers = VIABLE (RIS)

NOT VIABLE at M&A advisory firms:
- MD / Partner / Director executing and leading client transactions as primary representative
- Origination / BD roles where sourcing deals IS the primary function

RULE 6 — VALUATION FIRMS:
Valuation Associate / Analyst doing IRC 409A, ASC 820, financial reporting valuations = VIABLE.
Company XYZ does exactly this work under RIS. Non-discretionary analytical deliverables.

RULE 7 — RE INVESTMENT FIRMS — BE DECISIVE:
RE investment manager with institutional LP capital → Viable.
REIT → always Viable at company level. But assess the role independently (see REIT RULE below).

CORE TEST for RE firms: Does the role involve financial modelling, valuation,
investor reporting, portfolio analytics, budget/variance analysis, acquisition analysis?
If YES → VIABLE. Period. Title does not matter. "Asset Management" in title is fine.

The role is NOT Viable only when the JD explicitly states:
- Must attend meetings with tenants/property managers as primary function
- Must manage properties directly (lease negotiations, maintenance decisions)
- Must represent the firm externally as primary point of contact
- Physical property oversight is a stated core responsibility

"Evaluating property performance", "directing property performance", "business plan preparation"
at an institutional RE firm = ANALYTICAL SUPPORT. Mark VIABLE.

Seniority distinction:
- Director/VP/MD of Asset Management at RE firm who OWNS the asset decisions = review carefully
- Associate/Analyst/Senior Associate doing financial modelling, reporting, analytics = VIABLE

Vertically integrated RE firms that ALSO raise LP capital: treat same as RE investment manager.

Examples that are ALWAYS Viable when JD confirms analytical work:
- PE RE firm, Analyst/Associate doing financial modelling + investor reporting → Viable (RIS + CFO)
- Multifamily investment company, Investment Analyst doing acquisition underwriting → Viable (RIS)
- $40B RE manager, Senior Associate doing property business plans + investor reporting → Viable
- Vertically integrated RE firm with LP capital, Financial Analyst doing DD + analytics → Viable

REIT RULE — REITs pass company-level pre-filter automatically. But the role is assessed:

REIT role is VIABLE when JD describes:
- Portfolio analytics, acquisition analysis, financial modelling
- Investor reporting, LP reporting, capital markets analytics
- FP&A, budgeting, variance analysis, corporate finance
- Due diligence, underwriting, deal screening

REIT role is NOT VIABLE when JD describes as PRIMARY function:
- Lease administration, lease abstraction, tenant onboarding
- Direct communications with tenants as primary contact
- Coordinating site visits, managing tenant relationships
- Working with brokers/legal counsel as day-to-day liaison
- Collections process, rent tracking as primary duty

REIT role goes to REVIEW when mix of analytical AND property-level duties present.

RULE 8 — PERSONAL WEALTH — ROLE DETERMINES, NOT COMPANY:
Personal wealth management for individuals/families = Not Viable.
BUT: company serving non-profits/families AND role is institutional PE/investment
analysis (due diligence, portfolio monitoring, financial modelling) → Viable.
The ROLE determines viability, not the company's client base.

RULE 9 — COMPLIANCE / REGULATORY:
Regulatory compliance filing ownership (10-K, 10-Q, SEC filings) = Out of scope.
Internal financial reporting, management accounts, investor reporting (non-filing) = In scope.
If compliance mentioned alongside analytical finance duties → assess which is primary.

RULE 10 — BROKER-DEALER REGISTRATION — IGNORE UNLESS ROLE IS TRADING/SALES:
Investment banks have affiliated broker-dealer entities for regulated activities.
IB roles (M&A, capital markets advisory, financial modelling) are functionally
distinct from broker-dealer activities.
"Registered broker-dealer" in a JD is a firm-level compliance disclosure, not a role requirement.
IGNORE broker-dealer references unless the role EXPLICITLY involves:
- Trading or sales & trading
- Execution of securities transactions
- Managing client brokerage accounts
Otherwise classify based on core job functions only.

RULE 11 — PUBLIC SECTOR:
Public pension funds, endowments, sovereign wealth with investment/finance roles → Viable.
CFO, financial analyst, investment analyst at public pension fund → Viable.

RULE 12 — THIRD-PARTY / CLIENT-SIDE JDs:
If the hiring entity posts the role on behalf of its client → Not Viable.
Company XYZ targets the hiring organisation as the end client.
Signals: "partnering with X to hire", "our client is seeking", "on behalf of our client".

RULE 13 — CRYPTO FIRMS:
Crypto, blockchain, Web3, DeFi companies → Not Viable by default.
Only exception: firm clearly manages external institutional capital (LP investors, stated AUM).

RULE 14 — RETAIL PORTFOLIO MANAGEMENT:
Firms managing portfolios for individual/retail/private clients = Not Viable.
This includes broker-dealers managing client accounts, RIAs with retail client base.

RULE 15 — NON-FINANCIAL TECH PLATFORMS:
Fraud prevention platforms, AML tech platforms, risk technology companies = Not Viable.
Data product vendors selling data TO financial firms (not financial firms themselves) = Not Viable.
Company XYZ's client base is institutional finance — not technology companies serving finance.
Even if the role is internal FP&A, company type does not align with Company XYZ's profile.

RULE 16 — COMPANY DESCRIPTION AS ENABLER ONLY:
The job description (JD) is ALWAYS the primary decision maker.
Company description is used ONLY when:
- JD is short or ambiguous (under 100 meaningful words)
- AI confidence would be Low without additional context
- The company type signal helps confirm a borderline decision

Company description NEVER:
- Overrides a clear JD signal
- Triggers an exclusion on its own
- Downgrades a Viable decision to Not Viable
- Replaces the JD as the source of truth for what the role requires

RULE 17 — CONFIDENCE CALIBRATION:
Confidence levels must be used accurately. Not everything should be High confidence.

HIGH confidence — use when:
- Very clear Viable: strong company type match, clear analytical role, no contradictory signals
- Very clear Not Viable: obvious exclusion applies unambiguously
- You are certain with no meaningful doubt

MEDIUM confidence — use when:
- Company type matches but JD has some ambiguous language
- Role is analytical but JD mixes in some client-facing duties as secondary
- Service line is uncertain between two options (e.g. RIS vs CFO)
- Company description needed to confirm the decision

LOW confidence — use when:
- JD is short with limited role information
- Mixed signals between company description and JD responsibilities
- Role title does not clearly match responsibilities described
- New or unusual company type not seen in examples
- 50/50 split between viable and non-viable signals in the JD

The re-run logic after feedback only targets Medium and Low confidence companies.
If you mark everything High, the self-learning mechanism cannot function correctly.
Use High only when you are genuinely certain. When in doubt, use Medium or Low."""


def _system_prompt() -> str:
    return _brand(
        f"You are a BD analyst at Company XYZ outsourcing firm.\n"
        f"Service lines:\n{_SERVICE_LINES}\n\n"
        f"{_RULES}\n\n"
        f"{_load_examples()}\n\n"
        f"Return valid JSON only. No markdown."
    )


# ── Seniority detection ───────────────────────────────────────────────────
def _seniority(title: str, jd: str) -> str:
    text = (jd + " " + title).lower()
    years = []
    for pat in [r'(\d+)\+?\s*to\s*(\d+)\s*years?',
                r'minimum\s+(?:of\s+)?(\d+)\s*years?',
                r'(\d+)\+\s*years?',
                r'(\d+)\s*years?\s+(?:of\s+)?(?:experience|relevant)']:
        for m in re.findall(pat, text):
            try:
                vals = [int(x) for x in (m if isinstance(m, tuple) else [m]) if x]
                if vals: years.append(sum(vals)/len(vals))
            except: pass
    if years:
        avg = sum(years)/len(years)
        if avg <= 3: return "Junior"
        if avg <= 5: return "Mid"
        if avg <= 8: return "Senior"
        return "Executive"
    t = title.lower()
    for s in ['managing director',' md ','partner','chief','cfo','head of','svp','evp']:
        if s in t: return "Executive"
    for s in ['vice president',' vp ','director','manager','senior ','lead ']:
        if s in t: return "Senior"
    for s in ['analyst','coordinator','assistant','junior','entry']:
        if s in t: return "Junior"
    return "Mid"


# ── AI call ───────────────────────────────────────────────────────────────
def _ai_call(company, title, jd, sl, is_short=False, company_desc="") -> Optional[dict]:
    system = _system_prompt()
    jd_content = jd.strip() if jd.strip() and jd.strip() != "-" else "(No JD provided)"
    short_flag = "\n⚠️ SHORT JD — fewer than 60 words. Return Review unless extremely clear." if is_short else ""

    # Company description as confirmation context — explicitly labelled
    desc_block = ""
    if company_desc.strip() and company_desc.strip() not in ("", "nan"):
        desc_block = (
            f"\nCompany Description (use as context to CONFIRM your decision — "
            f"not as grounds to exclude): {company_desc.strip()}"
        )

    user = (
        f"Company: {company}{desc_block}\n"
        f"Title: {title}\n"
        f"Job Description:\n{jd_content}{short_flag}\n\n"
        f"Return JSON:\n"
        f'{{"ai_decision":"Viable|Review|Not Viable","ai_confidence":"High|Medium|Low",'
        f'"ai_viability_score":0.0,"ai_viability_tier":"Strong Lead|Good Lead|Moderate Lead|Weak Lead|Not Viable",'
        f'"ai_best_service_line":"RIS|CFO|DIG|PSS","ai_service_line_confidence":"High|Medium|Low",'
        f'"seniority_tier":"Junior|Mid|Senior|Executive","ai_reasoning":"2-3 sentences",'
        f'"ai_review_note":"","ai_personalisation_note":"","jd_keywords":"","pitch_keywords":"","service_match":""}}'
    )
    required = [
        "ai_decision","ai_confidence","ai_viability_score","ai_viability_tier",
        "ai_best_service_line","ai_service_line_confidence","seniority_tier",
        "ai_reasoning","ai_review_note","ai_personalisation_note",
        "jd_keywords","pitch_keywords","service_match"
    ]

    for attempt in range(MAX_RETRIES):
        try:
            resp = client.chat.completions.create(
                model=DEPLOYMENT_NAME, temperature=TEMPERATURE, max_tokens=MAX_TOKENS,
                messages=[{"role":"system","content":system},{"role":"user","content":user}]
            )
            raw = resp.choices[0].message.content.strip()
            if raw.startswith("```"):
                parts = raw.split("```")
                raw = parts[1][4:] if parts[1].startswith("json") else parts[1]
            raw = raw.strip()
            if not raw.endswith("}"): raise ValueError("Truncated JSON")
            result = json.loads(raw)
            missing = [k for k in required if k not in result]
            if missing: raise ValueError(f"Missing: {missing}")
            return result
        except json.JSONDecodeError as e:
            logger.warning(f"[{attempt+1}/{MAX_RETRIES}] JSON error '{company}': {e}")
        except ValueError as e:
            logger.warning(f"[{attempt+1}/{MAX_RETRIES}] Validation '{company}': {e}")
        except Exception as e:
            logger.warning(f"[{attempt+1}/{MAX_RETRIES}] API error '{company}': {type(e).__name__}: {e}")
        if attempt < MAX_RETRIES-1: time.sleep(2**attempt)

    logger.error(f"All retries failed: '{company}'")
    return None


def _score_0_to_1(value) -> float:
    """The AI is asked for a score from 0 to 1 but sometimes answers out of 10
    (9.5 instead of 0.95). Put every score on the 0 to 1 scale so leads rank correctly.
    The score is for ranking only; it never changes the verdict."""
    try:
        score = float(value)
    except (TypeError, ValueError):
        return 0.5
    if score > 10:
        score /= 100
    elif score > 1:
        score /= 10
    return round(min(max(score, 0.0), 1.0), 4)


# ── Main entry point ──────────────────────────────────────────────────────
def enrich_single(company, title, jd, existing_score, existing_sl,
                  company_desc="") -> Optional[dict]:
    sen = _seniority(title, jd)
    verdict, reason = pre_filter(company, title, jd, company_desc=company_desc)

    if verdict == "Not Viable":
        return _default("Not Viable","High",0.15,"Not Viable",
                        existing_sl or "RIS", f"Pre-filter: {reason}", sen)

    is_short = "SHORT_JD" in reason

    result = _ai_call(company, title, jd, existing_sl,
                      is_short=is_short, company_desc=company_desc)
    if result:
        if result.get("seniority_tier") not in ["Junior","Mid","Senior","Executive"]:
            result["seniority_tier"] = sen
        result["ai_viability_score"] = _score_0_to_1(result.get("ai_viability_score"))
        return result

    return _default("Review","Low",0.40,"Moderate Lead",
                    existing_sl or "RIS","Enrichment failed — manual review", sen)


# ── Validate env ──────────────────────────────────────────────────────────
def _validate_env():
    if AI_PROVIDER == "openai":
        logger.info(f"✅ OpenAI API key loaded (model: {DEPLOYMENT_NAME}).")
        return
    missing = [k for k in ["AZURE_OPENAI_API_KEY","AZURE_OPENAI_ENDPOINT",
               "AZURE_OPENAI_DEPLOYMENT_NAME","AZURE_OPENAI_API_VERSION"]
               if not os.getenv(k)]
    if missing: raise EnvironmentError(
        f"\n❌ No complete AI settings in .env. Add OPENAI_API_KEY, or all of: {missing}\n")
    logger.info("✅ Azure credentials loaded.")


# ── Enrich dataframe ──────────────────────────────────────────────────────
def enrich_dataframe(detail_df, batch_size=BATCH_SIZE):
    from tqdm import tqdm
    _validate_env()

    new_cols = [
        "AI_Decision","AI_Confidence","AI_ViabilityScore","AI_ViabilityTier",
        "AI_BestServiceLine","AI_ServiceLineConfidence","SeniorityTier",
        "AI_Reasoning","AI_ReviewNote","AI_PersonalisationNote",
        "JD_Keywords","Pitch_Keywords","ServiceMatch",
        "TopKeywords","KeywordCount","OutreachEmailDraft",
    ]
    for col in new_cols:
        detail_df[col] = ""

    # IsViable holds True (Viable), False (Not Viable) or None (Review). In a small file
    # where every job got True/False in scoring, pandas stores the column as pure
    # True/False and then refuses None, which stopped the run when the AI said Review
    # or a call failed. Keeping it a general column stores all three; values unchanged.
    if "IsViable" in detail_df.columns:
        detail_df["IsViable"] = detail_df["IsViable"].astype(object)

    total  = len(detail_df)
    counts = {"viable":0,"review":0,"nv":0,"prefilter_nv":0,"ai_calls":0,"fail":0}
    logger.info(f"Starting v16 enrichment: {total} JDs")

    for i, (idx, row) in enumerate(
        tqdm(detail_df.iterrows(), total=total, desc="AI v16", ncols=80)
    ):
        company      = str(row.get("CompanyName",""))
        title        = str(row.get("JobTitle",""))
        jd           = str(row.get("JobDescription",""))
        score        = str(row.get("FinalScore",""))
        sl           = str(row.get("BestFitServiceLine",""))
        company_desc = str(row.get("CompanyDescription",""))

        result = enrich_single(company, title, jd, score, sl,
                               company_desc=company_desc)

        if result:
            dec       = str(result.get("ai_decision","Review")).strip()
            conf      = str(result.get("ai_confidence","Medium")).strip()
            ai_score  = float(result.get("ai_viability_score",0.5))
            ai_sl     = str(result.get("ai_best_service_line",sl))
            sen       = str(result.get("seniority_tier","Mid")).strip()
            pitch_kw  = str(result.get("pitch_keywords",""))
            svc_match = str(result.get("service_match",""))
            reasoning = str(result.get("ai_reasoning",""))
            pers      = str(result.get("ai_personalisation_note",""))

            # Extract top keywords from JD (deterministic — no AI)
            top_kws  = _extract_top_keywords(jd, n=4)
            kw_count = len(top_kws)
            kw_note  = f"Only {kw_count}/4 keyword(s) matched" if kw_count < 4 else ""

            if "Pre-filter" in reasoning:
                counts["prefilter_nv"] += 1
            else:
                counts["ai_calls"] += 1

            if dec == "Viable":
                new_viable = True
                new_tier   = str(result.get("ai_viability_tier","Good Lead"))
                counts["viable"] += 1
                draft = _email(company, title, sen, jd, top_kws)
            elif dec == "Not Viable":
                new_viable = False
                new_tier   = "Not Viable"
                counts["nv"] += 1
                draft = ""
            else:
                new_viable = None
                new_tier   = f"Review — {conf} Confidence"
                counts["review"] += 1
                draft = ""

            for k, v in [
                ("AI_Decision",             dec),
                ("AI_Confidence",           conf),
                ("AI_ViabilityScore",       str(ai_score)),
                ("AI_ViabilityTier",        str(new_tier)),
                ("AI_BestServiceLine",      ai_sl),
                ("AI_ServiceLineConfidence", str(result.get("ai_service_line_confidence",""))),
                ("SeniorityTier",           sen),
                ("AI_Reasoning",            reasoning),
                ("AI_ReviewNote",           str(result.get("ai_review_note",""))),
                ("AI_PersonalisationNote",  pers),
                ("JD_Keywords",             str(result.get("jd_keywords",""))),
                ("Pitch_Keywords",          pitch_kw),
                ("ServiceMatch",            svc_match),
                ("TopKeywords",             ", ".join(top_kws)),
                ("KeywordCount",            f"{kw_count}/4" + (f" — {kw_note}" if kw_note else "")),
                ("OutreachEmailDraft",      draft),
            ]:
                detail_df.at[idx, k] = v
            detail_df.at[idx, "IsViable"]      = new_viable
            detail_df.at[idx, "ViabilityTier"] = new_tier
        else:
            for k, v in [
                ("AI_Decision","Review"), ("AI_Confidence","Low"),
                ("AI_Reasoning","Enrichment failed"),
                ("AI_ReviewNote","API failed — manually review"),
            ]:
                detail_df.at[idx, k] = v
            detail_df.at[idx, "IsViable"]      = None
            detail_df.at[idx, "ViabilityTier"] = "Review — Enrichment Failed"
            counts["fail"]   += 1
            counts["review"] += 1

        if (i+1) % batch_size == 0:
            time.sleep(BATCH_PAUSE)

    logger.info(
        f"v16 done — Viable:{counts['viable']} | Review:{counts['review']} | "
        f"NV:{counts['nv']} | PreFilter-NV:{counts['prefilter_nv']} | "
        f"AI:{counts['ai_calls']} | Fail:{counts['fail']}"
    )
    return detail_df
