"""
config.py
---------
Single source of truth for ALL business rules, thresholds, and constants.
If you want to tune the system, this is the ONLY file you need to edit.
"""

# ── Input / Output file names ──────────────────────────────────────────────
JOBS_FILE = "job_posts.xlsx"
KEYWORDS_FILE = "service_line_keywords.xlsx"
SERVICE_OFFERINGS_FILE = "service_offerings.xlsx"
EXCLUDED_COMPANIES_FILE = "excluded_companies.xlsx"
OUTPUT_FILE = "lead_generation_output.xlsx"

# ── PSS Service Line Description ──────────────────────────────────────────
PSS_DESCRIPTION = (
 "Professional Support Services providing backend data extraction, "
 "data management, and research support using tools such as Preqin, "
 "Bloomberg, PitchBook, Capital IQ, and FactSet. Includes CRM management, "
 "data room management, virtual data room setup, deal tracking, "
 "list building, data cleansing, alternative asset data management, "
 "CRM pipeline management for investor relations and fundraising cycles, "
 "and presentation development."
)

# ══════════════════════════════════════════════════════════════════════════
# STAGE 1 — HARD EXCLUSIONS ONLY
# ══════════════════════════════════════════════════════════════════════════

# 1a. PhD patterns — checked in both title AND job description
PHD_PATTERNS = [
 "ph.d", "ph.d.", "phd", "p.h.d", "doctorate", "doctoral degree",
 "doctoral candidate", "phd required", "phd preferred",
 "phd candidate", "phd a plus", "phd is required",
 "doctor of philosophy",
]

# Negation phrases — if these appear, PhD mention is NOT a disqualifier
PHD_NEGATIONS = [
 "no phd", "not require phd", "phd not required",
 "phd is not", "without a phd", "phd unnecessary",
]

# 1b. Hard-excluded job titles — recruiter/HR roles only
HARD_EXCLUDED_TITLES = [
 "recruiter",
 "talent acquisition",
 "hr manager",
 "human resources manager",
 "human resources director",
 "people operations",
 "head of people",
 "chief people officer",
]

# 1c. Fuzzy company matching
FUZZY_MATCH_THRESHOLD = 95 # raised from 90 → reduces false positives like PDT/PJT
MIN_COMPANY_NAME_LENGTH = 8 # raised from 6 → short names too risky to fuzzy match

# ══════════════════════════════════════════════════════════════════════════
# STAGE 2 — PARALLEL SCORING
# ══════════════════════════════════════════════════════════════════════════

KEYWORD_SCORE_WEIGHT = 0.45
SEMANTIC_SCORE_WEIGHT = 0.55

COMPANY_TYPE_BOOST_HIGH = 0.12
COMPANY_TYPE_BOOST_MEDIUM = 0.06

HIGH_VALUE_COMPANY_SIGNALS = [
 "private equity", "investment bank", "asset management",
 "hedge fund", "venture capital", "reit",
 "fund management", "family office", "pension fund",
 "endowment", "sovereign wealth", "investment management",
 "capital partners", "capital management", "capital group",
 "securities", "investment advisory", "broker-dealer",
 "investment firm", "real estate investment", "real estate fund",
 "alternative investment", "credit fund", "growth equity",
 "buyout", "mezzanine", "infrastructure fund",
]

MEDIUM_VALUE_COMPANY_SIGNALS = [
 "real estate", "development", "property management",
 "lending", "fintech", "insurance", "accounting",
 "advisory", "financial", "wealth management",
 "investment", "capital", "fund",
]

EXCLUSION_LITERAL_WEIGHT = 0.60
EXCLUSION_SEMANTIC_WEIGHT = 0.40
EXCLUSION_SENTENCE_THRESHOLD = 0.72
EXCLUSION_COMBINED_THRESHOLD = 0.55
EXCLUSION_SCORE_PENALTY = 0.15

TITLE_BOOST_KEYWORDS = [
 "analyst", "associate", "vice president", "vp", "director",
 "manager", "controller", "head of", "cfo", "chief financial",
 "principal", "partner", "md", "managing director", "senior", "lead",
]
TITLE_BOOST_AMOUNT = 0.05
TITLE_PENALTY_AMOUNT = -0.05

MIN_KEYWORD_MATCHES_FOR_SEMANTIC = 1

# ══════════════════════════════════════════════════════════════════════════
# STAGE 3 — VIABILITY MATRIX
# ══════════════════════════════════════════════════════════════════════════

# (min_score, max_score, min_hard_skills, tier_label, is_viable)
# NOTE: Thresholds are set for keyword-only mode (semantic fallback = 0.50 neutral)
VIABILITY_MATRIX = [
 (0.65, 1.00, 4, "Strong Lead", True),
 (0.50, 0.65, 3, "Good Lead", True),
 (0.30, 0.50, 2, "Moderate Lead", True),
 (0.20, 0.30, 1, "Weak Lead — Review", None),
 (0.00, 0.20, 0, "Not Viable", False),
]

API_REVIEW_BAND_MIN = 0.35
API_REVIEW_BAND_MAX = 0.65

# ══════════════════════════════════════════════════════════════════════════
# SENIORITY
# ══════════════════════════════════════════════════════════════════════════
SENIORITY_5_KEYWORDS = [
 "vice president", "vp", "managing director", "head of",
 "chief financial officer", "cfo", "controller", "partner",
 "principal", "executive director", "senior director", "director",
]
SENIORITY_3_KEYWORDS = [
 "senior analyst", "senior associate", "senior financial",
 "senior manager", "manager", "associate director", "lead",
]
SENIORITY_2_KEYWORDS = [
 "analyst", "associate", "specialist", "assistant", "junior",
]

# ══════════════════════════════════════════════════════════════════════════
# OUTPUT COLUMNS
# ══════════════════════════════════════════════════════════════════════════

# Viable Leads sheet — clean focused view for outreach
VIABLE_COLUMNS = [
 "CompanyName",
 "JobTitle",
 "CompanyDescription",
 "IsViable",
 "FinalScore",
 "ExactKeywordMatchScore",
 "KeySkillsExtracted",
 "BestFitServiceLine",
 "ViabilityTier",
 "IdentifiedPainPoint",
 "CompanyTypeSignal",
 "JDLengthFlag",
 "APIReviewFlag",
]

# Full detail sheet — every scoring column
DETAIL_COLUMNS = [
 "CompanyName",
 "JobTitle",
 "CompanyDescription",
 "JobDescription",
 "IsViable",
 "ViabilityTier",
 "ExclusionReason",
 "FinalScore",
 "ExactKeywordMatchScore",
 "KeySkillsExtracted",
 "BestFitServiceLine",
 "CoreServiceAlignment",
 "RIS_Alignment",
 "CFO_Alignment",
 "DIG_Alignment",
 "PSS_Alignment",
 "NumberOfKeyHardSkillsMatched",
 "CoreServiceLineSpecificSkills",
 "MatchedKeywords",
 "RoleSeniority",
 "LeadUrgency",
 "IdentifiedPainPoint",
 "SemanticMatchScore",
 "CompanyTypeSignal",
 "JDLengthFlag",
 "APIReviewFlag",
]

EXCLUSION_COLUMNS = [
 "CompanyName",
 "JobTitle",
 "JDSnippet",
 "ExclusionReason",
 "FuzzyMatchScore",
 "MatchedExcludedName",
]
