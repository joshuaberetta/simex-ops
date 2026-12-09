"""Previews of attachments and files in the browser (PRODUCT-483): SimexOS Mail's attachments
(views_inbox.mail_file), the Drive's versions (views_drive.download) and the Files lists
(views_files._serve), each at its download address with ?preview=1, only once asked (a click:
nothing loads ahead, light mode included).

These are untrusted files, so the type served is sniffed from the bytes, never taken from the
name or what the uploader's browser said, and never HTML:
- a PDF (it starts with %PDF-) as application/pdf, inline, for the browser's own viewer;
- a picture (richtext.image_type: PNG, JPEG, GIF, WebP) as itself, inline;
- anything else docscan can read (Word, Excel, PowerPoint, OpenDocument, text, CSV, and a PDF's
  text with ?preview=text) as our own page of its text, escaped;
- otherwise a page saying there is no preview.
Every answer carries nosniff and a sandboxing CSP (the iframe of a PDF can't have a sandbox
attribute: Chrome's viewer refuses to run in one, but runs under the header's sandbox)."""

import re

from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header

from . import docscan, richtext

# What the attachment chips and file pages offer a preview for, by the file's name (the
# bytes decide what is actually served).
PDF_EXT = {".pdf"}
IMAGE_EXT = set(docscan.IMAGES)
TEXT_EXT = {".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".txt", ".md", ".csv", ".tsv", ".json"}

CSP = "sandbox; default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; frame-ancestors 'self'"


def kind(filename):
    """pdf | image | text | "" (no preview offered) for a file's name."""
    e = docscan.ext(filename)
    if e in PDF_EXT:
        return "pdf"
    if e in IMAGE_EXT:
        return "image"
    if e in TEXT_EXT:
        return "text"
    return ""


def wanted(request):
    return bool(request.GET.get("preview"))


def is_pdf(data):
    return bytes(data[:5]) == b"%PDF-"


def _pdf_doc(data):
    """A PDF's text (pypdf, as the Library reads it), for phones whose browser shows no PDF in a page."""
    from .kb import _pdf_text
    try:
        text = _pdf_text(data) if len(data) <= docscan.MAX_PDF else ""
    except Exception:  # damaged, encrypted or too long: no text, said so
        return docscan.Doc("none", note="The text of this PDF could not be read here.")
    return docscan._finish(text, {})


def _secure(resp):
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Content-Security-Policy"] = CSP
    resp["X-Frame-Options"] = "SAMEORIGIN"
    resp["Referrer-Policy"] = "no-referrer"
    resp["Cache-Control"] = "private, max-age=3600"
    return resp


def respond(request, data, filename):
    """The preview of a file's bytes (see the module's notes)."""
    data = bytes(data or b"")
    name = re.sub(r"[\r\n]+", " ", filename or "file")
    as_text = request.GET.get("preview") == "text"
    if is_pdf(data) and not as_text:
        resp = HttpResponse(data, content_type="application/pdf")
        resp["Content-Disposition"] = content_disposition_header(False, name)
        return _secure(resp)
    shown = richtext.image_type(data)
    if shown:
        resp = HttpResponse(data, content_type=shown)
        resp["Content-Disposition"] = content_disposition_header(False, name)
        return _secure(resp)
    pdf = is_pdf(data)
    doc = _pdf_doc(data) if pdf else docscan.read(name, "", data)
    html = render_to_string("ops/preview_text.html", {
        "name": name, "doc": doc, "pdf": pdf, "text": doc.text if doc.kind == "text" else ""})
    return _secure(HttpResponse(html, content_type="text/html; charset=utf-8"))
