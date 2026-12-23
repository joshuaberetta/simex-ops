"""gunicorn's access log without sign-in tokens (the Dockerfile's --logger-class).

A login slip's QR code is a link, /inbox/go/<token>/, and the token signs its person in for two
weeks (ops/signin.py): the access log, kept by the platform and whoever reads its logs, shows the
path with the token masked, in the request line and in a Referer. Nothing else is changed."""

import re

from gunicorn.glogging import Logger as Base

TOKEN = re.compile(r"(/inbox/go/)[^/\s?\"]+")


def mask(text):
    return TOKEN.sub(r"\1***", text) if isinstance(text, str) else text


class Logger(Base):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for k in ("r", "U", "f"):  # the request line, the path, the Referer
            if k in atoms:
                atoms[k] = mask(atoms[k])
        return atoms
