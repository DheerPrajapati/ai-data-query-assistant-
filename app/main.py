from collections import OrderedDict
from pathlib import Path
from uuid import uuid4

import anthropic
from dotenv import load_dotenv

ROOT = Path(__file__).parent.parent
load_dotenv(ROOT / ".env")  # before importing assistant, which reads ANTHROPIC_MODEL

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .assistant import CannotAnswer, ask
from .database import Database, QueryError
from .ingest import IngestError, ingest

MAX_BYTES = 20 * 1024 * 1024
MAX_DATASETS = 10

app = FastAPI(title="AI Data Query Assistant")
datasets: OrderedDict[str, Database] = OrderedDict()  # in memory only; gone on restart


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/sample")
def sample():
    return FileResponse(ROOT / "sample_data" / "messy_flights.csv")


@app.post("/api/datasets")
def upload(file: UploadFile):
    data = file.file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Files can be up to 20 MB.")
    try:
        tables = ingest(file.filename or "", data)
    except IngestError as error:
        raise HTTPException(422, str(error)) from error
    dataset_id = uuid4().hex
    datasets[dataset_id] = Database(tables)
    while len(datasets) > MAX_DATASETS:
        datasets.popitem(last=False)
    return {
        "id": dataset_id,
        "tables": [
            {"name": t.name, "row_count": len(t.rows), "notes": t.notes, "columns": [vars(c) for c in t.columns]}
            for t in tables
        ],
    }


@app.post("/api/datasets/{dataset_id}/ask")
def ask_question(dataset_id: str, body: Question):
    db = datasets.get(dataset_id)
    if not db:
        raise HTTPException(404, "That dataset is no longer loaded. Upload the file again.")
    try:
        answer = ask(anthropic.Anthropic(), db, body.question)
    except CannotAnswer as error:
        raise HTTPException(422, f"This data can't answer that: {error}") from error
    except QueryError as error:
        raise HTTPException(422, f"No working query was found: {error}") from error
    except anthropic.APIStatusError as error:
        raise HTTPException(502, f"The LLM API returned an error ({error.status_code}).") from error
    except anthropic.APIConnectionError as error:
        raise HTTPException(502, "Could not reach the LLM API.") from error
    except (anthropic.AnthropicError, TypeError) as error:  # raised when no key is set
        raise HTTPException(503, "Set ANTHROPIC_API_KEY in the .env file, then restart.") from error
    return {
        "sql": answer.sql,
        "attempts": answer.attempts,
        "columns": answer.result.columns,
        "rows": answer.result.rows,
        "truncated": answer.result.truncated,
    }
