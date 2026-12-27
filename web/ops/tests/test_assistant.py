"""The Assistant (ops/assistant.py, views_assistant.py): the participants' ChatGPT-style app. What it
may read (released pages of the sites participants can open, the person's own mail, the team's Drive,
the Library documents the team has, files attached), the documents it writes (Word, Drive), the
answer as it streams and Stop, ExCon's settings, figures and transcripts, and the module's walls.
A fake model; nothing here is exercise content."""

import io
import json
import pathlib
import re
import zipfile
from types import SimpleNamespace as NS

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from ops import ai, assistant, conf, docscan, docx_out, kb, reset
from ops.models import (AiCall, AssistantChat, AssistantFile, AssistantTurn, DriveFile, Mail, MailAction, Site, Team,
                        WebPage)
from ops.tests.test_leaders import leader, setup_exercise
from ops.tests.test_ops import participant
from ops.tests.test_suggest import DOCS, bundle

FETCH = {"x-requested-with": "fetch"}


def _usage():
    return NS(input_tokens=400, output_tokens=60, cache_read_input_tokens=0, cache_creation_input_tokens=0)


class Fake:
    """A fake model playing steps: a list of (tool, input) (or a callable giving one), or a str
    for the final answer."""

    def __init__(self, steps):
        self.steps, self.calls = steps, []
        self.messages = NS(create=self.create)
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append(json.loads(json.dumps(kw, default=str)))
        step = self.steps[min(len(self.calls), len(self.steps)) - 1]
        step = step() if callable(step) else step
        if isinstance(step, str):
            return NS(model=kw["model"], stop_reason="end_turn", usage=_usage(), content=[NS(type="text", text=step)])
        content = [NS(type="tool_use", id=f"t{len(self.calls)}{i}", name=n, input=inp) for i, (n, inp) in enumerate(step)]
        return NS(model=kw["model"], stop_reason="tool_use", usage=_usage(), content=content)


@pytest.fixture
def on():
    conf.put("ai_enabled", "1")
    conf.put("assistant_enabled", "1")
    assistant.RUN_INLINE = True
    yield
    assistant.RUN_INLINE = False


def world(excon):
    setup_exercise(excon)
    kb.apply(kb.read_bundle(bundle(DOCS)))
    site = Site.objects.create(key="gov", name="Government portal", password="open", active=True)
    page = WebPage.objects.create(site=site, path="news/bridge/", title="Zorba bridge closed", kind="post",
                                  text="The Zorba bridge is closed to traffic until further notice.")
    WebPage.objects.create(site=site, path="news/draft/", title="Zorba draft", status="draft", text="Zorba secret plan.")
    WebPage.objects.create(site=site, path="news/later/", title="Zorba later", release_serial="9-99", text="Zorba later news.")
    closed = Site.objects.create(key="excon", name="ExCon only", password="", active=True)
    WebPage.objects.create(site=closed, path="x/", title="Zorba hidden", text="Zorba hidden page.")
    ta, tb = Team.objects.get(code="a"), Team.objects.get(code="b")
    pa = participant("a", "Jane")
    mine = Mail.objects.create(team=ta, owner=None, folder="inbox", thread="m1", subject="Zorba assessment",
                               body="Please assess Zorba by noon.", from_name="Ministry")
    other = Mail.objects.create(team=tb, owner=None, folder="inbox", thread="m2", subject="Zorba for B",
                                body="Team B's Zorba mail.", from_name="Ministry")
    return NS(site=site, page=page, ta=ta, tb=tb, pa=pa, mine=mine, other=other)


