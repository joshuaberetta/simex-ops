"""The teams' Drive (ops/drive.py, views_drive.py): a shared space per team, its versions and
products; teams never cross; ExCon reads it read-only and comments; it is in the Files lists,
SimexOS AI's document readings, backups and Start afresh."""

from django.core.files.uploadedfile import SimpleUploadedFile

from ops import backup, conf, drive, reset
from ops.models import DocumentAnalysis, DriveComment, DriveFile, DriveFolder, DriveVersion, MailAction, Team
from ops.tests.test_leaders import leader
from ops.tests.test_ops import participant

PDF = b"%PDF-1.7 sitrep one"
PDF2 = b"%PDF-1.7 sitrep two"


def up(c, name="Sitrep 1.pdf", data=PDF, base="/inbox", **extra):
    return c.post(f"{base}/drive/act/", {"op": "upload", "files": [SimpleUploadedFile(name, data, content_type="application/pdf")],
                                          "next": f"{base}/drive/", **extra})


def test_a_team_shares_its_drive_with_versions(excon):
    pa, pa2 = participant("a"), participant("a", "Ana")
    assert pa.get("/inbox/drive/").status_code == 200
    assert up(pa).status_code == 302
    f = DriveFile.objects.get()
    assert f.team.code == "a" and f.created_by == pa.person and f.versions.count() == 1
    # The same name again, by a teammate from their own mailbox: a new version of the same file.
    up(pa2, data=PDF2, base="/inbox/me")
    assert DriveFile.objects.count() == 1 and f.versions.count() == 2
    f.refresh_from_db()
    assert f.updated_by == pa2.person and f.current().content() == PDF2
    assert DriveVersion.objects.filter(file=f).order_by("id").first().content() == PDF  # the old one kept
    page = pa.get("/inbox/drive/").content.decode()
    assert "Sitrep 1.pdf" in page and "v2" in page
    assert pa.get(f"/inbox/drive/v/{f.current().id}/").content == PDF2
    # A new version from the file's page keeps its name, whatever the upload is called.
    pa.post("/inbox/drive/act/", {"op": "upload", "file": f.id, "note": "Figures updated",
                                  "files": [SimpleUploadedFile("draft-final.pdf", b"%PDF v3")], "next": f"/inbox/drive/f/{f.id}/"})
    assert f.versions.count() == 3 and DriveFile.objects.count() == 1
    detail = pa.get(f"/inbox/drive/f/{f.id}/").content.decode()
    assert "Figures updated" in detail and "uploaded as “draft-final.pdf”" in detail
    assert MailAction.objects.filter(action="drive_upload", person=pa.person).exists()


def test_folders_products_trash(excon):
    pa = participant("a")
    pa.post("/inbox/drive/act/", {"op": "folder", "name": "Assessments", "next": "/inbox/drive/"})
    folder = DriveFolder.objects.get()
    up(pa, "MIRA.docx", b"PK..", folder=folder.id)
    f = DriveFile.objects.get()
    assert f.folder == folder
    assert "MIRA.docx" not in pa.get("/inbox/drive/").content.decode()  # it's in the folder
    assert "MIRA.docx" in pa.get(f"/inbox/drive/?folder={folder.id}").content.decode()
    pa.post("/inbox/drive/act/", {"op": "product", "kind": "file", "id": f.id, "on": "1", "next": "/inbox/drive/"})
    f.refresh_from_db()
    assert f.product and f.product_by == pa.person
    assert "MIRA.docx" in pa.get("/inbox/drive/?view=products").content.decode()
    pa.post("/inbox/drive/act/", {"op": "rename", "kind": "file", "id": f.id, "name": "MIRA report.docx", "next": "/inbox/drive/"})
    pa.post("/inbox/drive/act/", {"op": "move", "kind": "file", "id": f.id, "folder": "", "next": "/inbox/drive/"})
    f.refresh_from_db()
    assert f.name == "MIRA report.docx" and f.folder is None
    link = f'href="/inbox/drive/f/{f.id}/"'
    pa.post("/inbox/drive/act/", {"op": "trash", "kind": "file", "id": f.id, "next": "/inbox/drive/"})
    assert link not in pa.get("/inbox/drive/").content.decode()
    assert link in pa.get("/inbox/drive/?view=trash").content.decode()
    pa.post("/inbox/drive/act/", {"op": "restore", "kind": "file", "id": f.id, "next": "/inbox/drive/"})
    assert link in pa.get("/inbox/drive/").content.decode()
    r = pa.post("/inbox/drive/act/", {"op": "folder", "name": "assessments", "next": "/inbox/drive/"}, follow=True)
    assert "already a folder" in r.content.decode() and DriveFolder.objects.count() == 1


