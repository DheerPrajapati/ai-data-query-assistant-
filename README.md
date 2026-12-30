# AI Data Query Assistant

Upload a messy dataset, ask a question in plain English, and get a live answer along with the SQL that produced it.

## Run it on Windows

Double-click `start.bat`. Or, in PowerShell:

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env      # then open .env and add your Anthropic API key
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 and click **Try the sample flights file**.

- Tests (no API key needed): `.venv\Scripts\python -m pytest`
- Accuracy check (about 10 API calls): `.venv\Scripts\python evaluate.py`

## How it works

1. **Ingest** (`app/ingest.py`): reads CSV, TSV, Excel and JSON as raw text. It detects the delimiter, skips title lines, finds the header and cleans column names.
2. **Infer types** (`app/ingest.py`): a column becomes a number, date or true/false when at least 90% of its values fit. `$1,200.50`, `45 min` and `(300)` become numbers. Values that don't fit become empty, and the page reports them.
3. **Write SQL** (`app/assistant.py`): the LLM gets the question, the inferred schema and up to five sample values per column, not the full file. If a query fails, the error goes back to the LLM for a fix, up to three attempts.
4. **Run SQL** (`app/database.py`): each upload gets its own in-memory DuckDB database. Model-written SQL is untrusted, so only one SELECT is allowed, in a read-only transaction, with no file or network access, a 10-second limit and a 500-row cap.

## Limits

- It is built to run locally: there are no logins, and uploads disappear on restart.
- Files can be up to 20 MB.
- A "Total" row inside the data is treated as a normal row.
- If every date in a column could be month-first or day-first, it assumes month-first.
- SQL that runs can still be wrong, so the page always shows it.
