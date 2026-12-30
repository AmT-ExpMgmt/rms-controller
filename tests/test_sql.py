"""The SQL screen against a made-up driver: what may run, how it connects, what comes back, and that nothing is changed."""
import datetime as dt
import sys
import threading
import types
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from rmsc import sql as Q

ROOT = Path(__file__).resolve().parent.parent
GOOD = """SELECT Format([reportdate], 'dd/MM/yyyy') AS ReportDate, riskstate, Count(DISTINCT [policynumber]) AS PolicyCount,
       Count(CASE WHEN buildingnum <> 0 THEN [buildingnum] END) AS BuildingCount, Sum([tiv]) AS TIV
FROM   [Db].[prp].[vprofile]
WHERE  inforceflag = 'Y' AND latesttranscode <> 'D' AND ( tiv <> 0 )
GROUP  BY Format([reportdate], 'dd/MM/yyyy'), riskstate"""


class Db(types.ModuleType):
    """Stands in for pyodbc."""
    def __init__(self, rows=(), cols=("ReportDate", "riskstate", "TIV"), error=None, block=None):
        super().__init__("pyodbc")
        self.rows, self.cols, self.error, self.block, self.seen = list(rows), cols, error, block, []

    def drivers(self):
        return ["SQL Server", "ODBC Driver 9 for SQL Server", "ODBC Driver 17 for SQL Server", "SQLServer"]

    def connect(self, text, **kw):
        self.seen.append(("connect", text, kw))
        if self.error and self.error[0] == "connect":
            raise RuntimeError(*self.error[1:])
        db, left = self, list(self.rows)

        class Cursor:
            description = None

            def execute(self, sql):
                db.seen.append(("run", sql))
                if db.block:
                    db.block.wait(5)
                if db.error:
                    raise RuntimeError(*db.error[1:])
                if "@@SERVERNAME" in sql:
                    left[:] = [("SRV", "Db", "DOM\\svc", "15.0")]
                    self.description = [(c,) for c in ("Server", "Database", "Signed in as", "Version")]
                else:
                    self.description = [(c,) for c in db.cols]

            def fetchmany(self, n):
                out, left[:] = left[:n], left[n:]
                return out

            def cancel(self):
                db.seen.append(("cancel",))
                if db.block:
                    db.block.set()
        return types.SimpleNamespace(cursor=Cursor, rollback=lambda: db.seen.append(("rollback",)), close=lambda: db.seen.append(("close",)), timeout=0)


ROWS = [("30/12/2026", "CA", Decimal("1500000.50")), ("30/12/2026", None, Decimal("20"))]


def run(db, sql="SELECT 1", **kw):
    q = Q.Query("srv.x.com", "Db", sql, driver=db, **kw).start()
    q.thread.join(10)
    return q


@pytest.mark.parametrize("sql", [GOOD, "with a as (select 1 x) select * from a", "SELECT 'drop table x; delete' AS t -- update\n, [delete], \"set\" /* exec /* into */ go */ FROM t",
                                 "SELECT updated, created_on, offset_id FROM t ORDER BY 1 OFFSET 5 ROWS", "SELECT N'it''s; ok'"])
def test_queries_that_read_may_run(sql):
    assert Q.check(Q.tidy(sql)) == ""


@pytest.mark.parametrize("sql,word", [("", "Type a query"), ("-- only this", "Type a query"), ("DELETE FROM t", "start with SELECT"), ("SELECT 1; SELECT 2", "one query"), ("SELECT 1 DROP TABLE t", "DROP"),
                                      ("SELECT * INTO x FROM t", "INTO"), ("WITH a AS (SELECT 1 x) DELETE FROM a", "DELETE"), ("SELECT 1\nEXEC sp_who", "EXEC"), ("SELECT 'a' /* ' */ UPDATE t SET a=1 --'", "UPDATE"),
                                      ("SELECT * FROM OPENROWSET('x','y','z')", "OPENROWSET"), ("SELECT [a]]] TRUNCATE TABLE t", "TRUNCATE")])
def test_anything_else_is_refused(sql, word):
    assert word in Q.check(Q.tidy(sql))


def test_pasted_text_is_cleaned():
    assert Q.tidy("SELECT\u00a0\u2018a\u2019\r\nFROM t\u200b ;\n; ") == "SELECT 'a'\nFROM t"


def test_connection_text(monkeypatch):
    monkeypatch.delenv("SQL_DRIVER", raising=False)
    assert Q.conn_string("srv.x.com", "Db", windows=False) == "Driver={SQLServer};Server=srv.x.com;Database=Db;Trusted_Connection=true;Integrated_Security=true"
    assert Q.conn_string("srv", "Db", Db().drivers(), windows=True) == "Driver={ODBC Driver 17 for SQL Server};Server=srv;Database=Db;Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes"
    assert not Q.problem_with(r"srv\INST,1433", "My Db")
    for bad in (("a;UID=x", "d"), ("a", "d;PWD=1"), ("a}", "d"), ("", "d"), ("a", "")):
        with pytest.raises(Q.SqlError):
            Q.conn_string(*bad, windows=False)


