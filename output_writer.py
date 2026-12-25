"""
output_writer.py
----------------
Writes the final Excel workbook with 5 sheets.
JobDescription column included in Viable and Not Viable sheets.
AI columns highlighted in purple, outreach columns in teal.
"""

import pandas as pd
import logging
from openpyxl import load_workbook
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

logger = logging.getLogger(__name__)

GREEN_FILL      = PatternFill("solid", fgColor="C6EFCE")
RED_FILL        = PatternFill("solid", fgColor="FFC7CE")
AMBER_FILL      = PatternFill("solid", fgColor="FFEB9C")
BLUE_FILL       = PatternFill("solid", fgColor="BDD7EE")
GREY_FILL       = PatternFill("solid", fgColor="F2F2F2")
PURPLE_FILL     = PatternFill("solid", fgColor="E8D5F5")
TEAL_FILL       = PatternFill("solid", fgColor="D5F5F0")
HEADER_FILL     = PatternFill("solid", fgColor="1F3864")
AI_HEADER_FILL  = PatternFill("solid", fgColor="6B2D8B")
OUT_HEADER_FILL = PatternFill("solid", fgColor="0D7377")
HEADER_FONT     = Font(color="FFFFFF", bold=True, size=10)

AI_COLUMNS = [
    "AI_Decision", "AI_Confidence",
    "AI_ViabilityScore", "AI_ViabilityTier",
    "AI_BestServiceLine", "AI_ServiceLineConfidence",
    "AI_Reasoning", "AI_ReviewNote", "AI_PersonalisationNote",
]

OUTREACH_COLUMNS = [
    "JD_Keywords", "Pitch_Keywords", "ServiceMatch", "OutreachEmailDraft",
]

# Viable Leads sheet — full detail with JD
VIABLE_DISPLAY_COLS = [
    "CompanyName", "JobTitle", "CompanyDescription", "JobDescription",
    "AI_Decision", "AI_Confidence",
    "AI_ViabilityScore", "AI_ViabilityTier",
    "AI_BestServiceLine", "AI_ServiceLineConfidence",
    "AI_Reasoning", "AI_PersonalisationNote",
    "TopKeywords", "KeywordCount",
    "JD_Keywords", "Pitch_Keywords", "ServiceMatch",
    "OutreachEmailDraft",
    "ExactKeywordMatchScore", "KeySkillsExtracted", "CompanyTypeSignal",
]

# Not Viable sheet — include JD and reasoning so user can audit
NOT_VIABLE_DISPLAY_COLS = [
    "CompanyName", "JobTitle", "CompanyDescription", "JobDescription",
    "AI_Decision", "AI_Confidence", "AI_ViabilityScore",
    "AI_Reasoning",
]


def _score_to_float(val) -> float:
    try:
        return float(str(val).replace("%", "")) / 100
    except Exception:
        return 0.0


def _ai_score_to_float(val) -> float:
    try:
        return float(str(val))
    except Exception:
        return 0.0


def _style_header(ws, ai_col_indices: set, out_col_indices: set):
    for i, cell in enumerate(ws[1], start=1):
        if i in out_col_indices:
            cell.fill = OUT_HEADER_FILL
        elif i in ai_col_indices:
            cell.fill = AI_HEADER_FILL
        else:
            cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(
            horizontal="center", wrap_text=True, vertical="center"
        )
    ws.row_dimensions[1].height = 36


def _get_col_indices(ws, col_names: list) -> set:
    indices = set()
    for cell in ws[1]:
        if cell.value in col_names:
            indices.add(cell.column)
    return indices


def _autofit(ws, max_width=80):
    for col in ws.columns:
        letter = get_column_letter(col[0].column)
        max_len = max(
            (len(str(c.value)) if c.value else 0 for c in col), default=10
        )
        ws.column_dimensions[letter].width = min(max_len + 3, max_width)


def write_output(
    detail_df: pd.DataFrame,
    exclusions_df: pd.DataFrame,
    output_path: str
):
    viable_df   = detail_df[detail_df["IsViable"] == True].copy()
    review_df   = detail_df[detail_df["IsViable"].isna()].copy()
    noviable_df = detail_df[detail_df["IsViable"] == False].copy()

    # Sort by AI score descending
    for df in [viable_df, review_df, noviable_df]:
        df["_sort"] = df["AI_ViabilityScore"].apply(_ai_score_to_float)

    viable_df   = viable_df.sort_values("_sort",   ascending=False).drop(columns=["_sort"])
    review_df   = review_df.sort_values("_sort",   ascending=False).drop(columns=["_sort"])
    noviable_df = noviable_df.sort_values("_sort", ascending=False).drop(columns=["_sort"])

    # Build focused display DataFrames
    viable_cols  = [c for c in VIABLE_DISPLAY_COLS    if c in viable_df.columns]
    nv_cols      = [c for c in NOT_VIABLE_DISPLAY_COLS if c in noviable_df.columns]

    viable_display   = viable_df[viable_cols]
    noviable_display = noviable_df[nv_cols]

    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        viable_display.to_excel(  writer, sheet_name="✅ Viable Leads",    index=False)

        # Add human-review columns to Review Required sheet before writing
        review_df_out = review_df.copy()
        review_df_out.insert(0, "Is Viable (Y/N)", "")
        review_df_out.insert(1, "Reason", "")

        # Flag short JDs — these need special attention
        def _is_short_jd_row(row):
            reasoning = str(row.get("AI_Reasoning", ""))
            jd = str(row.get("JobDescription", ""))
            return "SHORT_JD" in reasoning or len(jd.strip().split()) < 60

        review_df_out.insert(2, "Short JD Flag",
            review_df_out.apply(
                lambda r: "⚠️ SHORT JD — please review manually" if _is_short_jd_row(r) else "",
                axis=1
            ))

        review_df_out.to_excel(   writer, sheet_name="👁 Review Required", index=False)

        noviable_display.to_excel(writer, sheet_name="❌ Not Viable",       index=False)
        exclusions_df.to_excel(   writer, sheet_name="🚫 Exclusions",       index=False)
        _write_summary(writer, detail_df, viable_df, review_df, noviable_df, exclusions_df)

    _apply_formatting(output_path)

    print(f"\n✅ Output saved → {output_path}")
    print(f"   Viable leads  : {len(viable_df)}")
    print(f"   Review needed : {len(review_df)}")
    print(f"   Not viable    : {len(noviable_df)}")
    print(f"   Hard excluded : {len(exclusions_df)}")


