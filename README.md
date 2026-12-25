# Lead Lens Agent

**The brain of Lead Lens, an AI agent that scores and qualifies sales leads from public job posts.**

It takes job posts from any public source, scores each role against the services a firm offers, decides
whether the company is a likely client, explains the verdict, and writes the outreach email.

**Start with [`lead-lens-web`](https://github.com/ishikasachdeva007/lead-lens-web)** for the story, the results
and a 60-second demo.

## How a post is decided

| Step | What happens | Where |
|---|---|---|
| **1. Exclusion list** | Companies you don't want to contact are taken out by name | `pipeline.py`, `utils.py` |
| **2. Match score** | Keywords (45%) and meaning (55%) show how close the role is to each service. With the AI step switched off, this score decides | `pipeline.py`, `semantic_engine.py`, `skill_extractor.py` |
| **3. Fixed rules** | Clear misfits are ruled out without using AI | `pre_filter.py` |
| **4. AI decision** | GPT-4o decides the rest with 17 written rules and 122 worked examples, and an email is drafted for every Viable lead | `openai_enricher.py`, `examples.json` |

## Why rules and examples

The judgement sits in two places a person can read: the 17 rules in `openai_enricher.py`, and the examples in
`examples.json`, each with the reason behind the decision. To change how the agent thinks, you edit a rule
or add an example, and it applies on the next run.

The rules here are a working set for a firm that offers outsourced finance and research support. A different
business would swap in its own.

## Run it

The full steps are in the [setup guide](https://github.com/ishikasachdeva007/lead-lens-web/blob/main/setup/README.md). In short:

1. Python 3.12, then `python -m venv venv` and `venv\Scripts\python.exe -m pip install -r requirements-pinned.txt`
2. Copy `.env.example` to `.env` and add an AI key (OpenAI or Azure OpenAI)
3. Copy `sample_data/excluded_companies.xlsx` into this folder, or add your own list with the same name
4. `venv\Scripts\python.exe check_setup.py`
5. `venv\Scripts\python.exe main.py --jobs sample_data\job_posts_small.xlsx`

On Mac or Linux, use `venv/bin/python` in place of `venv\Scripts\python.exe`, and `/` in place of `\`.

Any model can be plugged in through `.env`, and results will vary with the model.

*Designed and built by Ishika Sachdeva.*