def test_off_until_excon_turns_it_on(excon):
    w = world(excon)
    conf.put("ai_enabled", "1")
    assert w.pa.get("/assistant/").status_code == 403
    assert b'href="/assistant/"' not in w.pa.get("/inbox/").content
    r = excon.post("/assistants/settings/", {"assistant_enabled": "1", "assistant_web": "1", "assistant_mail": "1",
                                              "teams": [str(t.id) for t in Team.objects.all()], "sites": ["gov"],
                                              "assistant_model": "fast", "assistant_daily": "3",
                                              "assistant_prompt": "Be brief."})
    assert r.status_code == 302
    assert conf.get("assistant_teams") == "" and conf.get("assistant_sites") == "" and conf.get("assistant_daily") == "3"
    assert conf.get("assistant_drive") == "0" and conf.get("assistant_model") == "fast"
    ai.set_client(Fake(["x"]))  # an AI provider
    assert b'href="/assistant/"' in w.pa.get("/inbox/").content
    page = w.pa.get("/assistant/")
    assert page.status_code == 200 and b"ExCon can read your chats" in page.content
    # one team only: Team B goes without
    excon.post("/assistants/settings/", {"assistant_enabled": "1", "teams": [str(w.ta.id)]})
    assert participant("b", "Omar").get("/assistant/").status_code == 403
    # leaders too, unless ExCon says no
    la = leader("a")
    assert la.get("/assistant/").status_code == 403  # assistant_leaders unticked above
    conf.put("assistant_leaders", "1")
    assert la.get("/assistant/").status_code == 200


def test_web_search_reads_released_pages_and_writes_a_document(excon, on):
    w = world(excon)
    fake = Fake([
        [("search_web", {"query": "Zorba"})],
        lambda: [("read", {"ref": f"page:{w.page.id}"}), ("read", {"ref": "https://elsewhere.test/gov/news/draft/"})],
        [("write_document", {"title": "Sitrep 1", "content": "# Sitrep 1\n\n## Access\n\n- The **Zorba bridge** is closed.\n\n| Place | Status |\n|---|---|\n| Zorba | closed |"})],
        "The bridge is closed ([Zorba bridge closed](https://x/)). I drafted **Sitrep 1**: check the figures.",
    ])
    ai.set_client(fake)
    r = w.pa.post("/assistant/ask/", {"question": "Is the Zorba bridge open? Draft a sitrep."}, headers=FETCH).json()
    t = r["turn"]
    assert r["new"] and t["status"] == "done", t["error"]
    found = json.dumps(fake.calls[1]["messages"][-1])
    assert f"page:{w.page.id}" in found and "Zorba bridge closed" in found
    assert "Zorba draft" not in found and "Zorba later" not in found and "Zorba hidden" not in found  # not released / closed site
    read = json.dumps(fake.calls[2]["messages"][-1])
    assert "closed to traffic" in read and "No page at" in read
    assert "Is the Zorba bridge open?" in json.dumps(fake.calls[0]["messages"]) and "Team A" in json.dumps(fake.calls[0]["messages"])
    assert "ExCon's instructions" not in fake.calls[0]["system"][0]["text"]
    tt = AssistantTurn.objects.get()
    assert tt.answer.startswith("The bridge is closed") and "<strong>Sitrep 1</strong>" in t["html"]
    assert tt.tools == {"search_web": 1, "read": 2, "write_document": 1}
    assert [s["kind"] for s in tt.sources] == ["page"] and tt.sources[0]["url"].endswith("/gov/news/bridge/")
    assert t["documents"][0]["title"] == "Sitrep 1" and "<table>" in t["documents"][0]["html"]
    assert AiCall.objects.filter(purpose="assistant").count() == 4 and tt.cost_usd > 0
    # the document as Word: a real .docx that reads back
    d = w.pa.get(f"/assistant/turn/{tt.id}/doc/d1/")
    assert d.status_code == 200 and d["Content-Type"] == docx_out.CT and "Sitrep 1.docx" in d["Content-Disposition"]
    text = docscan.read("Sitrep 1.docx", docx_out.CT, d.content).text
    assert "Zorba bridge" in text and "closed" in text
    md = w.pa.get(f"/assistant/turn/{tt.id}/doc/d1/?format=md")
    assert md.content.startswith(b"# Sitrep 1")
    # saved to the team's Drive
    s = w.pa.post(f"/assistant/turn/{tt.id}/doc/d1/drive/", headers=FETCH).json()
    f = DriveFile.objects.get(pk=s["file"])
    assert f.team == w.ta and f.name == "Sitrep 1.docx" and s["url"] == f"/inbox/drive/f/{f.id}/"
    assert MailAction.objects.filter(action="drive_upload", detail__via="assistant").exists()
    tt.refresh_from_db()
    assert tt.saved[0]["file"] == f.id
    # the next question carries the chat so far
    fake2 = Fake(["Yes."])
    ai.set_client(fake2)
    w.pa.post("/assistant/ask/", {"question": "Thanks. Sure?", "chat": r["chat"]["id"]}, headers=FETCH)
    msgs = json.dumps(fake2.calls[0]["messages"])
    assert "Is the Zorba bridge open?" in msgs and "Sitrep 1" in msgs