def _write_summary(writer, detail_df, viable_df, review_df, noviable_df, exclusions_df):
    rows = []

    def add(label, val):   rows.append({"Metric": label, "Value": val})
    def blank():           rows.append({"Metric": "", "Value": ""})
    def section(label):
        blank()
        rows.append({"Metric": f"── {label} ──", "Value": ""})

    section("OVERALL COUNTS")
    add("Total JDs Processed",          len(detail_df) + len(exclusions_df))
    add("Hard Excluded (Stage 1)",       len(exclusions_df))
    add("Passed to AI Scoring",          len(detail_df))
    blank()
    add("✅ Viable Leads",               len(viable_df))
    add("👁 Review Required",            len(review_df))
    add("❌ Not Viable",                  len(noviable_df))

    section("AI ENRICHMENT")
    if "AI_Reasoning" in detail_df.columns:
        enriched = (detail_df["AI_Reasoning"].str.strip().ne("")).sum()
        failed   = detail_df["AI_Reasoning"].str.contains("failed", na=False).sum()
        add("JDs enriched by AI",   enriched)
        add("Enrichment failures",  failed)
    else:
        add("OpenAI enrichment", "Not run")

    section("VIABLE BY SERVICE LINE")
    sl_col = "AI_BestServiceLine" if "AI_BestServiceLine" in viable_df.columns \
             else "BestFitServiceLine"
    if len(viable_df):
        for sl, count in viable_df[sl_col].value_counts().items():
            add(f"  {sl}", count)
    else:
        add("  No viable leads", "")

    section("VIABLE BY CONFIDENCE")
    if "AI_Confidence" in viable_df.columns and len(viable_df):
        for conf, count in viable_df["AI_Confidence"].value_counts().items():
            add(f"  {conf}", count)

    section("AI SCORE — VIABLE")
    if "AI_ViabilityScore" in viable_df.columns and len(viable_df):
        scores = viable_df["AI_ViabilityScore"].apply(_ai_score_to_float)
        add("  Average", f"{scores.mean():.2f}")
        add("  Highest", f"{scores.max():.2f}")
        add("  Lowest",  f"{scores.min():.2f}")

    section("STAGE 1 EXCLUSIONS")
    if len(exclusions_df):
        for reason, count in exclusions_df["ExclusionReason"].value_counts().items():
            add(f"  {reason}", count)
    else:
        add("  None", "")

    pd.DataFrame(rows).to_excel(writer, sheet_name="📊 Summary", index=False)


def _apply_formatting(output_path: str):
    wb = load_workbook(output_path)

    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        ai_cols  = _get_col_indices(ws, AI_COLUMNS)
        out_cols = _get_col_indices(ws, OUTREACH_COLUMNS)

        _style_header(ws, ai_cols, out_cols)
        _autofit(ws)
        ws.freeze_panes = "A2"

        if sheet_name == "✅ Viable Leads":
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                for cell in row:
                    if cell.column in out_cols:
                        cell.fill = TEAL_FILL
                    elif cell.column in ai_cols:
                        cell.fill = PURPLE_FILL
                    else:
                        cell.fill = GREEN_FILL

        elif sheet_name == "👁 Review Required":
            # Find Short JD Flag column index
            short_jd_col_idx = None
            for cell in ws[1]:
                if str(cell.value) == "Short JD Flag":
                    short_jd_col_idx = cell.column
                    break

            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                is_short = (
                    short_jd_col_idx is not None and
                    str(row[short_jd_col_idx - 1].value).startswith("⚠️")
                )
                for cell in row:
                    if cell.column in out_cols:
                        cell.fill = TEAL_FILL
                    elif cell.column in ai_cols:
                        cell.fill = PURPLE_FILL
                    elif is_short:
                        # Orange highlight for short JD rows — needs human attention
                        cell.fill = PatternFill("solid", fgColor="FFD966")
                    else:
                        cell.fill = AMBER_FILL

        elif sheet_name == "❌ Not Viable":
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                for cell in row:
                    if cell.column in ai_cols:
                        cell.fill = PURPLE_FILL
                    else:
                        cell.fill = GREY_FILL

        elif sheet_name == "🚫 Exclusions":
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                for cell in row:
                    cell.fill = RED_FILL

        elif sheet_name == "📊 Summary":
            for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
                metric = str(row[0].value or "")
                if metric.startswith("──"):
                    for cell in row:
                        cell.fill = BLUE_FILL
                        cell.font = Font(bold=True)

    wb.save(output_path)
    logger.info("Formatting applied.")
