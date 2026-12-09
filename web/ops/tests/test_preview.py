"""Previews of attachments and files in the browser (ops/preview.py, PRODUCT-483): sniffed types
only, never the file as HTML, a sandboxing CSP; a participant's preview is an Event `preview`
(the message read), never in read-only views, saved ahead or from the Files lists; the Drive's
a MailAction; nothing loads before it is asked for."""

import io
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile

from ops import conf
from ops.models import DriveFile, Event, Mail, MailAction, MailAttachment, Message
from ops.tests.test_desk import desk_client, setup
from ops.tests.test_leaders import leader
from ops.tests.test_ops import deliver_now, participant

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


def pdf(text="HELLO PDF"):
    """A small, valid one-page PDF (pypdf reads its text)."""
    s = b"BT /F1 24 Tf 20 100 Td (%s) Tj ET" % text.encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(s) + s + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs):
        offs.append(len(out))
        out += b"%d 0 obj\n" % (i + 1) + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)


def docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml",
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
                   f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def _inbox(excon):
    setup(excon)
    deliver_now("3-13")
    pa = participant("a")
    return pa, Mail.objects.get(team__code="a", owner=None, folder="inbox")


def _secure(r):
    assert r["X-Content-Type-Options"] == "nosniff"
    assert r["Content-Security-Policy"].startswith("sandbox; default-src 'none'")


def test_a_pdf_a_picture_and_a_document_preview_as_what_they_are(excon):
    pa, got = _inbox(excon)
    p = MailAttachment.objects.create(mail=got, filename="sitrep.pdf", content_type="application/pdf", size=1, data=pdf())
    i = MailAttachment.objects.create(mail=got, filename="map.png", content_type="image/png", size=1, data=PNG)
    d = MailAttachment.objects.create(mail=got, filename="plan.docx", content_type="text/html", size=1,
                                      data=docx("Water &amp; sanitation &lt;script&gt;alert(1)&lt;/script&gt;"))
    r = pa.get(f"/inbox/file/{p.id}/?preview=1")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf" and r["Content-Disposition"].startswith("inline")
    _secure(r)
    r = pa.get(f"/inbox/file/{i.id}/?preview=1")
    assert r["Content-Type"] == "image/png" and r.content == PNG
    _secure(r)
    r = pa.get(f"/inbox/file/{d.id}/?preview=1")
    html = r.content.decode()
    assert r["Content-Type"].startswith("text/html") and "Water &amp; sanitation" in html
    assert "<script>" not in html and "&lt;script&gt;" in html  # the file's text, escaped
    _secure(r)
    # A PDF's text, for phones: pypdf reads it.
    assert "HELLO PDF" in pa.get(f"/inbox/file/{p.id}/?preview=text").content.decode()
    # The download is unchanged.
    r = pa.get(f"/inbox/file/{p.id}/")
    assert r["Content-Type"] == "application/octet-stream" and r["Content-Disposition"].startswith("attachment")


