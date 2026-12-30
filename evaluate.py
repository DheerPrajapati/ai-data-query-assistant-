"""Measure accuracy: ask real questions and compare results with hand-written SQL.

Run: python evaluate.py   (needs ANTHROPIC_API_KEY, makes about 10 API calls)
"""
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
import anthropic

from app.assistant import ask
from app.database import Database
from app.ingest import ingest

CASES = [
    ("What is the flight number of the flight with the longest departure delay?", "SELECT flight FROM messy_flights ORDER BY dep_delay DESC NULLS LAST LIMIT 1"),
    ("How many flights were cancelled?", "SELECT count(*) FROM messy_flights WHERE cancelled"),
    ("Which carrier has the highest cancellation rate?", "SELECT carrier FROM messy_flights GROUP BY 1 ORDER BY avg(cancelled::INT) DESC LIMIT 1"),
    ("What is the average fare?", "SELECT avg(avg_fare) FROM messy_flights"),
    ("How many flights left from Richmond (RIC)?", "SELECT count(*) FROM messy_flights WHERE origin = 'RIC'"),
    ("Which origin airport has the highest average departure delay?", "SELECT origin FROM messy_flights GROUP BY 1 ORDER BY avg(dep_delay) DESC LIMIT 1"),
    ("How many flights were there in the first week of April 2026 (April 1 to 7)?", "SELECT count(*) FROM messy_flights WHERE flight_date BETWEEN '2026-04-01' AND '2026-04-07'"),
    ("What is the highest fare on a flight to LAX?", "SELECT max(avg_fare) FROM messy_flights WHERE dest = 'LAX'"),
]


def matches(expected, rows) -> bool:
    """The first row must contain the expected value; extra columns are fine."""
    def same(a, b):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return abs(a - b) < 0.01
        return str(a) == str(b)
    return bool(rows) and any(same(expected, v) for v in rows[0])


if __name__ == "__main__":
    path = Path(__file__).parent / "sample_data" / "messy_flights.csv"
    db, client, passed = Database(ingest(path.name, path.read_bytes())), anthropic.Anthropic(), 0
    for question, sql in CASES:
        try:
            answer = ask(client, db, question)
            ok = matches(db.query(sql).rows[0][0], answer.result.rows)
        except ValueError as error:
            ok, answer = False, error
        passed += ok
        print("PASS" if ok else "FAIL", question, "" if ok else f"\n     {getattr(answer, 'sql', answer)}")
    print(f"\n{passed}/{len(CASES)} correct")
