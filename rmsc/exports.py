"""Files for download / saving: CSV, Excel, ZIP, the ELT checks and the Remetica mapping."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import zipfile
from datetime import datetime

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter


def csv_bytes(df: pd.DataFrame, bom: bool = True) -> bytes:
    return df.to_csv(index=False).encode("utf-8-sig" if bom else "utf-8")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_sheet(name: str, used: set) -> str:
    base = re.sub(r"[\[\]\*\?/\\:]", "-", str(name)).strip()[:31] or "Sheet"
    n, cand = 2, base
    while cand.lower() in used:
        suffix = f" ({n})"
        cand = base[:31 - len(suffix)] + suffix
        n += 1
    used.add(cand.lower())
    return cand


_NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]")                      # characters no Excel file can hold; one in an address used to stop the export


def _xl_text(v):
    """A text value starting with = + - @ would run as a formula in Excel; keep it as text."""
    if isinstance(v, str):
        v = _NOT_XML.sub("", v)
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") and len(v) > 1:
        return "'" + v
    return v


def _is_text(series: pd.Series) -> bool:
    """Text columns are 'object' on pandas 2 and the new 'str' type on pandas 3 - treat both as text."""
    return pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)


def _col_width(name, series: pd.Series, cap: int = 50) -> int:
    """Column width from the header and the first 500 values. Blank / missing cells count as empty (on pandas 3 astype(str) leaves them as NaN,
    which made a column with no values crash the whole export)."""
    longest = len(str(name)) + 2
    if len(series):
        lens = series.head(500).map(lambda v: 0 if v is None or (isinstance(v, float) and v != v) or v is pd.NA else len(str(v)))
        longest = max(longest, int(lens.max()) + 2)
    return max(10, min(longest, cap))


def _cells(series: pd.Series) -> list:
    """A column as plain Python values Excel can hold; missing = empty."""
    if _is_text(series):
        return [None if v is None or v is pd.NA or v is pd.NaT or (isinstance(v, float) and v != v) else _xl_text(v) if isinstance(v, str) else v if isinstance(v, (bool, int, float)) else _plain(v) for v in series.tolist()]
    if pd.api.types.is_float_dtype(series):
        return [None if v != v else v for v in series.astype(float).tolist()]
    return [None if v is pd.NaT or v is pd.NA else _plain(v) for v in series.tolist()]


def _plain(v):
    if isinstance(v, pd.Timestamp):
        return v.tz_localize(None).to_pydatetime() if v.tzinfo else v.to_pydatetime()
    if hasattr(v, "item"):
        v = v.item()
    return v if isinstance(v, (bool, int, float, str, dt.datetime, dt.date, dt.time, dt.timedelta)) else str(v)


BIG_TABLE = 2000


def _xml_column(letter: str, series: pd.Series) -> list:
    """The cells of one column as spreadsheet XML, from row 2 down."""
    out = []
    for r, v in enumerate(_cells(series), 2):
        if v is None:
            out.append("")
        elif isinstance(v, str):
            v = v[:32767].replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            out.append(f'<c r="{letter}{r}" t="inlineStr"><is><t xml:space="preserve">{v}</t></is></c>')
        elif isinstance(v, bool):
            out.append(f'<c r="{letter}{r}" t="b"><v>{int(v)}</v></c>')
        else:
            out.append(f'<c r="{letter}{r}"><v>{v!r}</v></c>' if v - v == 0 else f'<c r="{letter}{r}" t="inlineStr"><is><t>{v}</t></is></c>')
    return out


def _xml_rows(df: pd.DataFrame) -> bytes:
    cols = [_xml_column(get_column_letter(i + 1), df.iloc[:, i]) for i in range(df.shape[1])]
    return "".join(f'<row r="{r}">{"".join(row)}</row>' for r, row in enumerate(zip(*cols), 2)).encode("utf-8")


def xlsx_bytes(sheets: dict) -> bytes:
    """{sheet name: DataFrame} -> .xlsx (header bold, frozen, widths fitted). openpyxl makes the workbook; the rows of a big table are written straight into it,
    which takes a fraction of the time."""
    wb, used, bold, big = Workbook(write_only=True), set(), Font(bold=True), {}
    for name, df in sheets.items():
        if not isinstance(df, pd.DataFrame):
            continue
        ws = wb.create_sheet(_safe_sheet(name, used))
        ws.freeze_panes = "A2"
        cols = [df.iloc[:, i] for i in range(df.shape[1])]
        for i, (c, series) in enumerate(zip(df.columns, cols), 1):
            ws.column_dimensions[get_column_letter(i)].width = _col_width(c, series)
        head = [WriteOnlyCell(ws, value=str(c)) for c in df.columns]
        for cell in head:
            cell.font = bold
        ws.append(head)
        if len(df) >= BIG_TABLE and all(_is_text(s) or pd.api.types.is_numeric_dtype(s) for s in cols) and not any(isinstance(v, (dt.date, dt.time, dt.timedelta)) for s in cols if _is_text(s) for v in s.head(200)):
            big[f"xl/worksheets/sheet{len(wb.worksheets)}.xml"] = df
        else:
            for row in zip(*map(_cells, cols)):
                ws.append(row)
    if not wb.worksheets:
        ws = wb.create_sheet("Empty")
        ws.append(["info"])
        ws.append(["no data"])
    buf = io.BytesIO()
    wb.save(buf)
    if not big:
        return buf.getvalue()
    out = io.BytesIO()
    with zipfile.ZipFile(buf) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=4) as dst:
        for item in src.namelist():
            data = src.read(item)
            if item in big:
                before, end, after = data.rpartition(b"</sheetData>")
                data = before + _xml_rows(big[item]) + end + after
            dst.writestr(item, data)
    return out.getvalue()


def zip_bytes(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data if isinstance(data, (bytes, bytearray)) else str(data))
    return buf.getvalue()


def stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def slug(s: str, n: int = 60) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s or "")).strip("_")[:n] or "x"


# ---------------------------------------------------------------------------------------------- ELT
def elt_checks(df: pd.DataFrame) -> dict:
    """Quick facts about an ELT, including the average annual loss rebuilt from it (sum of rate x mean loss)."""
    if df is None or df.empty:
        return {"rows": 0, "events": 0, "total_rate": None, "aal_from_elt": None, "max_event_loss": None}
    rate = pd.to_numeric(df.get("rate"), errors="coerce")
    loss = pd.to_numeric(df.get("positionValue"), errors="coerce")
    aal = float((rate * loss).sum()) if rate is not None and loss is not None else None
    return {"rows": int(len(df)), "events": int(df["eventId"].nunique()) if "eventId" in df else None,
            "total_rate": float(rate.sum()) if rate is not None else None, "aal_from_elt": aal,
            "max_event_loss": float(loss.max()) if loss is not None else None}
