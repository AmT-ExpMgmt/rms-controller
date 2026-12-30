"""SQL Server: read-only queries with Windows / Kerberos sign-in. No password is asked for, kept or sent.

WHO SIGNS IN.  On Windows it is the person running the app. On Posit Connect it is the service account IT has set up for this content, so that account
needs read access to the database; the person looking at the screen does not matter to SQL Server.
READ ONLY.  One SELECT (or WITH ... SELECT) at a time. Anything that changes data is refused before it is sent, and every run ends with a rollback.
That is a safety net against mistakes: what really protects a database is giving the account read rights only.
Server and database come from the Vars tab (SQL_SERVER, SQL_DATABASE), the last connection that worked, or are typed in. None is written in this code."""
from __future__ import annotations

import datetime as dt
import json
import os
import platform
import re
import threading
import time
from decimal import Decimal
from pathlib import Path

import pandas as pd

POSIT_DRIVER = "SQLServer"                                         # Posit's own driver; it signs in with Kerberos
CONNECT_SECONDS = 20
DEFAULT_ROWS, MAX_ROWS = 100_000, 1_000_000
WHO = ("SELECT CAST(@@SERVERNAME AS nvarchar(200)) AS [Server], DB_NAME() AS [Database], SUSER_SNAME() AS [Signed in as], "
       "CAST(SERVERPROPERTY('ProductVersion') AS nvarchar(50)) AS [Version]")
_FORBIDDEN = {"INSERT", "UPDATE", "DELETE", "MERGE", "TRUNCATE", "DROP", "ALTER", "CREATE", "INTO", "EXEC", "EXECUTE", "GRANT", "REVOKE", "DENY", "BACKUP", "RESTORE",
              "DBCC", "SHUTDOWN", "KILL", "WAITFOR", "USE", "SET", "DECLARE", "BEGIN", "COMMIT", "ROLLBACK", "GO", "BULK", "OPENROWSET", "OPENQUERY", "OPENDATASOURCE",
              "RECONFIGURE", "WRITETEXT", "UPDATETEXT"}
_SKIP = re.compile(r"--[^\n]*|/\*|N?'(?:[^']|'')*'|\[(?:[^\]]|\]\])*\]|\"(?:[^\"]|\"\")*\"", re.I)


class SqlError(RuntimeError):
    """What went wrong, in words; .detail is what the driver said."""
    def __init__(self, text: str, detail: str = ""):
        super().__init__(text)
        self.detail = detail


# ---------------------------------------------------------------------------------------------- the query
def tidy(sql: str) -> str:
    """Text pasted from Word, Teams or Outlook brings spaces SQL Server does not know, and curly quotes."""
    out = re.sub("[\u00a0\u2000-\u200a\u202f\u3000]", " ", str(sql or ""))
    out = re.sub("[\u200b-\u200d\u2060\ufeff]", "", out).replace("\r\n", "\n").replace("\r", "\n")
    out = out.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"'}).strip()
    return re.sub(r"(?:\s*;)+\s*$", "", out)


def bare(sql: str) -> str:
    """The query without comments, text values and quoted names: what is left are its own words."""
    out, at = [], 0
    while True:
        m = _SKIP.search(sql, at)
        if not m:
            return "".join(out) + sql[at:]
        out.append(sql[at:m.start()] + " ")
        at = m.end()
        if m.group() == "/*":                                      # SQL Server comments nest
            depth = 1
            while depth:
                n = re.compile(r"/\*|\*/").search(sql, at)
                if not n:
                    return "".join(out)
                depth += 1 if n.group() == "/*" else -1
                at = n.end()


def check(sql: str) -> str:
    """'' when the query may run, else why not."""
    text = bare(sql)
    words = re.findall(r"[A-Za-z_@#$][\w@#$]*", text)
    if not words:
        return "Type a query first."
    if words[0].upper() not in ("SELECT", "WITH"):
        return f"Only queries that read are allowed: it has to start with SELECT or WITH, not {words[0].upper()}."
    if ";" in text:
        return "Run one query at a time: there is a semicolon in the middle."
    bad = next((w.upper() for w in words if w.upper() in _FORBIDDEN), "")
    return f"{bad} is not allowed here, because this screen only reads. If it is the name of a column, write it as [{bad.lower()}]." if bad else ""


