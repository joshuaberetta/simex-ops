"""Regressions found in the December 2026 review."""
import pytest

from ops import documents
from ops.models import Attachment, Inject, Mail, MailAttachment, Team

pytestmark = pytest.mark.django_db


def _linked():
    team = Team.objects.filter(is_test=False).first()
    inj = Inject.objects.create(mel_id="X-1", subject="s", body="b")
    a = documents.put_attachment(inj, "map.pdf", b"first version")
    mail = Mail.objects.create(team=team, folder="inbox", subject="s", body="b")
    return inj, a, MailAttachment.objects.create(mail=mail, attachment=a, filename=a.filename, size=a.size)


def test_delivered_mail_keeps_a_deleted_inject_document():
    inj, a, link = _linked()
    assert link.content() == b"first version"
    a.delete()
    link = MailAttachment.objects.get(pk=link.pk)
    assert link.attachment_id is None and link.content() == b"first version"


def test_delivered_mail_keeps_the_document_when_the_inject_goes():
    inj, a, link = _linked()
    inj.delete()
    assert MailAttachment.objects.get(pk=link.pk).content() == b"first version"


def test_replacing_a_document_leaves_delivered_copies_as_sent():
    inj, a, link = _linked()
    documents.put_attachment(inj, "map.pdf", b"corrected")
    assert MailAttachment.objects.get(pk=link.pk).content() == b"first version"
    assert Attachment.objects.get(pk=a.pk).content() == b"corrected"


def test_site_css_escapes_become_their_characters_and_cannot_spell_an_import():
    from ops import website
    assert website.clean_css(r'i{content:"\f105"} q{content:"\201C"}') == 'i{content:"\uf105"} q{content:"\u201c"}'
    out = website.clean_css(r'@\69mport "https://evil.example/a.css"; b{background:u\72l(https://evil.example/x)}')
    assert "evil" not in out and "import" not in out.lower()
    assert "</style" not in website.clean_css(r'a{content:"\3c /style>"}')


def test_new_logins_get_the_stronger_passwords():
    from ops import passwords, people
    assert passwords.bits() >= 40 and len(people._password().split("-")) >= 4
