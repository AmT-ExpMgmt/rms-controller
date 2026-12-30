"""SQL: read from a SQL Server database with Windows sign-in, look at the result and download it."""
from __future__ import annotations

import time
from datetime import datetime

import pandas as pd
import streamlit as st

from .. import exports
from .. import sql as Q
from . import common as C

ss = st.session_state
NEW = "New query"
SETUP = """
**On Posit Connect** the app signs in with the service account IT gives it, not with your own login. Two requests are needed once:

1. **This content may use SQL Server.** Ask the team that runs Posit Connect to set this content up for Kerberos so that it can connect to SQL. Its name has to be in small letters with hyphens only, such as `my-app`.
2. **The account may read the database.** Ask for read access for that service account on the server and database above.

Then put `SQL_SERVER` (the full name, with the domain) and `SQL_DATABASE` in the Vars tab, so nobody has to type them.

**On your own Windows computer** it uses your Windows login. You only need Microsoft's *ODBC Driver 17 for SQL Server*.

Everyone who can open this app can run queries with the app's account, so give that account no more than it needs.
"""


def _wait(q: Q.Query):
    """Show how far a query is until it ends. Any click (Stop is one) leaves this loop, and leaving it stops the query."""
    box, stop = st.empty(), st.empty()
    stop.button("Stop", key="sq_stop", on_click=lambda: ss.update(sq_stopped=True))
    q.start()
    try:
        while q.thread.is_alive():
            box.info(f"{q.stage}..." + (f" {q.rows:,} rows" if q.rows else "") + f" ({time.time() - q.t0:.0f} s)")
            q.thread.join(0.3)
    finally:
        if q.thread.is_alive():
            q.stop()
    box.empty()
    stop.empty()
    return q


def _failed(err: Q.SqlError) -> None:
    st.error(str(err))
    if err.detail:
        st.code(err.detail, language=None, wrap_lines=True)


def _open_saved(book: Q.Book) -> None:
    got = book.load()["queries"].get(ss.get("sq_pick"))
    if got:
        ss.update(sq_text=got["sql"], sq_server=got["server"] or ss.get("sq_server", ""), sq_db=got["database"] or ss.get("sq_db", ""), sq_name=ss["sq_pick"])
    else:
        ss.update(sq_text="", sq_name="")


def _connection(book: Q.Book) -> tuple:
    if "sq_server" not in ss:
        last = book.load()["connection"]
        ss["sq_server"] = C.secret("SQL_SERVER") or last.get("server", "")
        ss["sq_db"] = C.secret("SQL_DATABASE") or last.get("database", "")
    known = bool(ss["sq_server"] and ss["sq_db"])
    with st.expander(f"Connection: {ss['sq_db']} on {ss['sq_server']}" if known else "Connection", expanded=not known):
        c1, c2, c3 = st.columns([2.4, 1.6, 1.2], vertical_alignment="bottom")
        server = c1.text_input("Server", key="sq_server", placeholder="server.company.com", help="The full name, with the domain. The short name often works on Windows only.").strip()
        database = c2.text_input("Database", key="sq_db").strip()
        if c3.button("Test connection", key="sq_test", **C.STRETCH):
            bad = Q.problem_with(server, database)
            if bad:
                st.warning(bad)
            else:
                q = _wait(Q.Query(server, database, Q.WHO, 1, 30))
                if q.error:
                    _failed(q.error)
                    try:
                        st.caption("Drivers on this computer: " + (", ".join(Q.drivers()) or "none"))
                    except Q.SqlError:
                        pass
                else:
                    r = q.df.iloc[0]
                    st.success(f"Connected to {r['Server']}, database {r['Database']}, signed in as {r['Signed in as']} (SQL Server {r['Version']}, {q.took:.1f} s).")
                    book.remember(server, database)
        if st.toggle("Setting it up", key="sq_setup"):
            st.markdown(SETUP)
    return server, database