# ---------------------------------------------------------------------------------------------- the connection
def _pyodbc():
    try:
        import pyodbc
    except ImportError as exc:
        raise SqlError("The SQL driver package (pyodbc) is not installed or cannot start on this computer.", str(exc)) from exc
    pyodbc.pooling = False                                         # each query signs in afresh, so a sign-in never outlives its ticket
    return pyodbc


def drivers() -> list:
    return list(_pyodbc().drivers())


def pick_driver(available: list, windows: bool) -> str:
    """Posit's driver on the server; on Windows the newest Microsoft one. SQL_DRIVER in the Vars tab wins."""
    chosen = os.environ.get("SQL_DRIVER", "").strip()
    if chosen:
        return chosen
    if not windows:
        return POSIT_DRIVER
    new = sorted((int(m.group(1)), d) for d in available if (m := re.match(r"^ODBC Driver (\d+) for SQL Server$", d, re.I)))
    if new:
        return new[-1][1]
    old = next((d for d in available if d.lower() == "sql server"), "")
    if not old:
        raise SqlError("No SQL Server driver was found on this computer. Install 'ODBC Driver 17 for SQL Server' from Microsoft.", ", ".join(available))
    return old


def problem_with(server: str, database: str) -> str:
    if not server.strip() or not database.strip():
        return "Fill in the server and the database."
    if not re.fullmatch(r"[\w.\-]+(\\[\w$\-]+)?(,\d{1,5})?", server.strip()):
        return "The server name can only have letters, numbers, dots and hyphens (and \\instance or ,port at the end)."
    if not re.fullmatch(r"[\w .$\-]+", database.strip()):
        return "The database name has a character that is not allowed."
    return ""


def conn_string(server: str, database: str, available: list = (), windows: bool | None = None) -> str:
    windows = platform.system() == "Windows" if windows is None else windows
    bad = problem_with(server, database)
    if bad:
        raise SqlError(bad)
    auth = "Trusted_Connection=yes" if windows else "Trusted_Connection=true;Integrated_Security=true"
    driver = pick_driver(list(available), windows)
    if windows and driver.lower().startswith("odbc driver"):       # encrypted, without asking for a certificate this PC knows: company servers mostly have their own
        auth += ";Encrypt=yes;TrustServerCertificate=yes"
    return f"Driver={{{driver}}};Server={server.strip()};Database={database.strip()};{auth}"


_KNOWN = (
    (r"\b8120\b|\b8118\b|not contained in either an aggregate function or the GROUP BY",
     "A column in SELECT is neither added up nor in GROUP BY. Finish the query with GROUP BY and list every column that is not inside Sum, Count and so on."),
    (r"kerberos|gssapi|sspi|\bkrb5|credentials? cache|ticket",
     "The app could not sign in to SQL Server: it has no Windows (Kerberos) identity. On Posit Connect, IT has to switch this on for this content first (see 'Setting it up')."),
    (r"login failed|\b18456\b|\b4060\b|cannot open database|not able to access the database",
     "SQL Server was reached but refused the account. Ask for read access to this database for the account the app signs in with."),
    (r"permission was denied|\b229\b", "The account may not read this table or view. Ask for read access to it."),
    (r"IM002|data source name not found|can't open lib|file not found", "The SQL Server driver was not found. On Posit Connect it comes with the Kerberos / Pro Drivers image."),
    (r"\b208\b|invalid object name", "SQL Server does not know that table or view. Check the name, and that it is in this database."),
    (r"\b207\b|invalid column name", "There is a column name SQL Server does not know."),
    (r"HYT00|HYT01|timeout expired|query timeout", "It took too long. Is the server name right and in full, and can the query be narrowed?"),
    (r"certificate|SSL provider", "The server's certificate is not trusted by this computer. Ask IT, or set SQL_DRIVER to an older driver (ODBC Driver 17 for SQL Server)."),
    (r"08001|08S01|network-related|could not open a connection|host|getaddrinfo|server not found",
     "The server could not be reached. Use its full name (with the domain, such as server.company.com), and check that this computer may connect to it."),
    (r"\b102\b|\b156\b|incorrect syntax", "SQL Server could not read the query: there is a mistake in how it is written."),
)


def explain(exc: Exception) -> SqlError:
    if isinstance(exc, SqlError):
        return exc
    raw = " ".join(str(a) for a in exc.args) or type(exc).__name__
    said = re.sub(r"(\[[^\]]*\])+(?=[^\[\]])", " ", raw, count=0) if "][" in raw else raw
    return SqlError(next((text for rx, text in _KNOWN if re.search(rx, raw, re.I)), "SQL Server gave an error."), " ".join(said.split())[:900])


