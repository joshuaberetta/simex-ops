"""The front-end review's fixes that have a server side or a page to check (the scripts themselves
are checked in a browser): sign-out drops the device's push subscriptions, the mail service worker
never serves a file as a page, and the pages carry what the scripts rely on."""
from django.contrib.auth import get_user_model
from django.test import Client

from ops.models import Person, PushSubscription, Team

User = get_user_model()
EP = "https://fcm.googleapis.com/fcm/send/review"


def _person(name, role="member"):
    team = Team.objects.filter(is_test=False).first()
    u = User.objects.create_user(name.lower().replace(" ", "."), password="pw")
    return Person.objects.create(name=name, team=team, role=role, user=u)


def _signin(person):
    c = Client()
    assert c.post("/login/", {"username": person.user.username, "password": "pw"}).status_code == 302
    return c


def test_sign_out_drops_the_devices_push_subscriptions(db):
    """accounts.js posts every app's endpoint with the sign-out form: Mail's and Messenger's go,
    whichever app the sign-out was in; another device's, and anyone else's, stay."""
    a, b = _person("Jane Doe"), _person("John Roe")
    PushSubscription.objects.create(person=a, endpoint=EP + "/mail", p256dh="k", auth="a")
    PushSubscription.objects.create(person=a, endpoint=EP + "/chat", p256dh="k", auth="a", app="chat")
    PushSubscription.objects.create(person=a, endpoint=EP + "/other-device", p256dh="k", auth="a")
    PushSubscription.objects.create(person=b, endpoint=EP + "/b", p256dh="k", auth="a")
    c = _signin(a)
    r = c.post("/logout/", {"endpoint": [EP + "/mail", EP + "/chat", EP + "/b", ""]})
    assert r.status_code == 302
    assert set(PushSubscription.objects.values_list("endpoint", flat=True)) == {EP + "/other-device", EP + "/b"}


def test_sign_out_without_endpoints_or_login_changes_nothing(db):
    a = _person("Jane Doe")
    PushSubscription.objects.create(person=a, endpoint=EP, p256dh="k", auth="a")
    assert _signin(a).post("/logout/").status_code == 302
    assert Client().post("/logout/", {"endpoint": EP}).status_code == 302  # nobody signed in
    assert PushSubscription.objects.filter(endpoint=EP).exists()


def test_mail_worker_never_serves_a_file_as_a_page(db):
    """A file or a draft goes through data() however it is asked for (a new tab is a navigation),
    before the page branch; and only an HTML copy is ever shown as a page."""
    js = Client().get("/inbox/sw.js").content.decode()
    fetch = js[js.index('self.addEventListener("fetch"'):]
    assert fetch.index("FILE.test(url.pathname)") < fetch.index('req.mode === "navigate"')
    assert "isPage(hit) ? hit : null" in js and '.includes("text/html")' in js
    assert "st.home" in js  # /inbox/ falls back to the mailbox's first page, as the page said


def test_sign_out_forms_get_the_push_endpoints(db):
    """accounts.js (which adds the endpoints to the sign-out form) is on Mail, Messenger and the Assistant."""
    from ops import conf
    conf.set("chat_enabled", True)
    c = _signin(_person("Jane Doe"))
    for path in ("/inbox/", "/chat/"):
        page = c.get(path, follow=True).content.decode()
        assert "ops/accounts" in page and 'action="/logout/"' in page, path
