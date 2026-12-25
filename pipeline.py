"""
pipeline.py
-----------
The Intelligent Cascade Lead Identification System — 3 stages.

Stage 1: Hard Exclusions (PhD, Recruiter titles, company fuzzy match)
Stage 2: Parallel Scoring (keyword + semantic + company boost + title modifier)
Stage 3: Viability Matrix (score + hard skills → Viable / Not Viable / Review)
"""

import logging
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Tuple
from tqdm import tqdm

from config import (
    PHD_PATTERNS,
    PHD_NEGATIONS,
    HARD_EXCLUDED_TITLES,
    FUZZY_MATCH_THRESHOLD,
    MIN_COMPANY_NAME_LENGTH,
    KEYWORD_SCORE_WEIGHT,
    SEMANTIC_SCORE_WEIGHT,
    COMPANY_TYPE_BOOST_HIGH,
    COMPANY_TYPE_BOOST_MEDIUM,
    HIGH_VALUE_COMPANY_SIGNALS,
    MEDIUM_VALUE_COMPANY_SIGNALS,
    EXCLUSION_LITERAL_WEIGHT,
    EXCLUSION_SEMANTIC_WEIGHT,
    EXCLUSION_SENTENCE_THRESHOLD,
    EXCLUSION_COMBINED_THRESHOLD,
    EXCLUSION_SCORE_PENALTY,
    TITLE_BOOST_KEYWORDS,
    TITLE_BOOST_AMOUNT,
    TITLE_PENALTY_AMOUNT,
    MIN_KEYWORD_MATCHES_FOR_SEMANTIC,
    VIABILITY_MATRIX,
    API_REVIEW_BAND_MIN,
    API_REVIEW_BAND_MAX,
    SENIORITY_5_KEYWORDS,
    SENIORITY_3_KEYWORDS,
    SENIORITY_2_KEYWORDS,
    DETAIL_COLUMNS,
    EXCLUSION_COLUMNS,
)
from utils import (
    normalise,
    contains_phd,
    contains_hard_excluded_title,
    find_excluded_company,
    is_empty_jd,
    jd_snippet,
)
from semantic_engine import (
    build_service_vectors,
    score_jd_semantically,
    check_exclusion_in_context,
    compute_company_type_boost,
)
from skill_extractor import (
    score_keywords,
    extract_hard_skills,
    count_hard_skills,
    skills_to_json,
    key_skills_flat,
    keywords_flat,
    best_service_line,
    score_seniority,
    infer_pain_point,
    estimate_urgency,
)

logger = logging.getLogger(__name__)