def test_result_values_names_limit_and_no_change():
    db = Db(ROWS, ("a", "", "A"))
    q = run(db)
    assert q.error is None and list(q.df.columns) == ["a", "Column 2", "A (2)"] and q.df["A (2)"].tolist() == [1500000.5, 20.0] and not q.cut
    assert [s[0] for s in db.seen] == ["connect", "run", "rollback", "close"] and db.seen[0][2]["autocommit"] is False
    q = run(Db([(i, "x", 1) for i in range(12_001)]), max_rows=12_000)
    assert q.cut and len(q.df) == 12_000
    assert not run(Db([(i, "x", 1) for i in range(12_000)]), max_rows=12_000).cut
    assert run(Db([(dt.datetime(2026, 1, 2), b"\x01", 1)])).df.iloc[0, 1] == "0x01"


@pytest.mark.parametrize("args,word", [(("run", "42000", "[42000] [Microsoft][ODBC Driver 17 for SQL Server][SQL Server]Column 'v.riskstate' is invalid in the select list because it is not contained in either an aggregate function or the GROUP BY clause. (8120)"), "GROUP BY"),
                                       (("connect", "HY000", "GSSAPI Error: No Kerberos credentials available"), "Kerberos"), (("connect", "28000", "Login failed for user 'x'. (18456)"), "read access"),
                                       (("connect", "08001", "Server not found"), "full name"), (("connect", "IM002", "Data source name not found and no default driver specified"), "driver was not found")])
def test_errors_are_explained(args, word):
    db = Db(ROWS, error=args)
    q = run(db)
    assert q.df is None and word in str(q.error) and args[2].split("]")[-1][:25] in q.error.detail and "[Microsoft]" not in q.error.detail


def test_stop_cancels_on_the_server():
    db = Db(ROWS, block=threading.Event())
    q = Q.Query("srv", "Db", "SELECT 1", driver=db).start()
    while ("run", "SELECT 1") not in db.seen:
        q.thread.join(0.01)
    q.stop()
    q.thread.join(5)
    assert str(q.error) == "Stopped." and ("cancel",) in db.seen and db.seen[-1] == ("close",)


def test_saved_queries(tmp_path):
    b = Q.Book([tmp_path, tmp_path / "not there"])
    assert b.load()["queries"] == {} and b.save("Mine", "SELECT 1", "s", "d", "me") and not Q.Book([]).save("x", "y", "s", "d")
    b.remember("s", "d")
    assert Q.Book([tmp_path]).load()["queries"]["Mine"]["sql"] == "SELECT 1" and b.load()["connection"] == {"server": "s", "database": "d"}
    assert b.delete("Mine") and not b.delete("Mine") and not list(tmp_path.glob("*.tmp"))
    (tmp_path / Q.Book.FILE).write_text("[broken")
    assert b.load()["queries"] == {}


@pytest.fixture
def screen(monkeypatch, tmp_path):
    db = Db(ROWS)
    monkeypatch.setitem(sys.modules, "pyodbc", db)
    monkeypatch.setenv("RC_SAVE_DIR", str(tmp_path))
    monkeypatch.setenv("SQL_SERVER", "srv.x.com")
    monkeypatch.setenv("SQL_DATABASE", "Db")
    import streamlit as st
    st.cache_resource.clear()
    script = f"import sys\nsys.path.insert(0, {str(ROOT)!r})\nfrom rmsc.ui import p_sql\np_sql.render(None)"
    yield db, AppTest.from_string(script, default_timeout=30).run()
    st.cache_resource.clear()


def fine(at):
    assert not at.exception, at.exception[0].value
    return at


def test_the_screen_runs_saves_and_reopens(screen):
    db, at = screen
    fine(fine(at).button(key="sq_test").click().run())
    assert "signed in as DOM\\svc" in at.success[0].value
    at.text_area(key="sq_text").set_value(GOOD)
    fine(at.button(key="sq_go").click().run())
    assert at.dataframe[0].value["TIV"].tolist() == [1500000.5, 20.0] and db.seen[-3] == ("run", GOOD)
    assert len(at.session_state["sq_result"]["files"]) == 2
    at.text_input(key="sq_name").set_value("Profile")
    fine(at.button(key="sq_save").click().run())
    fine(at.selectbox(key="sq_pick").set_value("New query").run())
    assert at.text_area(key="sq_text").value == ""
    fine(at.selectbox(key="sq_pick").set_value("Profile").run())
    assert at.text_area(key="sq_text").value == GOOD
    fine(at.button(key="sq_del").click().run())
    assert not at.selectbox


def test_the_screen_refuses_and_explains(screen):
    db, at = screen
    at.text_area(key="sq_text").set_value("DROP TABLE x")
    fine(at.button(key="sq_go").click().run())
    assert "start with SELECT" in at.warning[0].value and not db.seen
    db.error = ("run", "42000", "not contained in either an aggregate function or the GROUP BY clause (8120)")
    at.text_area(key="sq_text").set_value("SELECT a, Sum(b) FROM t")
    fine(at.button(key="sq_go").click().run())
    assert "GROUP BY" in at.error[0].value


def test_it_works_without_the_driver(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyodbc", None)
    q = Q.Query("srv", "Db", "SELECT 1").start()
    q.thread.join(5)
    assert "pyodbc" in str(q.error)