def test_it_reads_only_what_its_person_can_see(excon, on):
    w = world(excon)
    conf.put("assistant_prompt", "Stress safety.")
    own = Mail.objects.create(team=w.ta, owner=w.pa.person, folder="inbox", thread="o1", subject="Zorba own",
                              body="My own Zorba note.")
    mate = participant("a", "Ali")
    theirs = Mail.objects.create(team=w.ta, owner=mate.person, folder="inbox", thread="o2", subject="Zorba Ali",
                                 body="Ali's own Zorba note.")
    fake = Fake([
        [("search_mail", {"query": "Zorba"}), ("search_files", {"query": "Zorba"})],
        lambda: [("read", {"ref": f"mail:{w.other.id}"}), ("read", {"ref": "doc:d3"}), ("read", {"ref": "doc:d1"}),
                 ("read", {"ref": f"mail:{theirs.id}"})],
        "Done.",
    ])
    ai.set_client(fake)
    t = w.pa.post("/assistant/ask/", {"question": "What do we know about Zorba?"}, headers=FETCH).json()["turn"]
    assert t["status"] == "done", t["error"]
    assert "Stress safety." in fake.calls[0]["system"][0]["text"]
    found = json.dumps(fake.calls[1]["messages"][-1])
    assert f"mail:{w.mine.id}" in found and f"mail:{own.id}" in found
    assert f"mail:{w.other.id}" not in found and f"mail:{theirs.id}" not in found  # another team's, a teammate's own
    assert "doc:d1" in found and "doc:d2" not in found and "doc:d3" not in found  # the Library: only what the team has
    read = json.dumps(fake.calls[2]["messages"][-1])
    assert "Team B's Zorba mail" not in read and "Reference map" not in read and "Ali's own" not in read
    assert "population 16,032" in read
    # nothing marked read
    w.mine.refresh_from_db()
    assert w.mine.read_at is None
    # tools switched off are neither offered nor run
    conf.put("assistant_mail", "0")
    fake = Fake([[("search_mail", {"query": "Zorba"})], "ok"])
    ai.set_client(fake)
    w.pa.post("/assistant/ask/", {"question": "Mail?"}, headers=FETCH)
    assert "search_mail" not in [x["name"] for x in fake.calls[0]["tools"]]
    assert "switched off" in json.dumps(fake.calls[1]["messages"][-1])
    # another person's chat is a 404
    cid = AssistantChat.objects.first().id
    assert mate.get(f"/assistant/chat/{cid}/", headers=FETCH).status_code == 404


def test_attached_files_and_the_daily_limit(excon, on):
    w = world(excon)
    conf.put("assistant_daily", "1")
    fake = Fake(["It says the road is cut."])
    ai.set_client(fake)
    up = SimpleUploadedFile("notes.txt", b"The road to Zorba is cut at km 12.", content_type="text/plain")
    r = w.pa.post("/assistant/ask/", {"question": "What does this say?", "files": [up]}, headers=FETCH).json()
    assert r["turn"]["status"] == "done"
    f = AssistantFile.objects.get()
    assert f.text.startswith("The road to Zorba") and f.has_file and r["turn"]["files"][0]["name"] == "notes.txt"
    sent = json.dumps(fake.calls[0]["messages"][-1])
    assert "Attached: upload:" in sent and "cut at km 12" in sent
    assert w.pa.get(f"/assistant/file/{f.id}/").content.startswith(b"The road")
    r = w.pa.post("/assistant/ask/", {"question": "Again?"}, headers=FETCH)
    assert r.status_code == 400 and "questions for today" in r.json()["error"]
    conf.put("assistant_daily", "0")
    conf.put("assistant_daily_usd", "0")  # its own spending cap
    r = w.pa.post("/assistant/ask/", {"question": "Again?"}, headers=FETCH)
    assert r.status_code == 400 and "today's limit" in r.json()["error"]