def test_teams_never_cross(excon):
    pa, pb = participant("a"), participant("b")
    up(pa)
    f = DriveFile.objects.get()
    v = f.current()
    assert pb.get(f"/inbox/drive/f/{f.id}/").status_code == 404
    assert pb.get(f"/inbox/drive/v/{v.id}/").status_code == 404
    assert "Sitrep 1.pdf" not in pb.get("/inbox/drive/").content.decode()
    r = pb.post("/inbox/drive/act/", {"op": "trash", "kind": "file", "id": f.id, "next": "/inbox/drive/"})
    assert r.status_code == 404 and DriveFile.objects.get().deleted_at is None
    r = pb.post("/inbox/drive/act/", {"op": "upload", "file": f.id, "files": [SimpleUploadedFile("x.pdf", b"x")]})
    assert r.status_code == 404 and f.versions.count() == 1


def test_the_leader_shares_it_and_the_desk_has_none(excon):
    from ops.tests.test_desk import desk_client
    pa = participant("a")
    tl = leader("a")
    up(pa)
    assert "Sitrep 1.pdf" in tl.get("/inbox/drive/").content.decode()
    up(tl, "Plan.pdf", b"%PDF plan")
    assert DriveFile.objects.filter(team__code="a").count() == 2
    assert desk_client().get("/inbox/desk/drive/").status_code == 404


def test_excon_reads_read_only_and_comments(excon):
    pa = participant("a")
    up(pa)
    f = DriveFile.objects.get()
    ta = Team.objects.get(code="a")
    page = excon.get(f"/inbox/as/{ta.id}/drive/f/{f.id}/").content.decode()
    assert "Sitrep 1.pdf" in page and "Upload a new version" not in page and "Show it to the team too" in page
    assert excon.post(f"/inbox/as/{ta.id}/drive/act/", {"op": "trash", "kind": "file", "id": f.id}).status_code in (403, 404)
    excon.post(f"/drive/comment/{f.id}/", {"body": "Good structure; add the access constraints."})
    excon.post(f"/drive/comment/{f.id}/", {"body": "Shared: please add a map.", "team_sees": "1"})
    assert DriveComment.objects.count() == 2
    team_page = pa.get(f"/inbox/drive/f/{f.id}/").content.decode()
    assert "please add a map" in team_page and "access constraints" not in team_page  # ExCon-only stays ExCon's
    assert "ExCon only" in excon.get(f"/inbox/as/{ta.id}/drive/f/{f.id}/").content.decode()
    lst = excon.get("/drive/").content.decode()
    assert "Team A" in lst or ta.name in lst
    assert pa.get("/drive/").status_code in (302, 403)  # ExCon's list: not for participants


def test_files_lists_readings_backup_and_reset(excon, settings):
    pa = participant("a")
    up(pa)
    f = DriveFile.objects.get()
    ta = Team.objects.get(code="a")
    rows = excon.get("/files/").context["groups"]
    assert "Sitrep 1.pdf" in [r["filename"] for _, rs, _ in rows for r in rs]
    assert excon.get(f"/files/get/d/{f.current().id}/").content == PDF
    from ops import ai_docs
    assert (ta.id, f.current().sha256) in {(t, s) for t, s, _ in ai_docs.team_files()}
    conf.put("ai_enabled", "1")
    ai_docs.discover()
    d = DocumentAnalysis.objects.get(team=ta)
    assert d.drive_version_id == f.current().id and d.file().content() == PDF
    data = backup.export()
    assert any(o.get("model") == "ops.drivefile" for o in data["objects"])
    reset.start_afresh()
    assert not DriveFile.objects.exists() and not DriveFolder.objects.exists()


def test_off_switch(excon):
    conf.put("drive_enabled", "0")
    pa = participant("a")
    assert pa.get("/inbox/drive/").status_code == 404
    assert drive.enabled() is False
