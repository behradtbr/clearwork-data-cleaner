# Clearwork

Clean spreadsheet data, audit changes, and automate office tasks with a local FastAPI workbench.

[Open the browser demo](https://behradtbr.github.io/clearwork-data-cleaner/) · [Demo source](demo/)

The local cleaner and template workflows work without a model. Optional Qwen drafting needs a separately configured endpoint.

[![Clearwork screenshot](demo/screenshots/clearwork-data-cleaner-desktop.png)](https://behradtbr.github.io/clearwork-data-cleaner/)

## Get the code

```bash
git clone https://github.com/behradtbr/clearwork-data-cleaner.git
cd clearwork-data-cleaner
```

## Run locally

Requires Python 3.11+ and `uv`. From this directory:

```bash
uv sync --frozen --group dev
uv run --frozen uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8080 --workers 1
```

Open **http://127.0.0.1:8080**. Select **Try example data**, open the column rules, enable the changes you want, and run cleaning. No model or cloud credentials are needed for cleaning and template workflows.

For the supplied example, enable name trimming/space collapsing, lowercase email, explicit Number conversion for balance, exact deduplication and empty-row removal. Six source rows become four exported rows; the `unknown` balance is kept and flagged, and account `00120` keeps its leading zeros. Download the CSV and JSON audit report. Original data is preserved.

The Automations screen imports structured records into a dataset, prepares email drafts using simple `{name}` placeholders, and exports timezone-aware calendar files. Email drafts require human review; calendar events are scheduled only when imported into a calendar. No mailbox/calendar provider is connected.

## Reproduce verification

```bash
uv run --frozen playwright install chromium
uv run --frozen pytest -q
uv run --frozen python -m evals.benchmark
node --check app/static/app.js
```

Alternatively run `scripts/verify.sh`. Browser tests launch an isolated local server with temporary storage at desktop and mobile widths. On Linux hosts without browser libraries, use `uv run --frozen playwright install --with-deps chromium` with the appropriate system permissions. Benchmark results are synthetic, machine-specific, and not a performance SLA.

## API example

Run against the local server (add an Authorization bearer header if configured):

```bash
curl -F 'file=@samples/contacts.csv' http://127.0.0.1:8080/api/datasets
curl -H 'Content-Type: application/json' --data-binary @samples/entry.json http://127.0.0.1:8080/api/entries
```

Use the returned dataset ID with `POST /api/datasets/{id}/runs` and `samples/recipe.json`. Retrieve `/api/runs/{run_id}/download` and `/api/runs/{run_id}/report`. Interactive API schema is at `/docs`. These are runnable examples of this product, not claims about prior client engagements.

## Configuration and storage

See `.env.example`. Variables must be exported in the shell; `.env` is not loaded automatically. `DATA_DIR` defaults to `./var` and stores sensitive originals, outputs, metadata and drafts. Keep that directory private and outside Git. Stop the service and copy the entire directory for a consistent backup; restore it as a unit. Remove it while stopped to erase all workspace data. There is no automatic retention policy. Disk usage grows with uploads/runs.

Use **one process, one worker**: processing admission and crash recovery are designed for one operator. Default host allowlist is `localhost,127.0.0.1`; configure `ALLOWED_HOSTS` explicitly for a different hostname. Set a strong `API_TOKEN` before any network exposure, use TLS via a trusted reverse proxy, and enter the token with **Set API token**. The browser keeps the token in tab session storage. This is not a multi-user authorization system.

Supported format: UTF-8 comma-delimited CSV (BOM accepted), unique nonempty headers. Default limits: 50 MiB upload, 1 million rows, 200 columns, 64 KiB per cell. Set `MAX_UPLOAD_MB` to change the byte limit. Larger or irregular inputs are rejected with actionable errors. First 20 rows are previewed. Processing is synchronous; overlapping expensive operations return 409. Do not set proxy timeouts below your measured workload duration.

Numeric conversion is explicit, locale-specific and conservative. It supports plain decimal numbers and grouped thousands, optional signs and $, € or £ symbols. Ambiguous decimal commas, scientific notation, percentages and dates are not guessed. Out-of-range values are kept and counted; invalid numbers can be kept, blanked or reject the run. Formula-like cells are escaped by default, including unsafe headers. This can change text exports; disable it only if your downstream workflow requires raw values. Cleaning reports distinguish transformed cells from export escaping.

## Optional Qwen drafting

Set `QWEN_BASE_URL` to a trusted local OpenAI-compatible `/v1` URL and `QWEN_MODEL=Qwen/Qwen3.6-27B`. `QWEN_API_KEY` is optional for an authenticated local endpoint. Draft requests include only the entered task and context, never uploaded datasets. A 60-second timeout, bounded output, provider errors and exact returned model identity are checked. There is no silent fallback to another model or cloud provider. Configuring an endpoint is not verification that it works.

Actual local BF16 Qwen weights were found, but vLLM/NF4 serving is not configured or tested. The Gemma Ollama artifact was identified; no subjective judge scores are claimed. See [model feasibility](docs/model-configuration.md). RAG, vector databases, graphs and autonomous agents are not relevant to these workflows.

## Deployment and evidence

See [status](docs/project-status.md), [architecture](docs/architecture.md), [security review](docs/security-review.md), and [deployment guide](docs/deployment-guide.md).
