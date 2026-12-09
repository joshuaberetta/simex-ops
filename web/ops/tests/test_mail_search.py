"""SimexOS Mail's search (ops/mail_search.py, PRODUCT-482): operators, the advanced search panel,
the text of attached files (ops/file_text.py), highlighting, and the search carried by the
thread view's neighbours and back link; always within the viewer's own mailbox."""

import io
import zipfile
from datetime import date, datetime, timedelta

from django.utils import timezone

from ops import file_text, mail_search, simclock
from ops.mail_search import parse, parse_date
from ops.models import FileText, MailAction, Mail, MailAttachment, MailLabel, ThreadLabel, Team
from ops.tests.test_desk import desk_client
from ops.tests.test_leaders import leader, setup_exercise
from ops.tests.test_ops import deliver_now, participant
from ops.tests.test_personal import send


# --- the parser -------------------------------------------------------------------------------

def test_parse_words_phrases_and_operators():
    q = parse('road "convoy status" from:"Jane Doe" to:cnn subject:budget label:Follow-up has:file is:unread '
              'is:starred after:2026-03-05 before:6/3/2026 answered:no')
    assert q.words == ["road", "convoy status"]
    assert q.frm == ["Jane Doe"] and q.to == ["cnn"] and q.subject == ["budget"] and q.labels == ["Follow-up"]
    assert q.has_file and q.unread is True and q.starred is True and q.answered is False
    assert q.after == date(2026, 3, 5) and q.before == date(2026, 3, 6)  # day first
    assert q.errors == [] and q.active
    assert q.highlights() == ["convoy status", "budget", "road"]  # longest first


def test_parse_keeps_unknown_operators_as_words_and_reports_bad_values():
    q = parse("meet at 10:30 http://x.org/a note:this")
    assert q.words == ["meet", "at", "10:30", "http://x.org/a", "note:this"]
    q = parse("is:important has:link after:yesterday answered:maybe from:")
    assert not q.active and len(q.errors) == 4
    assert parse("is:read is:unstarred answered:yes").unread is False
    assert parse("is:unstarred").starred is False and parse("answered:yes").answered is True
    assert parse("HAS:Attachment FROM:me").has_file and parse("FROM:me").frm == ["me"]
    assert not parse("").active and not parse("   ").active
    assert len(parse(" ".join(f"w{i}" for i in range(40))).words) == mail_search.MAX_TERMS


def test_parse_date_forms():
    assert parse_date("2026-03-05") == parse_date("2026/3/5") == parse_date("5/3/2026") == parse_date("5.3.2026") \
        == date(2026, 3, 5)
    assert parse_date("2026-02-30") is None and parse_date("March 5") is None and parse_date("") is None


def test_compose_and_form_round_trip():
    GET = {"s_words": 'road "convoy status"', "s_from": "Jane Doe", "s_to": "", "s_subject": "budget",
           "s_label": "Follow up", "s_file": "1", "s_unread": "1", "s_answered": "no", "s_after": "2026-03-05",
           "s_before": "bogus"}
    q = mail_search.compose(GET)
    assert q == 'road "convoy status" from:"Jane Doe" subject:budget label:"Follow up" has:file is:unread answered:no after:2026-03-05'
    form = parse(q).form()
    assert form["words"] == 'road "convoy status"' and form["from"] == "Jane Doe" and form["label"] == "Follow up"
    assert form["has_file"] and form["unread"] and not form["starred"] and form["answered"] == "no"
    assert form["after"] == "2026-03-05" and form["before"] == ""
    assert mail_search.compose({}) == ""


def test_snippet_shows_the_words_around_a_match_far_in():
    from ops.templatetags.ops import snippet_at
    body = "Intro " * 60 + "the convoy leaves at dawn " + "tail " * 50
    s = snippet_at(body, ["convoy"])
    assert s.startswith("…") and "convoy" in s and len(s) <= 142
    assert snippet_at("Short body with convoy", ["convoy"]) == "Short body with convoy"
    assert snippet_at(body, []) == snippet_at(body, ["absent"]) and snippet_at(body, []).startswith("Intro")


# --- in the mailboxes -------------------------------------------------------------------------

def rows(page):
    return [r["thread"] for r in page.context["rows"]]


def mail(team, owner=None, folder="inbox", **kw):
    kw.setdefault("subject", "Note")
    kw.setdefault("body", "")
    kw.setdefault("from_name", "UNDAC")
    kw.setdefault("from_addr", "undac@simex.kobolabs.dev")
    return Mail.objects.create(team=team, owner=owner, folder=folder, **kw)


