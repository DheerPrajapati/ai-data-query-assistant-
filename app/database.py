"""Load tables into an in-memory DuckDB database and run untrusted SQL on it safely."""
import threading
from dataclasses import dataclass

import duckdb

from .ingest import Table

MAX_ROWS = 500
TIMEOUT_SECONDS = 10


class QueryError(ValueError):
    pass


@dataclass
class Result:
    columns: list[str]
    rows: list[tuple]
    truncated: bool


class Database:
    def __init__(self, tables: list[Table]):
        self.tables = tables
        self._lock = threading.Lock()
        self._conn = duckdb.connect(":memory:", config={"memory_limit": "1GB"})
        for table in tables:
            self._load(table)
        # From here on, SQL can't read files, reach the network, or undo these settings.
        self._conn.execute("SET enable_external_access = false")
        self._conn.execute("SET lock_configuration = true")

    def _load(self, table: Table) -> None:
        import pandas as pd

        frame = pd.DataFrame(table.rows, columns=[c.name for c in table.columns], dtype=object)
        self._conn.register("incoming", frame)
        casts = ", ".join(f'CAST("{c.name}" AS {c.type}) AS "{c.name}"' for c in table.columns)
        self._conn.execute(f'CREATE TABLE "{table.name}" AS SELECT {casts} FROM incoming')
        self._conn.unregister("incoming")

    def query(self, sql: str) -> Result:
        """Run one SELECT. The SQL comes from a model, so treat it as untrusted."""
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as error:
            raise QueryError(str(error)) from error
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise QueryError("Only a single SELECT statement is allowed.")

        with self._lock:
            timer = threading.Timer(TIMEOUT_SECONDS, self._conn.interrupt)
            self._conn.execute("BEGIN TRANSACTION READ ONLY")
            timer.start()
            try:
                cursor = self._conn.execute(sql)
                columns = [d[0] for d in cursor.description]
                rows = cursor.fetchmany(MAX_ROWS + 1)
            except duckdb.InterruptException as error:
                raise QueryError(f"The query took longer than {TIMEOUT_SECONDS} seconds.") from error
            except duckdb.Error as error:
                raise QueryError(str(error)) from error
            finally:
                timer.cancel()
                self._conn.execute("ROLLBACK")
        return Result(columns, rows[:MAX_ROWS], len(rows) > MAX_ROWS)
