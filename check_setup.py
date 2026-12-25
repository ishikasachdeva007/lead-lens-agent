r"""
check_setup.py — free check that a computer is set up correctly. No AI calls, no cost.

Run it from the LAND AGENT folder before the first pipeline run on any computer:

    venv\Scripts\python.exe check_setup.py

It uses the agent's own code, so "ALL CHECKS PASSED" means every part the agent
needs is in place. Two parts of the agent fall back silently
if something is missing (name matching without rapidfuzz, and meaning-matching
without the all-MiniLM-L6-v2 model): the app still runs, but exclusions or match
scores become less reliable. This
script catches both.
"""
import os, sys, json, shutil, importlib, importlib.metadata as md

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE); sys.path.insert(0, HERE)
problems, warnings = [], []
def ok(msg): print("  OK    " + msg)
def bad(msg): problems.append(msg); print("  FAIL  " + msg)
def warn(msg): warnings.append(msg); print("  WARN  " + msg)

print("\n1. Python and tools")
v = sys.version_info
ok(f"Python {v.major}.{v.minor}.{v.micro}") if (v.major, v.minor) == (3, 12) else warn(f"Python {v.major}.{v.minor} (tested on 3.12)")
if not sys.prefix.lower().startswith(os.path.join(HERE, "venv").lower()):
    warn("not running from this folder's venv: use venv\\Scripts\\python.exe check_setup.py (Mac/Linux: venv/bin/python check_setup.py)")
pinned = {}
for line in open("requirements-pinned.txt", encoding="utf-8"):
    line = line.split("#")[0].strip()
    if "==" in line: n, ver = line.split("=="); pinned[n.strip()] = ver.strip()
for name, ver in pinned.items():
    try:
        have = md.version(name)
        ok(f"{name} {have}") if have == ver else warn(f"{name} {have} installed, {ver} tested")
    except md.PackageNotFoundError:
        bad(f"{name} is not installed: run  venv\\Scripts\\python.exe -m pip install -r requirements-pinned.txt")
ok("Node.js found (needed for the website)") if shutil.which("node") else warn("Node.js not found on PATH (needed for the website)")

print("\n2. Accuracy-critical parts of the agent")
try:
    import utils
    ok("company-name matching uses rapidfuzz") if utils._USE_RAPIDFUZZ else bad("rapidfuzz not working: name matching would silently use a cruder method")
except Exception as e:
    bad(f"utils.py failed to load: {e}")
try:
    import pre_filter
    ok("pre-filter loaded with fuzzy matching") if pre_filter._FUZZY_AVAILABLE else bad("pre_filter: rapidfuzz not available")
except Exception as e:
    bad(f"pre_filter.py failed to load: {e}")
print("  ...   loading the all-MiniLM-L6-v2 meaning-matching model (downloads ~80 MB the first time)")
try:
    import semantic_engine
    if semantic_engine._check_semantic_available():
        import numpy as np
        a, b, c = semantic_engine.embed(["I build financial valuation models",
                                         "I create DCF models for investment deals",
                                         "I negotiate tenant lease agreements"])
        close, far = semantic_engine.cosine_sim(a, b), semantic_engine.cosine_sim(a, c)
        ok(f"meaning-matching model works (similar={close:.2f}, unrelated={far:.2f})") if close > far else bad("meaning-matching model gives wrong similarities")
    else:
        bad("meaning-matching model could not load: every job would get a neutral 0.50 score. "
            "Usually a download blocked by the network (see setup/TROUBLESHOOTING.md)")
except Exception as e:
    bad(f"semantic_engine failed: {e}")

print("\n3. Files the agent needs in this folder")
import config
for f in (config.KEYWORDS_FILE, config.SERVICE_OFFERINGS_FILE, config.EXCLUDED_COMPANIES_FILE, "examples.json"):
    ok(f) if os.path.exists(f) else bad(f"{f} is missing" + (" (add your company's exclusion list; an example is in sample_data/)" if "excluded" in f else ""))
try:
    from data_loader import load_excluded_companies, load_keywords, load_service_offerings
    n = len(load_excluded_companies(config.EXCLUDED_COMPANIES_FILE)); ok(f"exclusion list readable: {n} companies")
    load_keywords(config.KEYWORDS_FILE); ok("service line keywords readable")
    load_service_offerings(config.SERVICE_OFFERINGS_FILE, getattr(config, "PSS_DESCRIPTION", "")); ok("service offerings readable")
except Exception as e:
    bad(f"a reference file could not be read: {e}")
try:
    ex = json.load(open("examples.json", encoding="utf-8"))
    total = sum(len(v) for v in ex.values())
    ok(f"examples.json valid: {total} examples (cap 150)") if total <= 150 else warn(f"examples.json has {total} examples, above the cap of 150")
except Exception as e:
    bad(f"examples.json is not valid: {e}")

print("\n4. Keys (.env) — not tested here; run check_ai_connection.py for that")
from dotenv import load_dotenv
if not os.path.exists(".env"):
    bad(".env missing: copy .env.example to .env and fill it in")
else:
    load_dotenv(".env")
    if os.getenv("AZURE_OPENAI_API_KEY"): ok("AI: Azure OpenAI key present")
    elif os.getenv("OPENAI_API_KEY"): ok(f"AI: OpenAI key present (model {os.getenv('OPENAI_MODEL') or 'gpt-4o'})")
    else: bad("no AI key in .env (Azure block or OPENAI_API_KEY)")
    if all(os.getenv(k) for k in ("GRAPH_TENANT_ID", "GRAPH_CLIENT_ID", "GRAPH_CLIENT_SECRET", "SENDER_EMAIL")): ok("Outlook (Graph) keys present")
    else: warn("Outlook (Graph) keys not set: everything works except creating Outlook drafts")
    if os.getenv("COMPANY_NAME"): ok("COMPANY_NAME set (used in the AI instructions and email drafts)")
    else: warn("COMPANY_NAME not set: the AI instructions and emails will say \"Company XYZ\"")
    if not os.getenv("SENDER_NAME"): warn("SENDER_NAME not set: email drafts will be signed \"[Your Name]\"")

print("\n5. Folder layout")
web = os.path.abspath(os.path.join(HERE, "..", "GitHub", "lead-lens", "backend", "main_api.py"))
if os.path.exists(web): ok(f"lead-lens found at {os.path.dirname(os.path.dirname(web))}")
elif os.getenv("LAND_AGENT_PATH"): ok("LAND_AGENT_PATH is set, so the web app can find this folder")
else: warn("lead-lens not found at ..\\GitHub\\lead-lens; if it is elsewhere, set LAND_AGENT_PATH to this folder")

print("\n" + ("ALL CHECKS PASSED" if not problems else f"{len(problems)} PROBLEM(S) — fix before running the pipeline"))
if warnings: print(f"{len(warnings)} warning(s) — the app runs, but read them")
sys.exit(1 if problems else 0)