def test_streaming_and_stop(excon, on):
    w = world(excon)
    chat = AssistantChat.objects.create(person=w.pa.person, team=w.ta)

    class Stream:
        def __init__(self, parts, turn_id):
            self.parts, self.turn_id = parts, turn_id

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        @property
        def text_stream(self):
            for i, p in enumerate(self.parts):
                if i == 2:  # Stop pressed while it writes
                    assistant.stop(AssistantTurn.objects.get(pk=self.turn_id))
                    assistant.SAVE_EVERY = 0
                yield p

        def get_final_message(self):
            return NS(model="m", stop_reason="end_turn", usage=_usage(), content=[NS(type="text", text="".join(self.parts))])

    holder = {}
    client = NS(messages=NS(stream=lambda **kw: Stream(["Hel", "lo ", "wor", "ld"], holder["id"]), create=None))
    ai.set_client(client)
    saved = assistant.SAVE_EVERY
    try:
        assistant.RUN_INLINE = False
        t = AssistantTurn.objects.create(chat=chat, question="Hi")
        holder["id"] = t.id
        assistant.run(t.id)
    finally:
        assistant.SAVE_EVERY = saved
    t.refresh_from_db()
    assert t.status == "stopped" and t.answer.startswith("Hel")
    assert w.pa.get(f"/assistant/turn/{t.id}/", headers=FETCH).json()["turn"]["status"] == "stopped"


def test_excon_sees_the_figures_and_the_chats(excon, on):
    w = world(excon)
    ai.set_client(Fake([[("search_web", {"query": "Zorba"})], "Closed."]))
    r = w.pa.post("/assistant/ask/", {"question": "Bridge?"}, headers=FETCH).json()
    cid = r["chat"]["id"]
    u = assistant.usage()
    assert u["total"]["questions"] == 1 and u["total"]["web"] == 1 and u["total"]["people"] == 1
    page = excon.get("/assistants/")
    assert page.status_code == 200 and b"Jane" in page.content and b"Team A" in page.content
    assert b"Jane" in excon.get("/assistants/chats/?q=Bridge").content
    # deleted by the person: gone from their list, kept for ExCon
    assert w.pa.post(f"/assistant/chat/{cid}/delete/", headers=FETCH).status_code == 200
    assert w.pa.get("/assistant/chats/", headers=FETCH).json()["chats"] == []
    t = excon.get(f"/assistants/c/{cid}/")
    assert t.status_code == 200 and b"Bridge?" in t.content and b"deleted by them" in t.content
    reset.start_afresh()
    assert not AssistantChat.objects.exists()


def test_docx_writer():
    data = docx_out.build("# Plan\n\nIntro with *care* and `code`.\n\n1. First\n2. Second\n\n> Note\n\n---\n\n"
                          "| A | B |\n|---|---|\n| 1 | 2 |", "Plan")
    z = zipfile.ZipFile(io.BytesIO(data))
    assert {"word/document.xml", "word/styles.xml", "[Content_Types].xml"} <= set(z.namelist())
    xml = z.read("word/document.xml").decode()
    assert 'w:val="Title"' in xml and "<w:tbl>" in xml and "<w:i/>" in xml
    text = docscan.read("p.docx", docx_out.CT, data).text
    assert "First" in text and "Second" in text and "Intro with care" in text


