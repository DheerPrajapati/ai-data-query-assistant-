import io
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import assistant, main
from app.assistant import CannotAnswer, ask, describe_schema
from app.database import Database, QueryError
from app.ingest import IngestError, ingest

SAMPLE = Path(__file__).parent.parent / "sample_data" / "messy_flights.csv"


class FakeLLM:
    """Returns scripted replies and records what it was sent."""
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.replies.pop(0))])


def one(name, text):
    return ingest(name, text.encode() if isinstance(text, str) else text)[0]


def types(table):
    return {c.name: c.type for c in table.columns}


@pytest.fixture
def db():
    return Database(ingest(SAMPLE.name, SAMPLE.read_bytes()))


def test_messy_sample():
    table = ingest(SAMPLE.name, SAMPLE.read_bytes())[0]
    assert len(table.rows) == 300
    assert types(table) == {
        "flight_date": "DATE", "carrier": "VARCHAR", "flight": "BIGINT", "origin": "VARCHAR", "dest": "VARCHAR",
        "dep_delay": "BIGINT", "arr_delay": "BIGINT", "cancelled": "BOOLEAN", "avg_fare": "DOUBLE", "load": "BIGINT"}
    columns = {c.name: c for c in table.columns}
    assert (columns["dep_delay"].unit, columns["avg_fare"].unit) == ("min", "$")
    assert "see notes" in columns["arr_delay"].notes[0]


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_delimiters(delimiter):
    table = one("a.csv", "name,qty\nx,1\ny,2\n".replace(",", delimiter))
    assert types(table) == {"name": "VARCHAR", "qty": "BIGINT"}


def test_number_formats():
    table = one("a.csv", 'v;w\n"($1,200.50)";3\n$5;4\n-$7;5\n')
    assert [r[0] for r in table.rows] == ["-1200.50", "5", "-7"]


def test_leading_zeros_and_mixed_units_stay_text():
    assert types(one("a.csv", "zip,price\n02139,$5\n23220,€6\n")) == {"zip": "VARCHAR", "price": "VARCHAR"}


def test_day_first_dates_are_detected():
    table = one("a.csv", "d,x\n03/04/2026,1\n25/12/2026,2\n")
    assert table.rows[0][0] == "2026-04-03"


def test_no_header_and_duplicate_names():
    assert list(types(one("a.csv", "ATL,5\nRIC,6\n"))) == ["column_1", "column_2"]
    assert list(types(one("a.csv", "Name,name,\nx,y,z\n"))) == ["name", "name_2", "column_3"]


def test_excel_sheets_become_tables():
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer) as writer:
        pd.DataFrame({"City": ["RIC"], "When": [pd.Timestamp("2026-04-01")]}).to_excel(writer, sheet_name="Trips A", index=False)
        pd.DataFrame({"City": ["ATL"], "Pop": [5]}).to_excel(writer, sheet_name="Cities", index=False)
    tables = ingest("book.xlsx", buffer.getvalue())
    assert [t.name for t in tables] == ["trips_a", "cities"]
    assert types(tables[0]) == {"city": "VARCHAR", "when": "DATE"}
    assert Database(tables).query('SELECT "pop" FROM cities').rows == [(5,)]


def test_json_nested_and_lines():
    nested = one("a.json", json.dumps({"results": [{"id": 1, "user": {"name": "A"}}]}))
    assert types(nested) == {"id": "BIGINT", "user_name": "VARCHAR"}
    assert len(one("a.jsonl", '{"a": 1}\n{"a": 2}\n').rows) == 2


@pytest.mark.parametrize("name,data", [("a.pdf", b"x"), ("a.csv", b""), ("a.json", b"{bad"), ("a.xlsx", b"nope")])
def test_bad_files(name, data):
    with pytest.raises(IngestError):
        ingest(name, data)


@pytest.mark.parametrize("sql", [
    "DROP TABLE messy_flights",
    "DELETE FROM messy_flights",
    "SELECT 1; DROP TABLE messy_flights",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM read_text('/etc/passwd')",
    "COPY messy_flights TO 'out.csv'",
    "SET enable_external_access = true",
    "nonsense",
])
def test_unsafe_sql_is_blocked(db, sql):
    with pytest.raises(QueryError):
        db.query(sql)
    assert db.query("SELECT count(*) FROM messy_flights").rows == [(300,)]


def test_slow_query_times_out(db, monkeypatch):
    monkeypatch.setattr("app.database.TIMEOUT_SECONDS", 0.3)
    with pytest.raises(QueryError, match="longer"):
        db.query("SELECT sum(a.range * b.range) FROM range(10000000) a, range(1000000) b")
    assert db.query("SELECT 1").rows == [(1,)]


def test_results_are_capped(db):
    result = db.query("SELECT * FROM range(9999)")
    assert len(result.rows) == 500 and result.truncated


def test_failed_sql_is_sent_back_for_correction(db):
    llm = FakeLLM("SELECT nope FROM messy_flights", "```sql\nSELECT count(*) FROM messy_flights\n```")
    answer = ask(llm, db, "How many flights?")
    assert answer.result.rows == [(300,)] and answer.attempts == 2
    assert "nope" in llm.calls[1]["messages"][-1]["content"]


def test_gives_up_and_cannot_answer(db):
    with pytest.raises(QueryError):
        ask(FakeLLM(*["SELECT nope"] * 3), db, "?")
    with pytest.raises(CannotAnswer, match="No weather"):
        ask(FakeLLM("CANNOT_ANSWER: No weather data."), db, "Was it raining?")


def test_prompt_uses_inferred_schema(db):
    text = describe_schema(db.tables)
    assert '"dep_delay" BIGINT, unit min' in text and len(text) < 3000


def test_api_end_to_end(monkeypatch):
    llm = FakeLLM('SELECT flight_date, flight, dep_delay FROM messy_flights ORDER BY dep_delay DESC NULLS LAST LIMIT 1')
    monkeypatch.setattr(main.anthropic, "Anthropic", lambda: llm)
    http = TestClient(main.app)
    dataset = http.post("/api/datasets", files={"file": (SAMPLE.name, SAMPLE.read_bytes())}).json()
    answer = http.post(f"/api/datasets/{dataset['id']}/ask", json={"question": "Most delayed flight?"}).json()
    assert answer["columns"] == ["flight_date", "flight", "dep_delay"] and answer["rows"][0][2] > 100
    assert http.post("/api/datasets/missing/ask", json={"question": "x"}).status_code == 404


def test_missing_key_gives_clear_message(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    http = TestClient(main.app)
    dataset = http.post("/api/datasets", files={"file": ("a.csv", b"a,b\nx,1\n")}).json()
    response = http.post(f"/api/datasets/{dataset['id']}/ask", json={"question": "x"})
    assert response.status_code in (502, 503)


def test_evaluation_reference_queries_run(db):
    from evaluate import CASES
    assert all(db.query(sql).rows[0][0] is not None for _, sql in CASES)