def docx(text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return buf.getvalue()


def test_search_by_operators_in_the_team_inbox(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")
    road = mail(ta, subject="Road status", body="The convoy is held at Garissa.", from_name="Logistics Cluster",
                from_addr="log@cluster.org", to_label="Team A <a@x>")
    budget = mail(ta, subject="Budget", body="Numbers attached.", from_name="OCHA", from_addr="ocha@un.org", starred=True)
    MailAttachment.objects.create(mail=budget, filename="budget.xlsx", data=b"x")
    sent = mail(ta, folder="sent", subject="Re: Road status", body="Thanks", thread=road.thread, from_name="Team A",
                to_label="Logistics Cluster <log@cluster.org>", read_at=timezone.now())
    Mail.objects.filter(pk=budget.pk).update(read_at=timezone.now())
    other = mail(Team.objects.get(code="b"), subject="Road status", body="convoy")  # never found from team A
    assert set(rows(pa.get("/inbox/?q=convoy"))) == {road.thread}
    assert rows(pa.get("/inbox/?q=garissa+convoy")) == [road.thread]  # every word
    assert rows(pa.get("/inbox/?q=garissa+budget")) == []
    assert rows(pa.get('/inbox/?q="held at garissa"')) == [road.thread]
    assert rows(pa.get("/inbox/?q=from:ocha")) == [budget.thread]
    assert rows(pa.get('/inbox/?q=from:"logistics cluster"')) == [road.thread]
    assert rows(pa.get("/inbox/?q=from:ocha+from:logistics")) and len(rows(pa.get("/inbox/?q=from:ocha+from:logistics"))) == 2
    assert rows(pa.get("/inbox/?q=to:cluster")) == [road.thread]  # the team's answer
    assert rows(pa.get("/inbox/?q=from:me")) == [road.thread]
    assert rows(pa.get("/inbox/?q=subject:budget")) == [budget.thread]
    assert rows(pa.get("/inbox/?q=has:file")) == [budget.thread]
    assert rows(pa.get("/inbox/?q=budget.xlsx")) == [budget.thread]  # a file's name
    assert rows(pa.get("/inbox/?q=is:starred")) == [budget.thread]
    assert rows(pa.get("/inbox/?q=is:unread")) == [road.thread]
    assert rows(pa.get("/inbox/?q=answered:yes")) == [road.thread]
    assert rows(pa.get("/inbox/?q=answered:no")) == [budget.thread]
    assert other.thread not in rows(pa.get("/inbox/?q=road"))
    # Labels: this mailbox's own only.
    lab = MailLabel.objects.create(team=ta, owner=None, name="Follow up")
    ThreadLabel.objects.create(label=lab, thread=budget.thread)
    theirs = MailLabel.objects.create(team=Team.objects.get(code="b"), owner=None, name="Roads")
    ThreadLabel.objects.create(label=theirs, thread=road.thread)
    assert rows(pa.get("/inbox/?q=label:follow-up")) == [budget.thread]
    page = pa.get("/inbox/?q=label:roads")
    assert rows(page) == []
    # A bad value says so; the search is a MailAction with what was asked.
    page = pa.get("/inbox/?q=is:important+road")
    assert rows(page) == [road.thread] and b"is:important" in page.content and b"isn&#x27;t known" in page.content
    act = MailAction.objects.filter(action="search", person=pa.person).last()
    assert act.detail["q"] == "is:important road" and act.detail["search"] == {"words": ["road"]}


def test_dates_are_simulation_dates_for_members_and_real_for_leaders(excon):
    setup_exercise(excon)
    pa, la = participant("a", "Jane"), leader("a")
    ta = Team.objects.get(code="a")
    real = timezone.now()
    simclock.set_clock(timezone.make_aware(datetime(2035, 5, 20, 9)), 1)
    m = mail(ta, subject="Dated", body="x")
    Mail.objects.filter(pk=m.pk).update(sim_at=timezone.make_aware(datetime(2035, 5, 20, 9)))
    assert rows(pa.get("/inbox/?q=after:2035-05-20")) == [m.thread]
    assert rows(pa.get("/inbox/?q=before:2035-05-20")) == []
    assert rows(pa.get("/inbox/?q=after:2035-05-21")) == []
    page = pa.get("/inbox/?q=before:2035-05-21")
    assert rows(page) == [m.thread] and page.context["search_sim"]
    assert b"the exercise's dates" in page.content
    # The leader's view of the team inbox: real dates.
    today = timezone.localdate(real).isoformat()
    assert rows(la.get(f"/inbox/team/?folder=all&q=after:{today}")) == [m.thread]
    assert rows(la.get("/inbox/team/?folder=all&q=after:2035-05-20")) == []
    assert not la.get("/inbox/team/?q=x").context["search_sim"]


def test_attachment_text_is_searched_within_the_viewers_mailbox_only(excon):
    setup_exercise(excon)
    pa, po = participant("a", "Jane"), participant("a", "Omar")
    ta = Team.objects.get(code="a")
    own = mail(ta, owner=pa.person, subject="My notes", body="see file")
    MailAttachment.objects.create(mail=own, filename="plan.docx", data=docx("Water trucking to Dadaab camp"))
    team = mail(ta, subject="Sitrep", body="attached")
    MailAttachment.objects.create(mail=team, filename="sitrep.txt", content_type="text/plain", data=b"Cholera cases rising in Dadaab")
    assert rows(pa.get("/inbox/me/?q=trucking")) == []  # not read yet
    assert file_text.tick(force=True) == 2 and file_text.tick(force=True) == 0
    assert FileText.objects.filter(status="done").count() == 2
    assert rows(pa.get("/inbox/me/?q=trucking")) == [own.thread]
    assert rows(pa.get("/inbox/me/?q=dadaab")) == [own.thread]  # her own mailbox only
    assert rows(pa.get("/inbox/?q=dadaab")) == [team.thread]  # the team inbox: its own file
    assert rows(po.get("/inbox/me/?q=trucking")) == []  # Omar never finds Jane's file
    assert rows(participant("b", "Bea").get("/inbox/?q=cholera")) == []  # teams never cross
    page = pa.get("/inbox/me/?q=trucking")
    assert b"the text of attached files included" in page.content


def test_inject_documents_are_read_once_by_their_attachment(excon):
    setup_exercise(excon)
    from ops.models import Attachment, Inject
    inj = Inject.objects.get(mel_id="1-15")
    Attachment.objects.create(inject=inj, filename="brief.txt", content_type="text/plain", data=b"Flood levels at Tana river")
    pa = participant("a", "Jane")
    deliver_now("1-15")
    linked = MailAttachment.objects.filter(attachment__isnull=False)
    assert linked.count() >= 2  # the team inbox and members' own
    file_text.tick(force=True)
    assert FileText.objects.filter(attachment_id__isnull=False).count() == len(set(linked.values_list("attachment_id", flat=True)))
    got = Mail.objects.get(team__code="a", owner=None, folder="inbox")
    assert rows(pa.get("/inbox/?q=tana")) == [got.thread]


def test_search_is_carried_by_the_thread_view_and_highlighted(excon):
    setup_exercise(excon)
    pa = participant("a", "Jane")
    ta = Team.objects.get(code="a")
    a = mail(ta, subject="Convoy one", body="The convoy leaves")
    mail(ta, subject="Other", body="nothing")
    b = mail(ta, subject="Convoy two", body="Another convoy")
    page = pa.get("/inbox/?q=convoy")
    assert rows(page) == [b.thread, a.thread]
    assert page.context["fq"] == "&q=convoy" and page.context["hl"] == ["convoy"]
    assert f'/inbox/t/{b.thread}/?folder=inbox&amp;q=convoy'.encode() in page.content
    assert b'id="simex-hl"' in page.content and b'data-fmore' in page.content and b'id="gm-adv"' in page.content
    t = pa.get(f"/inbox/t/{b.thread}/?folder=inbox&q=convoy")
    assert t.context["next_t"] == a.thread and t.context["total"] == 2  # neighbours among the results
    assert b'/inbox/?folder=inbox&amp;q=convoy" title="Back' in t.content
    assert b'id="simex-hl"' in t.content and t.context["q"] == "convoy"
    # The panel's fields become the search box's text, the filters kept.
    r = pa.get("/inbox/?adv=1&folder=inbox&s_from=OCHA&s_file=1&f=unread")
    assert r.status_code == 302 and r["Location"] == "/inbox/?folder=inbox&q=from%3AOCHA+has%3Afile&f=unread"
    # Paging keeps the search once.
    assert b"q=convoy&amp;q=" not in page.content


def test_search_works_on_the_desk_and_in_read_only_views(excon):
    setup_exercise(excon)
    from ops.tests.test_desk import team_writes
    deliver_now("3-13")
    pa = participant("a")
    ta = Team.objects.get(code="a")
    team_writes(pa, ta, "Where is the convoy?")
    d = desk_client()
    assert len(rows(d.get("/inbox/desk/?q=convoy"))) == 1
    assert rows(d.get("/inbox/desk/?q=nothing-like-this")) == []
    assert len(rows(d.get("/inbox/desk/?q=answered:no"))) == 1
    assert not MailAction.objects.filter(action="search", person=d.person).exists()  # the desk's reading isn't logged
    assert len(rows(excon.get(f"/inbox/as/{ta.id}/?q=convoy"))) == 1
    assert rows(excon.get(f"/inbox/as/{Team.objects.get(code='b').id}/?q=convoy")) == []
    la = leader("a")
    assert len(rows(la.get("/inbox/team/?q=convoy"))) == 1
    assert rows(la.get("/inbox/?q=convoy")) == []  # the leader's own mailbox has no such mail
