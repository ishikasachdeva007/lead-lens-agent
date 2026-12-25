r"""
check_ai_connection.py — run this BEFORE a paid pipeline run.

Sends ONE tiny request to the AI configured in .env (Azure OpenAI, or a standard
OpenAI key) and reports whether it worked. Costs a fraction of a cent.

    venv\Scripts\python.exe check_ai_connection.py
"""
import os, sys, time
os.chdir(os.path.dirname(os.path.abspath(__file__)))
from dotenv import load_dotenv
load_dotenv(".env")

azure = bool(os.getenv("AZURE_OPENAI_API_KEY"))
plain = bool(os.getenv("OPENAI_API_KEY"))
if not azure and not plain:
    sys.exit("FAILED: no AI key in .env. Fill in the Azure block or OPENAI_API_KEY (see .env.example).")

try:
    if azure:
        from openai import AzureOpenAI
        missing = [k for k in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT_NAME", "AZURE_OPENAI_API_VERSION") if not os.getenv(k)]
        if missing: sys.exit(f"FAILED: missing in .env: {missing}")
        client = AzureOpenAI(api_key=os.getenv("AZURE_OPENAI_API_KEY"),
                             azure_endpoint=os.getenv("AZURE_OPENAI_ENDPOINT"),
                             api_version=os.getenv("AZURE_OPENAI_API_VERSION"))
        model, provider = os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME"), "Azure OpenAI"
    else:
        from openai import OpenAI
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
        model, provider = os.getenv("OPENAI_MODEL") or "gpt-4o", "OpenAI"
    t = time.time()
    r = client.chat.completions.create(model=model, max_tokens=5, temperature=0,
                                       messages=[{"role": "user", "content": "Reply with the word OK."}])
    print(f"OK: {provider} answered in {time.time()-t:.1f}s using model '{model}'. Reply: {r.choices[0].message.content.strip()!r}")
    print("You can start a pipeline run.")
except Exception as e:
    print(f"FAILED: {provider if 'provider' in dir() else 'AI'} did not answer.\n{type(e).__name__}: {e}")
    print("Check the key, model / deployment name and endpoint in .env. Nothing was charged for a failed call.")
    sys.exit(1)
