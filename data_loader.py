"""
data_loader.py
--------------
Loads all input Excel files and returns clean DataFrames.
Handles messy real-world data: extra spaces, mixed case, empty cells.
You never need to pre-clean your Excel files.
"""

import pandas as pd
import logging
from utils import normalise_company

logger = logging.getLogger(__name__)


def _read_excel(filepath: str) -> pd.DataFrame:
    """
    Safe Excel reader.
    - Strips whitespace from all column names and string values
    - Replaces empty cells with empty string (never NaN)
    """
    try:
        df = pd.read_excel(filepath)
    except Exception as e:
        raise ValueError(
            f"\n❌ Could not read '{filepath}'\n"
            f" Error: {e}\n"
            f" Make sure the file exists and is NOT open in Excel."
        ) from e

    # Clean column names
    df.columns = (
        df.columns.astype(str)
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
    )

    # Clean all string cells
    for col in df.columns:
        if df[col].dtype == object:
            df[col] = (
                df[col]
                .fillna("")
                .astype(str)
                .str.strip()
                .str.replace(r"\s+", " ", regex=True)
            )

    return df


def _match_column(columns: list, target: str) -> str:
    """
    Flexible column name matching.
    Handles: 'Job Description', 'job_description', 'JobDescription' etc.
    Returns the actual column name if found, else None.
    """
    target_clean = target.lower().replace(" ", "").replace("_", "")
    for col in columns:
        col_clean = col.lower().replace(" ", "").replace("_", "")
        if col_clean == target_clean:
            return col
    return None


def load_jobs(filepath: str) -> pd.DataFrame:
    """
    Load job descriptions file.
    Required columns: JobDescription, CompanyName, JobTitle
    Optional column:  CompanyDescription (separate from JD — used for company-type context)
    """
    df = _read_excel(filepath)

    # Map flexible column names to standard names
    rename = {}
    for target in ["JobDescription", "CompanyName", "JobTitle", "CompanyDescription"]:
        found = _match_column(list(df.columns), target)
        if found:
            rename[found] = target

    df = df.rename(columns=rename)

    # Validate required columns
    missing = {"JobDescription", "CompanyName", "JobTitle"} - set(df.columns)
    if missing:
        raise ValueError(
            f"\n❌ Jobs file missing columns: {missing}\n"
            f" Columns found: {list(df.columns)}\n"
            f" Check your Excel column headers."
        )

    # Add empty CompanyDescription if not present
    if "CompanyDescription" not in df.columns:
        df["CompanyDescription"] = ""

    logger.info(f"Loaded {len(df)} job descriptions from '{filepath}'")
    has_desc = (df["CompanyDescription"].str.strip() != "").sum()
    if has_desc:
        logger.info(f"  CompanyDescription populated for {has_desc}/{len(df)} rows")
    else:
        logger.info(f"  CompanyDescription column not found or empty — using JD only")

    return df[["JobDescription", "CompanyName", "JobTitle", "CompanyDescription"]]


def load_keywords(filepath: str) -> dict:
    """
    Load service line keywords.
    Expected columns: service_line, type, keyword
    Returns: {'RIS': {'inclusion': [...], 'exclusion': []}, ...}
    """
    df = _read_excel(filepath)

    rename = {}
    for target in ["service_line", "type", "keyword"]:
        found = _match_column(list(df.columns), target)
        if found:
            rename[found] = target
    df = df.rename(columns=rename)

    result = {}
    for sl in df["service_line"].unique():
        sl_key = str(sl).strip().upper()
        result[sl_key] = {}
        sl_df = df[df["service_line"] == sl]
        for ktype in ["inclusion", "exclusion"]:
            kws = (
                sl_df[sl_df["type"].str.lower().str.strip() == ktype]["keyword"]
                .astype(str).str.strip().str.lower().tolist()
            )
            result[sl_key][ktype] = [k for k in kws if k and k != "nan"]

    for sl, types in result.items():
        logger.info(
            f" {sl}: {len(types.get('inclusion', []))} inclusion, "
            f"{len(types.get('exclusion', []))} exclusion keywords"
        )
    return result


def load_service_offerings(filepath: str, pss_description: str) -> dict:
    """
    Load service line descriptions.
    Returns: {'RIS': '...', 'CFO': '...', 'DIG': '...', 'PSS': '...'}
    """
    df = _read_excel(filepath)

    rename = {}
    for target in ["service_line", "description"]:
        found = _match_column(list(df.columns), target)
        if found:
            rename[found] = target
    df = df.rename(columns=rename)

    offerings = {}
    for _, row in df.iterrows():
        sl = str(row.get("service_line", "")).strip().upper()
        desc = str(row.get("description", "")).strip()
        if sl and desc:
            offerings[sl] = desc

    if "PSS" not in offerings or not offerings.get("PSS"):
        offerings["PSS"] = pss_description

    logger.info(f"Service offerings loaded: {list(offerings.keys())}")
    return offerings


def load_excluded_companies(filepath: str) -> pd.DataFrame:
    """Load excluded companies. Returns DataFrame with CompanyName, Reason."""
    df = _read_excel(filepath)

    rename = {}
    for target in ["CompanyName", "Reason"]:
        found = _match_column(list(df.columns), target)
        if found:
            rename[found] = target
    df = df.rename(columns=rename)

    missing = {"CompanyName", "Reason"} - set(df.columns)
    if missing:
        raise ValueError(f"Excluded companies file missing columns: {missing}")

    logger.info(f"Loaded {len(df)} excluded companies")
    return df


def build_excluded_lookup(excluded_df: pd.DataFrame) -> dict:
    """
    Build fast lookup dict for fuzzy company matching.
    Returns: {normalised_name: (original_name, reason)}
    """
    lookup = {}
    for _, row in excluded_df.iterrows():
        original = str(row["CompanyName"]).strip()
        reason = str(row["Reason"]).strip()
        norm = normalise_company(original)
        if norm:
            lookup[norm] = (original, reason)
    logger.info(f"Excluded company lookup: {len(lookup)} entries")
    return lookup
