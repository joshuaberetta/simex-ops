"""The app's old host names (settings.HOST_RENAMES) send people on to the new ones, path and query
kept; webhooks are still answered on the old host."""


def test_old_hosts_go_to_the_new_ones(client, settings):
    settings.HOST_RENAMES = {"ops.old.example": "ops.new.example", "mail.old.example": "mail.new.example"}
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, "ops.old.example", "mail.old.example"]
    r = client.get("/inbox/go/abc/?app=1", HTTP_HOST="mail.old.example")
    assert r.status_code == 301 and r["Location"] == "https://mail.new.example/inbox/go/abc/?app=1"
    r = client.post("/login/", {"username": "x"}, HTTP_HOST="ops.old.example")
    assert r.status_code == 308 and r["Location"] == "https://ops.new.example/login/"
    r = client.post("/webhooks/resend", b"{}", content_type="application/json", HTTP_HOST="ops.old.example")
    assert r.status_code != 308 and r.status_code != 301  # answered here
    assert client.get("/healthz", HTTP_HOST="ops.old.example").status_code == 200
    assert client.get("/login/").status_code == 200  # the current host: as ever