def test_html_or_a_disguised_file_is_never_served_as_itself(excon):
    pa, got = _inbox(excon)
    evil = b"<html><script>alert(document.cookie)</script><p>hi</p></html>"
    for name in ("evil.pdf", "evil.png", "evil.html", "evil.svg"):
        a = MailAttachment.objects.create(mail=got, filename=name, content_type="text/html", size=1, data=evil)
        r = pa.get(f"/inbox/file/{a.id}/?preview=1")
        assert r.status_code == 200 and r["Content-Type"] == "text/html; charset=utf-8"
        assert b"<script>" not in r.content and b"alert" not in r.content.split(b"<pre>")[0]
        _secure(r)
    svg = MailAttachment.objects.create(mail=got, filename="x.svg", content_type="image/svg+xml", size=1,
                                        data=b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>')
    r = pa.get(f"/inbox/file/{svg.id}/?preview=1")
    assert "svg" not in r["Content-Type"] and b"<svg" not in r.content and b"No preview" in r.content


def test_a_participants_preview_is_a_read_never_in_read_only_views(excon):
    pa, got = _inbox(excon)
    a = MailAttachment.objects.create(mail=got, filename="sitrep.pdf", content_type="application/pdf", size=1, data=pdf())
    pa.get(f"/inbox/file/{a.id}/?preview=1", HTTP_X_SIMEX_PREFETCH="1")  # saved ahead: nobody looked
    assert not Event.objects.filter(type="preview").exists()
    pa.get(f"/inbox/file/{a.id}/?preview=1")
    e = Event.objects.get(type="preview")
    assert e.person == pa.person and e.link == "sitrep.pdf" and e.message_id == got.message_id
    assert Message.objects.get(pk=got.message_id).opened_at is not None
    assert not Event.objects.filter(type="download").exists()  # a preview is no download
    # Read-only readers: ExCon, the desk, the team's leader in the team inbox.
    excon.get(f"/inbox/as/{got.team_id}/file/{a.id}/?preview=1")
    desk_client().get(f"/inbox/as/{got.team_id}/file/{a.id}/?preview=1")
    lead = leader("a")
    assert lead.get(f"/inbox/team/file/{a.id}/?preview=1").status_code == 200
    assert Event.objects.filter(type="preview").count() == 1
    # Another team never.
    assert participant("b").get(f"/inbox/file/{a.id}/?preview=1").status_code == 404
    # The person's activity lists it.
    from ops import activity
    assert any(i["text"] == "Previewed sitrep.pdf" for i in activity.timeline(pa.person))


def test_previews_come_from_here_even_with_spaces_redirects(excon, monkeypatch):
    from django.http import HttpResponseRedirect

    from ops import blobstore
    pa, got = _inbox(excon)
    a = MailAttachment.objects.create(mail=got, filename="sitrep.pdf", content_type="application/pdf", size=1, data=pdf())
    monkeypatch.setattr(blobstore, "redirect", lambda *a, **k: HttpResponseRedirect("https://spaces.example/x"))
    assert pa.get(f"/inbox/file/{a.id}/").status_code == 302  # a download goes to Spaces
    r = pa.get(f"/inbox/file/{a.id}/?preview=1")  # a preview never: its headers are ours
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"


def test_the_thread_offers_a_preview_that_loads_nothing_before_asked(excon):
    pa, got = _inbox(excon)
    a = MailAttachment.objects.create(mail=got, filename="sitrep.pdf", content_type="application/pdf", size=1, data=pdf())
    z = MailAttachment.objects.create(mail=got, filename="data.zip", content_type="application/zip", size=1, data=b"PK")
    html = pa.get(f"/inbox/t/{got.thread}/").content.decode()
    assert f'data-preview="/inbox/file/{a.id}/" data-preview-kind="pdf"' in html
    assert f'data-preview="/inbox/file/{z.id}/"' not in html  # no preview offered for a zip
    assert "preview.js" in html and "<iframe" not in html and "?preview=" not in html
    assert not Event.objects.filter(type="preview").exists()


def test_drive_and_files_lists_preview(excon):
    pa = participant("a")
    pa.post("/inbox/drive/act/", {"op": "upload", "files": [SimpleUploadedFile("Plan.docx", docx("Our plan"))],
                                  "next": "/inbox/drive/"})
    f = DriveFile.objects.get()
    v = f.current()
    page = pa.get(f"/inbox/drive/f/{f.id}/").content.decode()
    assert f'data-preview="/inbox/drive/v/{v.id}/"' in page
    r = pa.get(f"/inbox/drive/v/{v.id}/?preview=1")
    assert "Our plan" in r.content.decode()
    _secure(r)
    assert MailAction.objects.filter(action="drive_preview", person=pa.person).count() == 1
    assert not MailAction.objects.filter(action="drive_download").exists()
    assert participant("b").get(f"/inbox/drive/v/{v.id}/?preview=1").status_code == 404
    # ExCon's Files list: a preview link, no Event.
    conf.put("drive_enabled", "1")
    page = excon.get("/files/").content.decode()
    assert f'data-preview="/files/get/d/{v.id}/" data-preview-kind="text"' in page
    r = excon.get(f"/files/get/d/{v.id}/?preview=1")
    assert r.status_code == 200 and "Our plan" in r.content.decode()
    assert not Event.objects.exists()