class LeadPipeline:

    def __init__(self, keywords, service_offerings, excluded_lookup):
        self.keywords = keywords
        self.service_offerings = service_offerings
        self.excluded_lookup = excluded_lookup
        self.service_lines = ["RIS", "CFO", "DIG", "PSS"]
        self.exclusion_kws = keywords.get("ALL", {}).get("exclusion", [])

        logger.info("Building semantic service vectors...")
        self.service_vectors = build_service_vectors(service_offerings, keywords)
        logger.info("Pipeline ready.")

    # ── Stage 1 ───────────────────────────────────────────────────
    def _stage1(self, row: pd.Series) -> Tuple[bool, str, str, float]:
        title = str(row.get("JobTitle", ""))
        jd = str(row.get("JobDescription", ""))
        company = str(row.get("CompanyName", ""))

        # PhD in title or JD
        if contains_phd(title, PHD_PATTERNS, PHD_NEGATIONS) or \
                contains_phd(jd, PHD_PATTERNS, PHD_NEGATIONS):
            return True, "PhD Mentioned", "", 0.0

        # Recruiter / HR title
        matched = contains_hard_excluded_title(title, HARD_EXCLUDED_TITLES)
        if matched:
            return True, f"Internal Recruitment Role: '{matched}'", "", 0.0

        # Company fuzzy match
        is_excl, reason, matched_name, score = find_excluded_company(
            company,
            self.excluded_lookup,
            FUZZY_MATCH_THRESHOLD,
            MIN_COMPANY_NAME_LENGTH,
        )
        if is_excl:
            return True, reason, matched_name, score

        return False, "", "", 0.0

    # ── Stage 2 ───────────────────────────────────────────────────
    def _stage2(self, row: pd.Series, jd_empty: bool) -> Dict:
        title = str(row.get("JobTitle", ""))
        jd = str(row.get("JobDescription", ""))
        company = str(row.get("CompanyName", ""))

        # Keyword scoring — all service lines in parallel
        kw_scores = {}
        matched_kws = {}
        total_matches = 0
        for sl in self.service_lines:
            score, matched = score_keywords(jd, self.keywords.get(sl, {}).get("inclusion", []))
            kw_scores[sl] = score
            matched_kws[sl] = matched
            total_matches += len(matched)

        # Semantic scoring — all service lines in parallel
        if jd_empty or total_matches < MIN_KEYWORD_MATCHES_FOR_SEMANTIC:
            sem_scores = {sl: 0.0 for sl in self.service_lines}
        else:
            sem_scores = score_jd_semantically(jd, self.service_vectors)

        # Combine keyword + semantic per service line
        combined = {}
        for sl in self.service_lines:
            combined[sl] = (
                kw_scores[sl] * KEYWORD_SCORE_WEIGHT
                + sem_scores[sl] * SEMANTIC_SCORE_WEIGHT
            )

        # Company type boost
        boost, company_signal = compute_company_type_boost(
            company,
            jd,
            HIGH_VALUE_COMPANY_SIGNALS,
            MEDIUM_VALUE_COMPANY_SIGNALS,
            COMPANY_TYPE_BOOST_HIGH,
            COMPANY_TYPE_BOOST_MEDIUM,
        )
        for sl in self.service_lines:
            combined[sl] = min(combined[sl] + boost, 1.0)

        # Exclusion keyword penalty (context-aware, not a hard gate)
        excl_triggered = []
        if not jd_empty and self.exclusion_kws:
            _, excl_triggered = check_exclusion_in_context(
                jd,
                self.exclusion_kws,
                EXCLUSION_LITERAL_WEIGHT,
                EXCLUSION_SEMANTIC_WEIGHT,
                EXCLUSION_SENTENCE_THRESHOLD,
                EXCLUSION_COMBINED_THRESHOLD,
            )
        penalty = min(len(excl_triggered) * EXCLUSION_SCORE_PENALTY, 0.40)
        for sl in self.service_lines:
            combined[sl] = max(combined[sl] - penalty, 0.0)

        # Best service line
        best_sl = best_service_line(combined)
        best_score = combined[best_sl]

        # Title modifier — applied AFTER JD scoring
        title_norm = normalise(title)
        has_pos = any(kw in title_norm for kw in TITLE_BOOST_KEYWORDS)
        if has_pos:
            best_score = min(best_score + TITLE_BOOST_AMOUNT, 1.0)
        elif not jd_empty:
            best_score = max(best_score + TITLE_PENALTY_AMOUNT, 0.0)

        # Hard skill extraction
        skills_dict = extract_hard_skills(jd, self.keywords, is_short_jd=jd_empty)
        num_skills = count_hard_skills(skills_dict)

        # Exact keyword match score (total matched / total keywords across all SLs)
        total_kws = sum(
            len(self.keywords.get(sl, {}).get("inclusion", []))
            for sl in self.service_lines
        )
        total_matched = sum(len(v) for v in matched_kws.values())
        exact_kw_score = f"{(total_matched / total_kws * 100):.1f}%" if total_kws else "0.0%"

        # Seniority, pain point, urgency
        seniority = score_seniority(
            title,
            SENIORITY_5_KEYWORDS,
            SENIORITY_3_KEYWORDS,
            SENIORITY_2_KEYWORDS,
        )
        pain_point = infer_pain_point(jd, best_sl)
        urgency = estimate_urgency(jd)

        avg_sem = float(np.mean(list(sem_scores.values())))
        semantic_score_1_5 = round(1 + avg_sem * 4, 1)
        return {
            "best_sl": best_sl,
            "best_score": round(best_score, 4),
            "combined": combined,
            "matched_kws": matched_kws,
            "sem_scores": sem_scores,
            "company_signal": company_signal,
            "excl_triggered": excl_triggered,
            "skills_dict": skills_dict,
            "num_skills": num_skills,
            "exact_kw_score": exact_kw_score,
            "seniority": seniority,
            "pain_point": pain_point,
            "urgency": urgency,
            "semantic_score_1_5": semantic_score_1_5,
        }

    # ── Stage 3 ───────────────────────────────────────────────────
    def _stage3(
        self, score: float, num_skills: int, jd_empty: bool
    ) -> Tuple[Optional[bool], str, str]:
        if jd_empty:
            return None, "Human Review — No JD", "Insufficient JD content for automated scoring"

        for min_s, max_s, min_skills, tier, viable in VIABILITY_MATRIX:
            if not (min_s <= score <= max_s):
                continue
            if viable is False:
                return False, tier, f"Score {score:.0%} below minimum threshold"
            if num_skills >= min_skills:
                reason = (
                    f"Score {score:.0%}, {num_skills} hard skill(s) matched — "
                    f"borderline, human review recommended"
                    if viable is None
                    else
                    f"Score {score:.0%} meets {tier} with {num_skills} hard skill(s)"
                )
                return viable, tier, reason
            else:
                return False, "Not Viable", (
                    f"Score {score:.0%} but only {num_skills} hard skill(s) matched "
                    f"(need {min_skills} for this tier)"
                )

        return False, "Not Viable", f"Score {score:.0%} below all thresholds"

    # ── Process one row ───────────────────────────────────────────
    def process_row(self, row: pd.Series) -> Tuple[Optional[Dict], Optional[Dict]]:
        """
        Returns (detail_result, exclusion_result).
        Exactly one will be populated.
        """
        company = str(row.get("CompanyName", "")).strip()
        title = str(row.get("JobTitle", "")).strip()
        jd = str(row.get("JobDescription", "")).strip()
        company_desc = str(row.get("CompanyDescription", "")).strip()
        jd_empty = is_empty_jd(jd)

        # Stage 1
        excluded, excl_reason, matched_name, fuzzy_score = self._stage1(row)
        if excluded:
            return None, {
                "CompanyName": company,
                "JobTitle": title,
                "JDSnippet": jd_snippet(jd),
                "ExclusionReason": excl_reason,
                "FuzzyMatchScore": f"{fuzzy_score:.1f}%" if fuzzy_score else "N/A",
                "MatchedExcludedName": matched_name,
            }

        # Stage 2
        s2 = self._stage2(row, jd_empty)

        # Stage 3
        is_viable, tier, reasoning = self._stage3(
            s2["best_score"], s2["num_skills"], jd_empty
        )

        api_flag = (
            "Queued for API review"
            if is_viable is False
            and API_REVIEW_BAND_MIN <= s2["best_score"] <= API_REVIEW_BAND_MAX
            else ""
        )

        detail = {
            "CompanyName": company,
            "JobTitle": title,
            "CompanyDescription": company_desc,
            "JobDescription": jd,
            "IsViable": is_viable,
            "ViabilityTier": tier,
            "ExclusionReason": reasoning,
            "FinalScore": f"{s2['best_score'] * 100:.2f}%",
            "ExactKeywordMatchScore": s2["exact_kw_score"],
            "KeySkillsExtracted": key_skills_flat(s2["skills_dict"]),
            "BestFitServiceLine": s2["best_sl"],
            "CoreServiceAlignment": f"{s2['combined'].get(s2['best_sl'], 0) * 100:.2f}%",
            "RIS_Alignment": f"{s2['combined'].get('RIS', 0) * 100:.2f}%",
            "CFO_Alignment": f"{s2['combined'].get('CFO', 0) * 100:.2f}%",
            "DIG_Alignment": f"{s2['combined'].get('DIG', 0) * 100:.2f}%",
            "PSS_Alignment": f"{s2['combined'].get('PSS', 0) * 100:.2f}%",
            "NumberOfKeyHardSkillsMatched": s2["num_skills"],
            "CoreServiceLineSpecificSkills": skills_to_json(s2["skills_dict"]),
            "MatchedKeywords": keywords_flat(s2["matched_kws"]),
            "RoleSeniority": s2["seniority"],
            "LeadUrgency": s2["urgency"],
            "IdentifiedPainPoint": s2["pain_point"],
            "SemanticMatchScore": s2["semantic_score_1_5"],
            "CompanyTypeSignal": s2["company_signal"],
            "JDLengthFlag": "Insufficient JD Data" if jd_empty else "",
            "APIReviewFlag": api_flag,
        }
        return detail, None

    # ── Run full dataset ──────────────────────────────────────────
    def run(self, jobs_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.DataFrame]:
        detail_rows = []
        exclusion_rows = []

        for _, row in tqdm(
            jobs_df.iterrows(),
            total=len(jobs_df),
            desc="Processing JDs",
            ncols=80,
        ):
            try:
                detail, excl = self.process_row(row)
                if detail is not None:
                    detail_rows.append(detail)
                if excl is not None:
                    exclusion_rows.append(excl)
            except Exception as e:
                logger.error(
                    f"Error: {row.get('CompanyName', '?')} / "
                    f"{row.get('JobTitle', '?')}: {e}"
                )
                detail_rows.append({
                    "CompanyName": row.get("CompanyName", ""),
                    "JobTitle": row.get("JobTitle", ""),
                    "JobDescription": row.get("JobDescription", ""),
                    "IsViable": False,
                    "ViabilityTier": "Error",
                    "ExclusionReason": f"Processing error: {e}",
                    **{
                        c: ""
                        for c in DETAIL_COLUMNS
                        if c not in [
                            "CompanyName",
                            "JobTitle",
                            "JobDescription",
                            "IsViable",
                            "ViabilityTier",
                            "ExclusionReason",
                        ]
                    },
                })

        detail_df = pd.DataFrame(detail_rows)
        exclusions_df = (
            pd.DataFrame(exclusion_rows)
            if exclusion_rows
            else pd.DataFrame(columns=EXCLUSION_COLUMNS)
        )

        for col in DETAIL_COLUMNS:
            if col not in detail_df.columns:
                detail_df[col] = ""
        for col in EXCLUSION_COLUMNS:
            if col not in exclusions_df.columns:
                exclusions_df[col] = ""

        detail_df = detail_df[DETAIL_COLUMNS]
        exclusions_df = exclusions_df[EXCLUSION_COLUMNS]

        viable = (detail_df["IsViable"] == True).sum()
        review = detail_df["IsViable"].isna().sum()
        no = (detail_df["IsViable"] == False).sum()
        logger.info(
            f"Results — Viable: {viable} | Review: {review} | Not Viable: {no} | "
            f"Excluded: {len(exclusions_df)}"
        )

        return detail_df, exclusions_df
