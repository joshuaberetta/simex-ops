"""Made-up documents for the seed (ops/demo/seed.py): small PDFs, spreadsheets and Word files
written in code, no dependency beyond the app's own (openpyxl, docx_out)."""

import datetime
import io
import re
import textwrap
import zipfile

from .. import docx_out


def _esc(s):
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def pdf(title, text):
    """A plain PDF: a title, then paragraphs (blank-line separated), A4, Helvetica, wrapped."""
    lines = [("title", title), ("", "")]
    for para in text.strip().split("\n\n"):
        for ln in para.splitlines():
            bullet = ln.startswith("- ")
            for i, w in enumerate(textwrap.wrap(ln[2:] if bullet else ln, 86 if not bullet else 82) or [""]):
                lines.append(("", ("•  " if bullet and i == 0 else "    " if bullet else "") + w))
        lines.append(("", ""))
    per_page = 52
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[]]
    objs = []  # 1 catalog, 2 pages, 3 font, 4 bold font, then (page, content) pairs

    def add(s):
        objs.append(s)
        return len(objs)

    add("<< /Type /Catalog /Pages 2 0 R >>")
    add("")  # the pages object, filled in below
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    kids = []
    for n, page in enumerate(pages):
        y, ops = 800, ["BT"]
        for kind, ln in page:
            size = 15 if kind == "title" else 10
            ops.append(f"/{'F2' if kind == 'title' else 'F1'} {size} Tf 1 0 0 1 56 {y} Tm ({_esc(ln)}) Tj")
            y -= 22 if kind == "title" else 14.5
        ops.append(f"/F1 8 Tf 1 0 0 1 56 30 Tm (Made-up exercise document  -  page {n + 1} of {len(pages)}) Tj")
        ops.append("ET")
        stream = "\n".join(ops).encode("cp1252", "replace")
        c = add(f"<< /Length {len(stream)} >>\nstream\n" + stream.decode("cp1252") + "\nendstream")
        kids.append(add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {c} 0 R "
                        "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>"))
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>"
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n{o}\nendobj\n".encode("cp1252", "replace"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info << /Title ({_esc(title)}) >> >>\n"
              f"startxref\n{xref}\n%%EOF\n".encode("cp1252", "replace"))
    return out.getvalue()


def xlsx(sheets):
    """sheets: {name: [rows]}, the first row the header."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name[:31])
        for r in rows:
            ws.append(r)
        for c in ws[1]:
            c.font = Font(bold=True)
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = min(40, max(10, *(len(str(c.value or "")) + 2 for c in col)))
    wb.properties.created = wb.properties.modified = FIXED
    buf = io.BytesIO()
    wb.save(buf)
    return steady_zip(buf.getvalue())


def docx(title, md, author=None):
    """A Word file; author None = written with the Assistant, as the story says of some."""
    return steady_zip(docx_out.build(md, title) if author is None else docx_out.build(md, title, creator=author))


FIXED = datetime.datetime(2031, 1, 1)


def steady_zip(data):
    """The same zip with every entry dated FIXED: the same document gives the same bytes (and
    sha256) on every build, so the frozen AI readings of it (ops/demo/frozen.py) still match."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            z = zipfile.ZipInfo(info.filename, date_time=FIXED.timetuple()[:6])
            z.compress_type, z.external_attr = zipfile.ZIP_DEFLATED, info.external_attr
            body = src.read(info.filename)
            if info.filename == "docProps/core.xml":  # openpyxl stamps the time of saving
                body = re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>2031-01-01T00:00:00Z", body)
            dst.writestr(z, body)
    return out.getvalue()


TYPES = {"pdf": "application/pdf",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "md": "text/markdown", "txt": "text/plain"}


def make(spec):
    """A document from its spec in the content files: {name, title, text} for a PDF / Word /
    Markdown file, {name, sheets} for a spreadsheet. Returns (name, content type, bytes)."""
    name = spec["name"]
    ext = name.rsplit(".", 1)[-1].lower()
    if ext == "xlsx":
        data = xlsx(spec["sheets"])
    elif ext == "pdf":
        data = pdf(spec.get("title") or name, spec.get("text", ""))
    elif ext == "docx":
        data = docx(spec.get("title") or name, spec.get("text", ""), spec.get("author"))
    else:
        data = spec.get("text", "").encode()
    return name, TYPES.get(ext, "application/octet-stream"), data


def silent_wav(seconds=1.0, rate=8000):
    """A short silence, as a WAV file (a recording's audio in the seed)."""
    import wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(1)
        w.setframerate(rate)
        w.writeframes(b"\x80" * int(rate * seconds))
    return buf.getvalue()