def test_module_reads_nothing_control_side():
    src = pathlib.Path(assistant.__file__).read_text()
    for bad in (r"\bsuggest\.", r"import suggest\b", r"desk_chat", r"roleplay", r"RolePlay\b", r"\.notes\b", r"\bnpc\b",
                r"ReplyAnalysis", r"\bGrade\b", r"DocumentAnalysis", r"InjectDraft", r"\bInject\b", r"desk_team"):
        assert not re.search(bad, src), bad
    # and nothing participant-facing reads its chats but its own views
    here = pathlib.Path(assistant.__file__).parent
    for name in ("views_leader.py", "report.py", "npc.py", "desk.py", "suggest.py", "desk_chat.py", "suggest_leader.py"):
        assert "AssistantChat" not in (here / name).read_text(), name


def test_home_screen_app_and_starter_prompts(excon, on):
    w = world(excon)
    ai.set_client(Fake(["x"]))
    m = w.pa.get("/assistant/manifest.webmanifest").json()
    assert m["name"] == "SimexOS Assistant" and m["id"] == "/assistant/" and m["start_url"].endswith("?app=assistant")
    sw = w.pa.get("/assistant/sw.js")
    assert sw["Service-Worker-Allowed"] == "/assistant/" and b"simex-assistant-pages" in sw.content
    from ops import signin
    from django.test import Client
    r = Client().get(signin.path(w.pa.person.user) + "?app=assistant")
    assert r.status_code == 302 and r["Location"] == "/assistant/"
    page = w.pa.get("/assistant/").content.decode()
    assert "How an OSOCC works" in page and 'rel="manifest" href="/assistant/manifest.webmanifest"' in page
    conf.put("assistant_ideas", "Brief me | Brief me on the situation in three bullets.\nWhat should we do first?")
    page = w.pa.get("/assistant/").content.decode()
    assert "How an OSOCC works" not in page and 'data-idea="Brief me on the situation in three bullets."' in page
    assert ">What should we do first?<" in page


def test_reports_files_and_activity(excon, on):
    w = world(excon)
    ai.set_client(Fake([[("search_web", {"query": "Zorba"})], "Closed."]))
    up = SimpleUploadedFile("plan.txt", b"Our plan.", content_type="text/plain")
    w.pa.post("/assistant/ask/", {"question": "Bridge?", "files": [up]}, headers=FETCH)
    from ops import report
    f = assistant.report_figures(w.ta)
    assert f["questions"] == 1 and f["web_searches"] == 1 and f["members_who_used_it"] == 1 and f["files_attached"] == 1
    assert f["by_member"][0]["name"] == "Jane" and f["questions_sample"] == ["Bridge?"]
    team = report.for_team({"assistant": f}, False)
    assert team["assistant"]["by_member"][0]["name"] == "Member 1"
    assert assistant.report_figures(w.tb) is None
    # the Files lists: ExCon only
    listing = excon.get("/files/?src=assistant").content.decode()
    fid = AssistantFile.objects.get().id
    assert "plan.txt" in listing and "/assistants/c/" in listing
    assert excon.get(f"/files/get/a/{fid}/").content == b"Our plan."
    assert b"plan.txt" not in leader("a").get("/inbox/files/").content
    # People & logins → activity
    page = excon.get(f"/people/{w.pa.person.id}/activity/").content.decode()
    assert "Asked the Assistant “Bridge?”" in page and "1 web search" in page


# --- how it is used: what people do with the answers (ops/assistant_use.py) ---------------------------

