# Statement Studio

A local bank-statement analyser and reconciliation app built with React, TypeScript, FastAPI and SQLite. Import a CSV, map its columns, review questionable rows, and compare statement transactions with your own ledger.

## Features

- CSV import with configurable date, description, debit and credit mappings, plus explicit ISO, day-first or month-first dates.
- Validation preview with row-level errors and duplicate warnings. Invalid rows cannot be imported; duplicates are excluded unless explicitly selected and allowed.
- Monthly income, expenditure and net cash-flow summaries, a six-month chart, and recurring-payment suggestions.
- A manual ledger with add, edit and delete actions.
- Reconciliation suggestions based on account, exact amount, direction, date proximity and description similarity. Every match requires confirmation; matches can be undone.
- Searchable statement transactions, import history and batch removal.
- CSV reconciliation reports and a JSON data archive.
- A separate fictional demo workspace, isolated from personal records.
- Responsive navigation and INR formatting. Monetary values are stored as integer paise.

## Run locally

Use **Node.js 24.15 or newer** and **Python 3.12 or newer**. Tested with Node 24 and Python 3.12.

```bash
git clone https://github.com/NidhaySiddhan/Statement-Studio.git
cd Statement-Studio
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm ci
npm run build
npm start
```

On Windows, create the environment using `py -m venv .venv` and activate it with `.venv\Scripts\Activate.ps1` in PowerShell instead. After activation, use the same remaining commands.

Open **http://127.0.0.1:8000**. The Python server serves both the built interface and the API. Keep the terminal running; press Ctrl+C to stop it.

For development, run `npm start` in one terminal with the Python environment active, and `npm run dev` in another. Open **http://127.0.0.1:5174**; Vite proxies `/api` to the backend. API documentation is at http://127.0.0.1:8000/docs.

## Try the workflow

1. Click **Try demo** to explore fictional transactions without affecting personal records, or open **Import statement** in the personal workspace.
2. Choose **Use fictional sample CSV**, or select a CSV file. `samples/demo-statement.csv` provides another fictional example, deliberately including duplicate and invalid records.
3. Map the headers, choose the date format, and enter an account label. Use the same account label in the ledger when reconciling.
4. Validate and review the preview. Correct invalid source rows or leave them excluded. Identical legitimate transactions can be retained with the explicit duplicate override.
5. Import the selected rows. Add a corresponding transaction on the **Ledger** page.
6. Open **Reconcile**, choose **Find match**, and confirm an appropriate candidate. Export a CSV report or download a JSON archive from **Import history**.

The sample CSV contains historical dates; select its month in the overview to see those monthly totals. Demo mode uses dates relative to the current month.

## Import rules

Supported files are UTF-8 CSV, optionally with a BOM, with comma, semicolon or tab delimiters. Limits: 5 MB, 5,000 data records and 50 columns. Headers must be nonempty and unique. At least one debit/credit column is required; a single signed amount column must first be split into debit and credit columns.

Dates must match the selected format: `YYYY-MM-DD`, `DD/MM/YYYY`, or `MM/DD/YYYY`. Future dates are rejected. Each row must contain a description and exactly one positive debit or credit amount. Blank debit/credit cells are treated as zero. Indian and western comma grouping and the rupee symbol are accepted; negative values, more than two decimal places and scientific notation are rejected.

Duplicate detection compares account label, date, whitespace-normalized description, amount and direction. It is a warning heuristic: identical legitimate transactions may exist. Imports are revalidated server-side and use idempotency keys to avoid a repeated request importing twice.

## Reconciliation and interpretation

Candidates must have the same account label (case-insensitive), direction and amount, and be within three days. The ranking combines description similarity and date proximity. Scores are ranking aids, **not probabilities or evidence that two entries are the same**. Matching is one-to-one and manual. Unmatch an entry before editing or deleting it. Removing an import preserves the ledger and removes its links to that statement batch.

Net cash flow means imported credits minus imported debits for the selected month; it is not your bank's closing balance. Recurring-payment suggestions look for identical descriptions and amounts with a 20–40 day interval and can contain false positives.

## Data and scope

This is a single-user, local application. It has no bank connection, cloud account, PDF/OCR import, currency conversion or automatic categorisation. The default server binds to loopback; do not expose it publicly without adding authentication and deployment security.

Personal and fictional demo data are stored separately in `data/personal.sqlite` and `data/demo.sqlite`. The folder is excluded from Git. Original CSV files are not saved by the app, but normalized financial records remain in the local database. These databases are not encrypted. No analytics, external AI calls or bank credentials are used.

The JSON download is a readable data archive; automatic restore from JSON is not implemented. To make a restorable database backup, stop the server and copy the `data` directory. Restore it with the server stopped. `STATEMENT_DB_DIR` can select another storage directory. Never commit real bank statements, exports or database files.

## Tests

```bash
# Activate the Python environment and install dependencies first
npm test
npm run build
```

See [TESTING.md](TESTING.md) for tested workflows and limitations.

## Project structure

```text
backend/       FastAPI routes, validation and SQLite persistence
src/           React interface and responsive stylesheet
samples/       Fictional CSV input
tests/         Python tests and UI/API integration test
```

The project demonstrates CSV normalization, exact monetary arithmetic, database constraints, idempotent imports, human-confirmed reconciliation and integration testing.
