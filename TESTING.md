# Validation

## Automated checks

`npm test` runs 17 Python unit/API tests followed by one React DOM integration test against a real FastAPI server and a temporary SQLite database.

Coverage includes:

- Currency parsing, date formats, duplicate detection, invalid headers and column mappings.
- Preview without persistence, saved imports, database reopening and repeat-request idempotency.
- Atomic rejection of invalid selections and explicit duplicate overrides.
- Matching eligibility, one-to-one constraints and undoing a match.
- Ledger validation and preserving ledger entries when removing an import.
- Isolation between personal and demo data.
- CSV formula neutralisation, JSON export and local request restrictions.
- UI workflow: load fictional CSV, map columns, validate, import, add a ledger entry, confirm a match, switch demo mode and remove an import.

`npm run build` checks TypeScript and creates the production Vite bundle. The UI integration test requires local port 18764 to be free. It uses JSDOM, so it validates interactions and API integration, not browser rendering or mobile appearance. A full browser/device visual audit has not been performed.

## Manual checks when adapting the project

- Start the production server after building and open http://127.0.0.1:8000.
- Test navigation and tables at phone and desktop widths.
- Import a fictional CSV with your bank's header names and explicit date format.
- Review duplicate warnings and exported reports before using them for bookkeeping.
- Restart the server and confirm your records persist.

No real bank account or bank API was used for testing. CSV formats vary between banks; unsupported formats need preprocessing. This project does not claim exhaustive bank-format compatibility or accounting certification.