def test_what_people_do_with_an_answer_is_recorded_and_shown_to_excon(excon, on):
    from ops import assistant_use
    from ops.models import MailAction, Response
    w = world(excon)
    answer = ("The Zorba bridge is closed to all traffic until further notice, so plan the convoy by the northern "
              "road and tell the Ministry today. [Zorba bridge closed](http://testserver/web/gov/news/bridge/)")
    ai.set_client(Fake([[("search_web", {"query": "Zorba"})], answer]))
    r = w.pa.post("/assistant/ask/", {"question": "Bridge?"}, headers=FETCH).json()
    tid, cid = r["turn"]["id"], r["chat"]["id"]
    assert r["turn"]["rating"] == 0
    ev = f"/assistant/turn/{tid}/event/"
    # nothing done yet: an answer with a link, not opened
    u = assistant_use.figures()
    assert u["total"]["linked"] == 1 and u["total"]["opened"] == 0 and u["since"] is None
    assert w.pa.post(ev, {"kind": "copy", "what": "answer"}, headers=FETCH).json()["ok"]
    assert w.pa.post(ev, {"kind": "copy", "what": "answer"}, headers=FETCH).json()["ok"]  # a double click: one event
    assert MailAction.objects.filter(action="asst_copy").count() == 1
    u = assistant_use.figures()
    assert u["total"]["copied"] == 1 and u["total"]["used_unopened"] == 1
    assert any("without opening one" in s["text"] for s in u["signs"])
    assert w.pa.post(ev, {"kind": "source", "url": "http://testserver/web/gov/news/bridge/", "title": "Zorba bridge closed"},
                     headers=FETCH).json()["ok"]
    assert w.pa.post(ev, {"kind": "rate", "value": "-1"}, headers=FETCH).json()["rating"] == -1
    assert w.pa.get(f"/assistant/turn/{tid}/", headers=FETCH).json()["turn"]["rating"] == -1
    assert w.pa.post(ev, {"kind": "nonsense"}, headers=FETCH).status_code == 400
    # a message to a persona soon after, in the Assistant's words
    Response.objects.create(team=w.ta, person=w.pa.person, subject="Convoy", persona="ministry", text=(
        "Dear Minister, the Zorba bridge is closed to all traffic until further notice, so plan the convoy by the "
        "northern road and tell the Ministry today. Regards, Jane"))
    u = assistant_use.figures(w.ta)
    t = u["total"]
    assert (t["opened"], t["used_unopened"], t["down"], t["up"], t["mostly"], t["sent"]) == (1, 0, 1, 0, 1, 1)
    assert u["messages"][0]["share"] >= 50 and u["since"] is not None
    texts = " ".join(s["text"] for s in u["signs"])
    assert "mostly the Assistant's wording" in texts and "not helpful" in texts
    # ExCon's pages; another team's figures are empty
    page = excon.get("/assistants/").content.decode()
    assert "How it is used" in page and "Signs to look at" in page and "mostly the Assistant" in page
    assert assistant_use.figures(w.tb)["total"]["questions"] == 0
    chat = excon.get(f"/assistants/c/{cid}/").content.decode()
    assert "What they did with it" in chat and "rated it not helpful" in chat and "Zorba bridge closed" in chat
    # only its own person records on a turn; nobody else reads the figures
    pb = participant("b", "Bob")
    assert pb.post(ev, {"kind": "copy"}, headers=FETCH).status_code == 404
    assert w.pa.get("/assistants/").status_code in (302, 403, 404)
    reset.start_afresh()
    assert not MailAction.objects.filter(action__startswith="asst_").exists()


def test_a_download_is_recorded_and_overlap_needs_enough_words(excon, on):
    from ops import assistant_use
    from ops.models import MailAction
    w = world(excon)
    ai.set_client(Fake([[("write_document", {"title": "Sitrep 1", "content": "# Sitrep\n\nAll calm."})], "Done."]))
    r = w.pa.post("/assistant/ask/", {"question": "Write the first situation report for the team, please."}, headers=FETCH).json()
    t = r["turn"]
    assert w.pa.get(f"/assistant/turn/{t['id']}/doc/{t['documents'][0]['id']}/?format=md").status_code == 200
    e = MailAction.objects.get(action__startswith="asst_")
    assert e.action == "asst_download" and e.detail["format"] == "md" and e.detail["turn"] == t["id"]
    assert assistant_use.figures()["total"]["downloads"] == 1
    assert assistant_use.overlap("Too short to say.", ["Too short to say."]) is None
    own = "We will send two assessment teams to the coast at dawn and report back to the cluster lead by noon tomorrow."
    assert assistant_use.overlap(own, ["The bridge is closed until further notice."]) == 0
