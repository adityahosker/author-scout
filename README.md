# Author Scout

An author discovery and enrichment pipeline for multilingual
fiction content acquisition, with AI-assisted lead qualification
and personalised outreach planned.

![Python](https://img.shields.io/badge/Python-3.12-blue)
![Status](https://img.shields.io/badge/Status-In%20Development-orange)
![Markets](https://img.shields.io/badge/Markets-3-green)

## Overview

Discovering fiction authors across international markets requires
research across multiple sources, identity verification, metadata
collection and manual qualification.

Author Scout aims to streamline this workflow through a reproducible
data pipeline, evidence-based AI scoring and human-reviewed outreach.

The current implementation focuses on three target markets.

| Market | Target language |
|--------|-----------------|
| France | French |
| Germany | German |
| Mexico | Spanish (Mexico) |

This is an independent proof-of-work project inspired by creator
acquisition challenges in audio storytelling and user-generated
content platforms.

## Current capabilities

- Automated author discovery using Wikidata SPARQL.
- Configuration-driven market and language selection.
- Open Library author and book metadata enrichment.
- Cross-source identity verification.
- Ambiguous identity detection.
- Reader engagement metadata extraction.
- API response caching.
- Retry handling and request throttling.
- Checkpoint-based recovery.
- Structured JSON datasets.
- Source URL preservation.

## Architecture

```mermaid
flowchart TD
    A[Configuration] --> B[Pipeline]
    B --> C[Wikidata Discovery]
    C --> D[Author Records]
    D --> E[Open Library Enrichment]
    E --> F[Identity Verification]
    F --> G[Book and Engagement Metadata]
    G --> H[Enriched Dataset]

    B --> I[API Cache]
    E --> J[Enrichment Checkpoints]

    H -.-> K[Lead Qualification]
    K -.-> L[AI Scoring]
    L -.-> M[Multilingual Outreach]
    M -.-> N[Human Review Dashboard]
```

Dashed connections represent planned functionality.

## Measured results

### Author discovery

| Metric | France | Germany | Mexico | Total |
|--------|-------:|--------:|-------:|------:|
| Discovered candidates | 50 | 50 | 50 | 150 |
| Direct writing-language evidence | 50 | 32 | 4 | 86 |
| Language verification required | 0 | 18 | 46 | 64 |
| Open Library identifiers | 15 | 21 | 14 | 50 |

- 150 unique Wikidata identifiers.
- Zero repeated Wikidata identifiers in the discovery snapshot.
- 57.33% direct writing-language evidence coverage.
- 33.33% Open Library identifier coverage.

These are discovery candidates. Commercial suitability and
willingness to collaborate have not been established.

### Enrichment pilot

A controlled sample of six authors was selected, including one
linked and one unlinked author from each market.

| Identity classification | Count |
|-------------------------|------:|
| Cross-verified | 3 |
| Ambiguous | 2 |
| Unmatched | 1 |

The sample is deliberately selected and is too small to estimate
overall identity-matching accuracy.

### Pipeline performance

| Metric | Result |
|--------|-------:|
| Initial enrichment pilot network lookups | 12 |
| Cached pilot network lookups | 0 |
| Cached pilot response hits | 12 |
| Integrated pipeline records preserved | 150 |
| Completed checkpoints reused | 6 |

The cached enrichment rerun eliminated external network lookups
for the tested requests.

Execution times vary with local hardware, network conditions
and cache state.

## Engineering challenges

### 1. Incomplete metadata

The initial discovery query required an explicit writing-language
statement.

An exploratory analysis of 1,671 market-candidate records found
that 88.03% lacked a dedicated writing-language statement.

The discovery pipeline was redesigned to distinguish direct
writing-language evidence from general language knowledge.

This expanded candidate discovery while retaining an explicit
verification requirement.

### 2. Author identity ambiguity

Author name searches can return multiple catalogue records
with identical or similar names.

The enrichment module uses cross-source identifiers to verify
identity and prevents ambiguous matches from being assigned
unverified book or engagement information.

### 3. Query timeouts

An expanded SPARQL query covering multiple occupations and
markets exceeded the public endpoint's execution limit.

The investigation was completed using smaller country-specific
queries.

### 4. Repeated API requests

The pipeline uses query-specific caching and author-level
checkpoints to avoid unnecessary requests and repeated processing.

Detailed findings are available in
[Discovery Experiments](docs/discovery_experiments.md).

## Technology stack

| Component | Technology |
|-----------|------------|
| Programming language | Python 3.12 |
| Knowledge graph | Wikidata |
| Query language | SPARQL |
| Bibliographic data | Open Library |
| HTTP communication | Requests |
| Configuration | YAML |
| Environment management | python-dotenv |
| Local storage | JSON |
| Version control | Git |

## Project structure

| Path | Responsibility |
|------|----------------|
| `src/pipeline.py` | Pipeline orchestration |
| `src/wikidata.py` | Author discovery |
| `src/openlibrary.py` | Author enrichment |
| `src/queries/` | SPARQL queries |
| `experiments/` | API exploration |
| `docs/` | Experimental findings |
| `config.yaml` | Central configuration |
| `.env.example` | Environment variable template |
| `requirements.txt` | Python dependencies |

## Installation

### Prerequisites

- Python 3.12
- Git
- Internet connection

### 1. Clone the repository

```powershell
git clone https://github.com/adityahosker/author-scout.git
Set-Location author-scout
```

### 2. Create a virtual environment

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
python -m pip install -r requirements.txt
```

### 4. Configure environment variables

```powershell
Copy-Item .env.example .env
```

Set a developer contact email in `.env` for API identification.

```env
API_CONTACT_EMAIL=your_email@example.com
OPENAI_API_KEY=
```

The current discovery and enrichment stages do not require
an LLM API key.

### 5. Run the pipeline

```powershell
python src/pipeline.py
```

## Configuration

The pipeline is controlled through `config.yaml`.

```yaml
discovery:
  authors_per_market: 50
  novelist_id: "Q6625963"
  human_id: "Q5"

enrichment:
  per_market: 2

cache:
  enabled: true
  expiry_hours: 24
```

The default configuration performs controlled enrichment for
two candidates per market.

Use the public APIs responsibly and follow their usage policies.
Bulk metadata requirements should use permitted data dumps or
an appropriate authorised service.

## Generated datasets

| File | Description |
|------|-------------|
| `data/processed/discovered_authors.json` | Discovery records |
| `data/processed/authors_enriched.json` | Combined dataset |
| `data/processed/authors_partial.json` | Incomplete enrichment run, when applicable |
| `data/cache/` | Cached responses and checkpoints |

Generated datasets are excluded from version control.

## Planned AI evaluation

The planned evaluation will compare:

1. A simple numerical ranking baseline.
2. A weighted rule-based scoring model.
3. An evidence-grounded LLM scoring model.
4. Template-based and AI-generated outreach drafts.

The evaluation will use approximately 50 manually labelled
authors, with separate development and held-out evaluation data.

Planned metrics include:

- Precision@10 with uncertainty estimates.
- Unsupported factual claims.
- Language and tone accuracy.
- Human editing requirements.
- Cost per qualified lead.
- Time per qualified lead.

AI evaluation has not yet been conducted.

## Privacy and responsible use

- Collect only necessary public professional metadata.
- Preserve source links for verification.
- Keep API credentials out of version control.
- Exclude generated author datasets from the public repository.
- Flag uncertain identity matches for human review.
- Require human approval for future outreach drafts.
- Do not send automated outreach messages.
- Use synthetic records for public demonstrations.
- Review applicable privacy and marketing requirements before
  any real-world outreach.

## Limitations

- Public metadata coverage varies between markets.
- Citizenship does not establish current residence.
- General language knowledge does not establish writing language.
- Missing death dates do not establish that an author is alive.
- Catalogue work counts may include contributions and duplicate
  catalogue entries.
- Reader engagement metrics do not represent book sales or
  total audience size.
- Enrichment has been tested on a six-author pilot.
- No outreach, reply or conversion rates have been measured.

## Roadmap

- [x] Python project setup
- [x] Wikidata discovery experiments
- [x] Automated multilingual author discovery
- [x] Open Library enrichment pilot
- [x] Identity verification
- [x] API caching and checkpoint recovery
- [ ] Data cleaning and entity deduplication
- [ ] SQLite lead database
- [ ] Baseline scoring
- [ ] AI-powered author qualification
- [ ] Multilingual outreach generation
- [ ] Human approval workflow
- [ ] Streamlit dashboard
- [ ] Deployment
- [ ] AI evaluation and business impact analysis
- [ ] Discord FAQ assistant (optional)

## Data sources

- [Wikidata](https://www.wikidata.org/)
- [Wikidata Query Service](https://query.wikidata.org/)
- [Open Library](https://openlibrary.org/)
- [Open Library API Documentation](https://openlibrary.org/developers/api)

## Author

**Aditya Hoskeri**

B.Tech — Artificial Intelligence and Machine Learning  
University Visvesvaraya College of Engineering, Bengaluru

Independent portfolio project exploring AI-assisted growth
operations and international creator acquisition.