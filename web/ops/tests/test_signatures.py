"""Email signatures (ops/signatures.py): one per identity in SimexOS Mail, the personas' on the Senders tab."""

import json
import re

from ops import conf, signatures
from ops.models import Sender, Signature
from ops.tests.test_desk import desk_client
from ops.tests.test_leaders import leader
from ops.tests.test_ops import participant


def config(r):
    return json.loads(re.search(rb'id="simex-config"[^>]*>(.*?)</script>', r.content, re.S).group(1))


def test_a_member_sets_one_per_address_and_the_composer_gets_them():
    pa = participant("a", "Ann")
    r = pa.get("/inbox/signature/")
    assert r.status_code == 200 and b"From the team&#x27;s address" in r.content and b"From your own address" in r.content
    r = pa.post("/inbox/signature/", {"kind": "team", "html": '<div><b>Ann</b></div><div>Team A</div><img src="cid:x"><script>x</script>'},
                HTTP_X_REQUESTED_WITH="fetch")
    assert r.json()["html"] == "<div><b>Ann</b></div><div>Team A</div>"
    pa.post("/inbox/signature/", {"kind": "me", "html": "<div>Ann, own</div>"})
    sig = Signature.objects.get(person=pa.person, kind="team")
    assert sig.text == "Ann\nTeam A"
    cfg = config(pa.get("/inbox/"))
    assert cfg["sigs"] == {"team": "<div><b>Ann</b></div><div>Team A</div>", "me": "<div>Ann, own</div>"}
    assert cfg["sigUrl"] == "/inbox/signature/"
    assert b"Your signature" in pa.get("/inbox/").content
    # deleting it: an empty one
    pa.post("/inbox/signature/", {"kind": "me", "html": "<div><br></div>"})
    assert not Signature.objects.filter(person=pa.person, kind="me").exists()
    assert pa.post("/inbox/signature/", {"kind": "leader", "html": "x"}).status_code == 404

    # without personal mailboxes: one, under every message
    conf.put("personal_mailboxes", "0")
    cfg = config(pa.get("/inbox/"))
    assert cfg["sigs"][""] == "<div><b>Ann</b></div><div>Team A</div>"


def test_a_leader_has_one_and_read_only_views_none(excon):
    lc = leader("a")
    assert lc.post("/inbox/signature/", {"kind": "leader", "html": "<div>The TL</div>"}).status_code == 302
    assert config(lc.get("/inbox/"))["sigs"] == {"": "<div>The TL</div>", "leader": "<div>The TL</div>"}
    team = lc.person.team
    assert excon.get(f"/inbox/as/{team.id}/signature/").status_code == 404
    assert config(excon.get(f"/inbox/as/{team.id}/"))["sigs"] == {}


def test_personas_signatures_from_the_senders_tab(excon):
    s = Sender.objects.create(local_part="who-rep", display_name="WHO")
    r = excon.post("/senders/", {"id": s.id, "local_part": "who-rep", "display_name": "WHO",
                                 "signature": "Dr Amina Bello\nWHO Representative", "active": "1"})
    assert r.status_code == 302
    s.refresh_from_db()
    assert s.signature == "<div>Dr Amina Bello</div><div>WHO Representative</div>"
    assert signatures.from_form("<b>X</b><script>y</script>") == "<b>X</b>"
    dc = desk_client()
    cfg = config(dc.get("/inbox/desk/"))
    assert cfg["sigs"]["p:who-rep"] == s.signature and cfg["sigUrl"] == ""
