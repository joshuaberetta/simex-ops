"""The text of the files in SimexOS Mail, for search (PRODUCT-482: a search finds a message by what
its attachment says).

A FileText per file content: by sha256 for a file a Mail holds itself, by the inject Attachment's
id for an inject document a Mail only links to. Read in code, never by a model: ops/docscan.py
(Word, PowerPoint, Excel, OpenDocument, text) and, for PDFs, the Library's reader (ops/kb.py,
pypdf). Files are untrusted: every read is capped and a file that can't be read is kept as
status "none" or "failed", never raised. Filled a few at a time by tick() in the scheduler's files
thread (run_scheduler.files_loop: never in a request, and never in the loop that delivers the
injects, as one slow file would hold them up), files sent before it existed included. A file's row
is written before it is read, so one that kills the worker is not read again at every start.

The text is never shown, only matched (ops/mail_search.py), and always through the viewer's own
mails: a FileText says nothing about where its file is.
"""
import logging
import time

from django.db.models import Q

from . import docscan
from .models import Attachment, FileText, MailAttachment

log = logging.getLogger(__name__)

MAX_CHARS = 200_000  # text kept of one file
MAX_BYTES = 30 * 1024 * 1024  # a larger file isn't read
PER_TICK = 8
UNFINISHED = "Reading it never finished."


def extract(filename, content_type, data):
    """(status, text, note) of a file's bytes."""
    data = bytes(data or b"")
    if not data:
        return "none", "", "Not stored."
    if len(data) > MAX_BYTES:
        return "none", "", "Too large to read."
    if data.startswith(b"%PDF") or docscan.ext(filename) == ".pdf":
        from . import kb
        try:
            text = kb._pdf_text(data)
        except Exception as ex:  # a damaged or protected PDF
            return "none", "", f"Not read ({type(ex).__name__})."[:300]
        text = (text or "").strip()
        return ("done", text[:MAX_CHARS], "") if text else ("none", "", "No text (perhaps scanned pages).")
    doc = docscan.read(filename, content_type, data)
    if doc.kind == "text" and doc.text:
        return "done", doc.text[:MAX_CHARS], ""
    return "none", "", (doc.note or "")[:300]


def _todo(limit):
    """[(sha256, attachment id, a MailAttachment to read)] of files without a FileText."""
    files = MailAttachment.objects.filter(cid="")
    have_sha = FileText.objects.exclude(sha256="").values("sha256")
    have_att = FileText.objects.filter(attachment_id__isnull=False).values("attachment_id")
    out = []
    own = (files.filter(attachment__isnull=True).exclude(sha256="").exclude(sha256__in=have_sha)
           .filter(Q(blob__isnull=False) | Q(data__isnull=False)).order_by("-id"))
    seen = set()
    for f in own.only("id", "sha256", "filename", "content_type", "blob_id").iterator():
        if f.sha256 not in seen:
            seen.add(f.sha256)
            out.append((f.sha256, None, f))
        if len(out) >= limit:
            return out
    linked = files.filter(attachment__isnull=False).exclude(attachment_id__in=have_att).order_by("-attachment_id")
    for aid in linked.values_list("attachment_id", flat=True).distinct()[:limit - len(out)]:
        out.append(("", aid, None))
    return out


IDLE_SECONDS = 60  # once nothing is left to read, look again only this often
_idle = {}  # per sandbox (ops/demo/; None outside the demo): idle until


def tick(limit=PER_TICK, force=False):
    """Reads up to limit files that have no text yet. Returns how many."""
    from . import demo
    now, key = time.monotonic(), demo.current.get()
    if not force and now < _idle.get(key, 0.0):
        return 0
    todo = _todo(limit)
    if not todo:
        _idle[key] = now + IDLE_SECONDS
        return 0
    n = 0
    for sha, aid, f in todo:
        a = Attachment.objects.filter(pk=aid).first() if aid is not None else f
        if a is None:
            continue
        # The row first: a file that takes the worker down while being read is then left alone.
        row = FileText.objects.create(sha256=sha, attachment_id=aid, status="failed", note=UNFINISHED)
        try:
            status, text, note = extract(a.filename, a.content_type, a.content())
        except Exception as ex:  # the store unreachable, or a reader's bug: kept, so it isn't read forever
            log.exception("file text failed")
            status, text, note = "failed", "", type(ex).__name__
        row.status, row.text, row.note = status, text, note
        row.save()
        n += 1
    return n


def matching(term):
    """A Q on MailAttachment: the files whose text contains term (case-insensitive)."""
    hits = FileText.objects.filter(status="done", text__icontains=term)
    return (Q(sha256__in=hits.exclude(sha256="").values("sha256"))
            | Q(attachment_id__in=hits.filter(attachment_id__isnull=False).values("attachment_id")))
