# sorted_docs_scrape

Automation utilities for collecting documents from the Sorted customer portal and
packaging the results into a JSON knowledge file consumed by the downstream
`JSM_OpenAI` agent to supply guides and reference material.

The project is currently in an early scaffolding phase; the repository holds a
single Python entry point (`scrape_sorted_docs.py`) that will evolve into the
command-line tool responsible for logging into Sorted, enumerating available
documents (such as invoices or statements), downloading the files locally, and
assembling a structured JSON export for `JSM_OpenAI`.

## Goals
- Provide a repeatable way to export all documents from a Sorted account.
- Allow basic filtering (date range, document type) before download.
- Preserve local copies using predictable filenames for easier personal archiving.
- Generate a consolidated JSON payload with document metadata and file paths that
  `JSM_OpenAI` can ingest to build guidance for the AI agent.
- Offer hooks for scheduling (e.g. cron) once the scraper logic is in place.

## Getting Started
1. Ensure Python 3.10+ is installed.
2. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```
3. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
4. Populate any required credentials (likely via environment variables or a
   `.env` file) before running the script.

At the moment the `scrape_sorted_docs.py` file serves as a placeholder; future
iterations will introduce the scraping workflow, credential handling, download
logic, and JSON serialization for the `JSM_OpenAI` pipeline.

## JSON Output
- The scraper will write a `sorted_docs.json` file containing metadata for each
  downloaded document (title, type, date, source URL, local path).
- `JSM_OpenAI` reads this file to compile domain knowledge and guides for the AI
  assistant.
- The JSON schema will remain stable so that downstream agents can rely on the
  field names when enriching their context.

## Roadmap
- Define the data model for documents returned by the Sorted portal.
- Capture authentication flow (session cookies, MFA handling if present).
- Implement document discovery, download, and JSON export pipeline.
- Add unit tests around the parsing, serialization, and file-writing layers.
- Document configuration and provide sample `.env` template.

## Contributing
Issues and pull requests are welcome. Please open an issue outlining proposed
changes or plans for new functionality so the roadmap can be coordinated.