# ---------------------------------------------------------------------------------------------- running it
def names(raw: list) -> list:
    """Column headings: a name for a column that has none, and no two the same."""
    out = []
    for i, n in enumerate(raw, 1):
        base = n = str(n or "").strip() or f"Column {i}"
        k = 2
        while n.lower() in {o.lower() for o in out}:
            n, k = f"{base} ({k})", k + 1
        out.append(n)
    return out


def _value(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "0x" + bytes(v).hex()
    return v if v is None or isinstance(v, (str, int, float, bool, dt.date, dt.time)) else str(v)


class Query:
    """One query, run on a thread of its own so the screen stays alive and can stop it."""
    def __init__(self, server: str, database: str, sql: str, max_rows: int = DEFAULT_ROWS, seconds: int = 300, driver=None):
        self.args, self.sql, self.max_rows, self.seconds, self.driver = (server, database), sql, max_rows, seconds, driver
        self.rows, self.stage, self.df, self.cut, self.error = 0, "Signing in", None, False, None
        self.t0, self.took, self._cur, self._stop = time.time(), 0.0, None, False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Query":
        self.thread.start()
        return self

    def stop(self) -> None:
        self._stop = True
        try:
            if self._cur is not None:
                self._cur.cancel()
        except Exception:                                                     # noqa: BLE001
            pass

    def _run(self) -> None:
        con = None
        try:
            db = self.driver or _pyodbc()
            con = db.connect(conn_string(*self.args, available=db.drivers()), timeout=CONNECT_SECONDS, autocommit=False)
            try:
                con.timeout = self.seconds
            except Exception:                                                 # noqa: BLE001
                pass                                                          # a driver without a time limit still runs the query
            if self._stop:
                raise SqlError("Stopped.")
            self._cur = cur = con.cursor()
            self.stage = "Waiting for SQL Server"
            cur.execute(self.sql)
            if cur.description is None:
                raise SqlError("The query returned no table.")
            self.stage, got = "Reading rows", []
            while len(got) <= self.max_rows:
                if self._stop:
                    raise SqlError("Stopped.")
                part = cur.fetchmany(min(5000, self.max_rows + 1 - len(got)))
                if not part:
                    break
                got += [tuple(map(_value, r)) for r in part]
                self.rows = len(got)
            self.cut = len(got) > self.max_rows
            self.df = pd.DataFrame(got[:self.max_rows], columns=names([d[0] for d in cur.description]))
        except Exception as exc:                                              # noqa: BLE001
            self.error = SqlError("Stopped.") if self._stop else explain(exc)
        finally:
            self.took = time.time() - self.t0
            if con is not None:
                for end in (con.rollback, con.close):
                    try:
                        end()
                    except Exception:                                         # noqa: BLE001
                        pass


# ---------------------------------------------------------------------------------------------- saved queries (on the app's server, for everyone who uses the app)
class Book:
    FILE = "sql_queries.json"

    def __init__(self, roots: list):
        self.paths = [Path(r) / self.FILE for r in roots]

    def load(self) -> dict:
        best = {"updated": "", "connection": {}, "queries": {}}
        for p in self.paths:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(d.get("queries"), dict) and isinstance(d.get("connection"), dict) and str(d.get("updated", "")) > best["updated"]:
                    best = d
            except (OSError, ValueError, AttributeError):
                pass
        return best

    def _write(self, d: dict) -> bool:
        d["updated"], ok = dt.datetime.now().isoformat(timespec="microseconds"), False
        for p in self.paths:
            tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            try:
                tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
                os.replace(tmp, p)
                ok = True
            except OSError:
                pass
        return ok

    def save(self, name: str, sql: str, server: str, database: str, by: str = "") -> bool:
        d = self.load()
        d["queries"][name.strip()[:80]] = {"sql": sql, "server": server, "database": database, "by": by, "when": dt.datetime.now().strftime("%d/%m/%Y %H:%M")}
        return self._write(d)

    def delete(self, name: str) -> bool:
        d = self.load()
        return d["queries"].pop(name, None) is not None and self._write(d)

    def remember(self, server: str, database: str) -> None:
        d, new = self.load(), {"server": server, "database": database}
        if d["connection"] != new:
            d["connection"] = new
            self._write(d)
