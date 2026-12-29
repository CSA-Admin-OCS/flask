"""CSV downloads that a spreadsheet can open safely."""
import csv
import io

from flask import Response

# Text starting with one of these, even after spaces, is a formula in Excel and Google Sheets. The last four are
# the full-width = + - @, which some versions read the same way.
FORMULA_STARTS = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")
CONTROL_STARTS = ("\t", "\r", "\n")


def csv_cell(value):
    """value as the text of one cell. Names and uids are typed by the people they belong to, so text that a
    spreadsheet would run as a formula gets a leading apostrophe; numbers are left as they are."""
    if value is None:
        return ""
    text = str(value)
    if isinstance(value, str) and (text.startswith(CONTROL_STARTS) or text.lstrip().startswith(FORMULA_STARTS)):
        return "'" + text
    return text


def csv_text(rows):
    """rows as CSV with every cell quoted: a spreadsheet whose separator is ; would split an unquoted "x;=1+1"."""
    buffer = io.StringIO()
    csv.writer(buffer, quoting=csv.QUOTE_ALL).writerows([[csv_cell(value) for value in row] for row in rows])
    return buffer.getvalue()


def csv_response(filename, rows):
    """rows (the header first) as a download called filename. The byte order mark makes Excel read UTF-8."""
    return Response("\ufeff" + csv_text(rows), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})