def render(conn: C.Conn) -> None:
    C.title("SQL", "Read from a SQL Server database with Windows sign-in, then download the result. It only reads: nothing in the database can be changed from here.")
    book = Q.Book(C.get_saver().roots)
    if ss.get("sq_open"):                                                     # a name just saved is the one picked
        ss["sq_pick"] = ss.pop("sq_open")
    saved = book.load()["queries"]
    if ss.get("sq_pick") not in (None, NEW, *saved):
        ss["sq_pick"] = NEW
    server, database = _connection(book)
    if saved:
        st.selectbox("Query", [NEW, *sorted(saved, key=str.lower)], key="sq_pick", on_change=_open_saved, args=(book,),
                     format_func=lambda n: n if n == NEW else f"{n}  -  {saved[n].get('when', '')}")
    text = st.text_area("SQL", key="sq_text", height=300, placeholder="SELECT ...\nFROM   [Database].[schema].[view]\nWHERE  ...")
    c1, c2, c3, _ = st.columns([1.2, 1.2, 1.2, 2.4], vertical_alignment="bottom")
    limit = c2.number_input("Most rows to read", 1, Q.MAX_ROWS, Q.DEFAULT_ROWS, step=10_000, key="sq_rows")
    minutes = c3.number_input("Give up after (minutes)", 1, 30, 5, key="sq_min")
    go = c1.button("Run query", type="primary", key="sq_go", **C.STRETCH)

    with st.expander("Save this query"):
        s1, s2, s3 = st.columns([3, 1, 1], vertical_alignment="bottom")
        name = s1.text_input("Name", key="sq_name").strip()
        if s2.button("Save", key="sq_save", disabled=not book.paths, **C.STRETCH):
            if not name or name == NEW or not Q.tidy(text):
                st.warning("Give the query a name, and type the query first.")
            elif book.save(name, Q.tidy(text), server, database, C.current_user()):
                ss["sq_open"] = name[:80]
                st.rerun()
            else:
                st.error("Could not save it: the app cannot write to its folder.")
        if s3.button("Delete", key="sq_del", disabled=name not in saved, **C.STRETCH) and book.delete(name):
            st.rerun()
        st.caption("Saved on the app's server, with its server and database, for everyone who uses this app.")

    if ss.pop("sq_stopped", False):
        st.info("Stopped. SQL Server was told to cancel the query.")
    if go:
        sql = Q.tidy(text)
        bad = Q.problem_with(server, database) or Q.check(sql)
        if bad:
            st.warning(bad)
        else:
            q = _wait(Q.Query(server, database, sql, int(limit), int(minutes) * 60))
            if q.error:
                ss.pop("sq_result", None)
                _failed(q.error)
            else:
                book.remember(server, database)
                ss["sq_result"] = {"df": q.df, "cut": q.cut, "took": q.took, "sql": sql, "server": server, "database": database, "name": name, "when": datetime.now()}
    if ss.get("sq_result"):
        _result(ss["sq_result"], Q.tidy(text))


def _result(r: dict, now: str) -> None:
    df = r["df"]
    C.section("Result")
    st.caption(f"{len(df):,} rows, {len(df.columns)} columns. {r['database']} on {r['server']}, {r['when']:%d/%m/%Y %H:%M}, {r['took']:.1f} s.")
    if r["cut"]:
        st.warning(f"There are more rows than the {len(df):,} read here, so the table and the files are not complete. Raise 'Most rows to read' or narrow the query.")
    if now != r["sql"]:
        st.caption("The query above has changed since this result was read.")
    if df.empty:
        st.info("The query ran and found no rows.")
        return
    cfg = {c: st.column_config.NumberColumn(format="localized") for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])
           and df[c].abs().max() >= 10_000 and not str(c).lower().replace(" ", "").endswith(("id", "number", "num", "year", "code", "zip"))}
    C.dataframe(df, hide_index=True, height=min(560, 38 + 35 * (len(df) + 1)), column_config=cfg, **C.STRETCH)
    if "files" not in r:
        base = f"{exports.slug(r['name'] or 'sql_result', 40)}_{r['when']:%Y%m%d_%H%M%S}"
        about = pd.DataFrame([("Server", r["server"]), ("Database", r["database"]), ("Read on", f"{r['when']:%d/%m/%Y %H:%M}"), ("Rows", len(df)), ("Complete", "No" if r["cut"] else "Yes"),
                              *(("Query" if i == 0 else "", line) for i, line in enumerate(r["sql"].split("\n")))], columns=["Item", "Value"])
        with st.spinner("Making the files..."):
            r["files"] = {f"{base}.xlsx": exports.xlsx_bytes({"Result": df, "About": about}), f"{base}.csv": exports.csv_bytes(df)}
    C.downloads("SQL", r["name"] or "query", r["files"], {"rows": len(df), "server": r["server"], "database": r["database"], "sql": r["sql"]}, key="sq_dl")
