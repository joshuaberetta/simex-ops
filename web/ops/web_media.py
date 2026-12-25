"""Pictures and documents an AI app sends the scenario websites (ops/mcp.py upload_file): from
base64, text or a public web address (fetch: http(s) only, every address the name resolves to
public, redirects checked the same way, size and time capped: never the app's own network), and
what a picture is (image_info: its type and size from its own header). fit() makes a picture too
big for a page smaller (Pillow, if installed: else it stays as it is and the app is told)."""

import ipaddress
import socket
import struct
from urllib.parse import urljoin, urlsplit, urlunsplit

import io

import httpx

MAX_FETCH = 25 * 1024 * 1024
TIMEOUT = 20
MAX_REDIRECTS = 3
BIG_SIDE = 2400  # wider or taller than this: too big for a page, say so
BIG_BYTES = 3 * 1024 * 1024


class FetchError(Exception):
    pass


def _public(host):
    """The addresses the name resolves to, every one of them public; raises FetchError."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        raise FetchError(f"{host} doesn't resolve")
    ips = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            raise FetchError(f"{host} is not a public address")
        if str(ip) not in ips:
            ips.append(str(ip))
    if not ips:
        raise FetchError(f"{host} doesn't resolve")
    return ips


def _pinned(url):
    """(address to connect to, headers, extensions) for a public web address: the request goes
    to the very IP address that was checked, under the name's Host header and TLS name (so the
    certificate is still checked against the name), not to whatever the name resolves to a
    moment later (a name that answers "public" to the check and "internal" to the connection)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise FetchError("only http(s) addresses")
    try:
        port = parts.port
    except ValueError:
        raise FetchError("only the usual ports")
    if port not in (None, 80, 443):
        raise FetchError("only the usual ports")
    ips = _public(parts.hostname)
    ip = next((i for i in ips if ":" not in i), ips[0])  # IPv4 first: not every container has an IPv6 route
    at = (f"[{ip}]" if ":" in ip else ip) + (f":{port}" if port else "")
    name = parts.hostname + (f":{port}" if port else "")
    target = urlunsplit((parts.scheme, at, parts.path or "/", parts.query, ""))
    return target, {"Host": name, "User-Agent": "simex-websites/1"}, {"sni_hostname": parts.hostname}


def fetch(url):
    """(bytes, content type) of a public web address. Raises FetchError."""
    from django.conf import settings
    if settings.DEMO_MODE:  # the public demo fetches nothing from the web (ops/demo/guard.py)
        raise FetchError("not in the demo")
    for _ in range(MAX_REDIRECTS + 1):
        target, headers, extensions = _pinned(url)
        try:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=False) as client, \
                    client.stream("GET", target, headers=headers, extensions=extensions) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise FetchError(f"the address answered {r.status_code}")
                if int(r.headers.get("content-length") or 0) > MAX_FETCH:
                    raise FetchError(f"larger than {MAX_FETCH // (1024 * 1024)} MB")
                data = bytearray()
                for chunk in r.iter_bytes():
                    data += chunk
                    if len(data) > MAX_FETCH:
                        raise FetchError(f"larger than {MAX_FETCH // (1024 * 1024)} MB")
                return bytes(data), r.headers.get("content-type", "").split(";")[0].strip()
        except httpx.HTTPError as e:
            raise FetchError(f"couldn't fetch it ({e.__class__.__name__})")
        except ValueError:
            raise FetchError("not a usable address")
    raise FetchError("too many redirects")


def image_info(data):
    """{"type", "width", "height"} of a PNG, JPEG, GIF or WebP, else None."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return {"type": "png", "width": w, "height": h}
        if data[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", data[6:10])
            return {"type": "gif", "width": w, "height": h}
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            kind = data[12:16]
            if kind == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return {"type": "webp", "width": w & 0x3FFF, "height": h & 0x3FFF}
            if kind == b"VP8L":
                b = data[21:25]
                return {"type": "webp", "width": 1 + (((b[1] & 0x3F) << 8) | b[0]),
                        "height": 1 + (((b[3] & 0xF) << 10) | (b[2] << 2) | ((b[1] & 0xC0) >> 6))}
            if kind == b"VP8X":
                return {"type": "webp", "width": 1 + int.from_bytes(data[24:27], "little"),
                        "height": 1 + int.from_bytes(data[27:30], "little")}
            return {"type": "webp", "width": 0, "height": 0}
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return {"type": "jpeg", "width": w, "height": h}
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
            return {"type": "jpeg", "width": 0, "height": 0}
    except (struct.error, IndexError):
        return None
    return None


def advice(data):
    """A note on a picture too big for a web page, or ""."""
    info = image_info(data)
    if not info:
        return ""
    big = max(info["width"], info["height"]) > BIG_SIDE or len(data) > BIG_BYTES
    return (f"{info['width']}×{info['height']} px, {len(data) // 1024} KB: larger than a page needs; a version "
            f"about 1600 px wide as JPEG (under 500 KB) loads faster") if big else ""


MAX_PIXELS = 60_000_000  # larger: refused unread (a decompression bomb)
FIT_SIDE = 2000


def fit(data, max_side=FIT_SIDE):
    """(bytes, note): a PNG, JPEG or WebP picture larger than max_side (or BIG_BYTES) made to fit,
    turned upright, in its own format; anything else as it is. Note says what was done, or ""."""
    info = image_info(data)
    if not info or info["type"] == "gif":
        return data, ""
    side = max(info["width"], info["height"])
    if side <= max_side and len(data) <= BIG_BYTES:
        return data, ""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return data, ""
    if info["width"] * info["height"] > MAX_PIXELS:  # Pillow itself only warns up to twice its limit
        return data, ""
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        if info["type"] == "jpeg":
            im.convert("RGB").save(out, "JPEG", quality=85, optimize=True, progressive=True)
        elif info["type"] == "webp":
            im.save(out, "WEBP", quality=85)
        else:
            im.save(out, "PNG", optimize=True)
    except (OSError, ValueError, Image.DecompressionBombError):
        return data, ""
    new = out.getvalue()
    if len(new) >= len(data) and side <= max_side:
        return data, ""
    return new, f"made {im.width}×{im.height} px, {len(new) // 1024} KB (from {info['width']}×{info['height']} px, {len(data) // 1024} KB)"
