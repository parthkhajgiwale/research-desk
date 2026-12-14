# Research Desk

A local, multi-agent web research app with **verified citations** and a **fact-check mode** that is allowed to say *"Not enough evidence"*.

It searches the web, crawls pages politely, extracts evidence with a small local model, and then checks every claim against the page it came from using plain code. The brief it writes can't cite a sentence the page never contained.

Built with **Django**, **Agno** and **Ollama** (`qwen2.5:1.5b` by default). No database, no API keys, everything runs on your machine.

![Home screen](docs/home.png)

---

## Table of contents

- [Why this exists](#why-this-exists)
- [Features](#features)
- [Screenshots](#screenshots)
- [How it works](#how-it-works)
- [Project structure](#project-structure)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Usage](#usage)
- [Design decisions](#design-decisions)
- [Limitations](#limitations)
- [Troubleshooting](#troubleshooting)
- [Roadmap](#roadmap)

---

## Why this exists

Small local models follow formats well but can't be trusted to report what a page says. Ask a 1.5B model to summarise a web page and it may invent a number, merge two sources, or cite a page that never said the thing.

Research Desk is built around one rule: **the model is never the authority on what a page says. Code is.** The model gets narrow jobs with strict output formats, and everything it returns is checked.

---

## Features

- **Research mode:** turns a question into search queries, reads multiple pages, and writes a short brief where every sentence ends with a clickable `[n]` citation.
- **Fact-check mode:** paste a claim and get a verdict (*Supported*, *Contradicted*, *Mixed or disputed*, or *Not enough evidence*) with the evidence quotes behind it.
- **Verified claims only:** the model picks passage numbers, code supplies the quote, and a verifier checks that the claim's numbers and key terms appear in it.
- **Sentence-level citation check:** every sentence of the brief is re-checked. Sentences with no valid citation, or with a number the cited source doesn't contain, are dropped.
- **Visible rejections:** claims the verifier rejected, and sentences the citation check dropped, are listed with the reason.
- **Source credibility rubric:** a deterministic 0 to 100 score per domain, with the reason shown on hover.
- **Live pipeline view:** the progress rail updates as each stage runs, streamed over Server-Sent Events.
- **Graphs from verified data:** source credibility, data points over time, and evidence for and against. Ask "show that as a bar chart" to reuse the previous result.
- **Fallbacks everywhere:** if Ollama is down, the pipeline still returns something and tells you what it did.
- **Polite crawler:** obeys `robots.txt`, rate-limits per host, caps page size, and only fetches public hosts.

---

## Screenshots

### Research mode: a cited brief

Every sentence carries a `[n]` marker. The progress rail on the left shows each stage, including the verifier's tally and a note when the model's draft failed the citation check and the template brief was used.

![Research brief with progress rail](docs/research-brief.png)

### Verified claims and the execution log

Each claim is shown with the exact quote from the page. The log records every search, page read and check. Collapsed panels list data points, claims that failed the checks, sentences removed from the answer, and the searches used.

![Verified claims and log](docs/claims-and-log.png)

### Sources with credibility scores

Each source shows its domain, score, the reason for that score, and how many claims were verified or rejected from it.

![Sources panel](docs/sources.png)

### Fact-check mode: abstaining on weak evidence

For the claim *"Closing background apps on a smartphone saves battery"*, the system found one contradicting domain (at half weight, because the passage had no explicit negation) and returned **Not enough evidence**. That is the design working as intended.

![Fact-check result](docs/factcheck-result.png)

---

## How it works

Three components are LLM agents (built with Agno). Everything else is plain Python.

| Stage | Type | What it does |
|---|---|---|
| Router | code | Chooses research, fact-check, or "chart the previous result" |
| Planner | **model** | Writes search queries (fact-check mode uses fixed templates) |
| Searchers | code | Parallel DuckDuckGo searches, Wikipedia fallback |
| Crawler | code | Polite, parallel page fetching and text extraction |
| Extractor | **model** | Picks evidence from numbered passages |
| Verifier | code | Checks quote, numbers and key terms for every claim |
| Source scorer | code | Credibility rubric and cross-domain corroboration |
| Judge | code | Fact-check verdict from weighted evidence |
| Writer | **model** | Drafts the brief from verified facts only |
| Citation check | code | Re-verifies every sentence of the draft |
| Chart | code | Builds graphs from verified data |

### The key trick

The Extractor never writes quotes. It sees numbered passages and replies with lines like:

```
FACT S3 | Large data centers consume over 3,000 MW of electricity
DATA S5 | Global capacity in 2023 | 420 | GW
```

`S3` is a passage number. The quote shown to the reader is the actual sentence from the fetched page, supplied by code. If the model points at a passage that doesn't exist, the claim is rejected.

### The verifier

A claim passes only if:

1. the quote is found on the fetched page,
2. every number in the claim appears in the quote, and
3. at least 60% of the claim's key terms (compared by 5-letter stems) appear in the quote.

### Fact-check judging

- Stance is the model's label **plus** code checks: off-topic passages become *neutral*, and a "supports" label is downgraded if the passage contains negating language.
- A contradiction with no explicit negation counts at half weight.
- **One vote per domain**, weighted by source score.
- A verdict needs **two independent domains** with a clear stance; otherwise the answer is *Not enough evidence*.

### Source credibility rubric

| Source type | Score |
|---|---|
| Government (`.gov`, `.mil`) | 90 |
| Academic (`.edu`, `.ac.`) and intergovernmental (`.int`) | 85 |
| Established publisher or institution (from a fixed list) | 80 |
| Wikipedia | 60 |
| Other `.org` | 55 |
| Unknown site | 45 |
| Self-publishing platform (Medium, Substack, etc.) | 25 |

Plain HTTP loses 5 points. This is a transparent heuristic about *what kind of site it is*, not a measure of whether a page is correct.

---

## Project structure

```
research_desk/
├── manage.py
├── requirements.txt
├── README.md
├── docs/                     screenshots used in this README
├── config/
│   ├── settings.py
│   └── urls.py
└── desk/
    ├── sources.py            search and polite crawling
    ├── analysis.py           verification, scoring, stance, judge, brief check
    ├── charts.py             chart specs built from verified data
    ├── engine.py             agents, routing and the streaming pipeline
    ├── views.py              page and Server-Sent Events endpoint
    ├── urls.py
    ├── templates/desk/index.html
    └── static/desk/          style.css, app.js
```

---

## Getting started

### Requirements

- Python 3.10 or newer
- [Ollama](https://ollama.com) installed and running

### Install

```bash
git clone https://github.com/parthkhajgiwale/research-desk.git
cd research-desk

python -m venv venv
venv\Scripts\activate          # macOS/Linux: source venv/bin/activate

pip install -r requirements.txt
ollama pull qwen2.5:1.5b
```

### Run

```bash
python manage.py runserver
```

Open <http://127.0.0.1:8000>. Stop the server with `Ctrl+C`.

A question typically takes **30 to 90 seconds** with a small local model, and the progress rail shows where the time goes.

Next time, activate the virtual environment and run `python manage.py runserver` again.

---

## Configuration

Set these environment variables **before** starting the server.

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_MODEL` | `qwen2.5:1.5b` | Which Ollama model the agents use |
| `MAX_SOURCES` | `6` | Maximum pages read per question |

Example with a larger model, which extracts noticeably better:

```bash
ollama pull qwen2.5:7b
set OLLAMA_MODEL=qwen2.5:7b        # macOS/Linux: export OLLAMA_MODEL=qwen2.5:7b
python manage.py runserver
```

---

## Usage

**Research mode.** Ask a question, for example:

- *What are the main causes of the decline in honeybee populations?*
- *How much electricity do data centres use, and how is AI changing that?*
- *How has global solar power capacity grown over the last decade? Show a graph*

You get a cited brief, a sources table, verified claims with their quotes, and the rejected claims with reasons.

**Fact-check mode.** Switch to *Fact-check* and paste a claim, for example:

- *Cracking your knuckles causes arthritis*
- *Humans only use 10 percent of their brains*
- *Lightning never strikes the same place twice*

You get a verdict card, evidence grouped by stance with quotes, and an evidence graph. *Not enough evidence* is a legitimate result.

**Charts.** After a result, ask for a graph in plain language: *"Show the source credibility graph"* or *"Show that as a bar chart"*. This reuses the previous result and does no new research.

---

## Design decisions

- **Agents only where a model is needed.** Searching, crawling, verifying, scoring and charting are plain code, because small models are unreliable at driving tools.
- **Constrain the output format, not just the prompt.** Pointing at passage numbers removes a whole class of fabricated quotes.
- **Cheap deterministic checks.** Number matching plus stem-overlap coverage is crude, but it works as a tripwire for invented numbers and off-topic claims.
- **Visible fallbacks.** Fixed queries, extractive claims, the template brief and Wikipedia additions are all announced in the interface.
- **Abstaining is a feature.** A fact-checker that always answers will sometimes lie.

### Crawler safety

- Obeys `robots.txt` (a 401 or 403 on it means *disallow all*)
- Waits at least 1 second between requests to the same host
- Caps pages at 1.5 MB and extracted text at 60,000 characters
- HTML only; skips social and video sites
- Follows redirects manually and re-checks every hop
- Resolves hostnames and refuses non-public IP addresses (SSRF guard)

---

## Limitations

- **Faithful is not the same as relevant.** The verifier guarantees a claim matches its page, not that it best answers the question. Small models can produce true-but-thin briefs.
- **Data charts depend on the model.** `DATA` lines are hard for a 1.5B model, and the extractive fallback never produces them. A 7B model charts much more often.
- **Stance detection is shallow.** Negation words and term overlap miss sarcasm, hedging and subtle contradictions.
- **The credibility rubric is a heuristic.** It can't catch a wrong claim on a good domain or a right one on a small site.
- **Memory is in-process.** Results reset when the server restarts, and only chart requests reuse the previous result.
- **Local use only.** `SECRET_KEY` is a development value and `DEBUG` is on. Add authentication, rate limiting and a proper secret before hosting this publicly.

---

## Troubleshooting

| Problem | What to do |
|---|---|
| "The searches returned nothing" | You may be offline, or DuckDuckGo is rate-limiting. Wait a minute and retry. |
| Every page shows as skipped | Many sites block crawlers or sit behind paywalls. Rephrase so Wikipedia, government or academic pages come up. |
| `ModuleNotFoundError` | A package is missing in the Python you launched with. Activate the venv and run `pip install -r requirements.txt`. |
| "Connection lost" or a stream error | Check that Ollama is running. If it is, copy the traceback from the terminal running `runserver`. |
| Mostly "Not enough evidence" | Expected with a small model; the fact-checker abstains on weak evidence. Try a 7B model. |

---

## Roadmap

- [ ] Evaluation harness: a golden list of questions with known surviving facts, to measure verifier changes
- [ ] arXiv and OpenAlex sources for literature-review use cases
- [ ] Relevance scoring so verified claims are also ranked by how well they answer the question
- [ ] Persistent history across restarts

---

## Write-up

A detailed walkthrough of the design and the real runs behind these screenshots is in the accompanying blog post: **[Building a Research Desk That Can't Cite What a Page Never Said](https://medium.com/@parth.khajgiwale/building-a-research-desk-that-cant-cite-what-a-page-never-said-e580c27cd306)**.
