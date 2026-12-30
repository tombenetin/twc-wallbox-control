"""Digest transport for signed OTA on the trusted LAN."""
import hashlib
import http.client
import re
import secrets
from urllib.request import parse_http_list, parse_keqv_list

USER = "monitor"
PATH = "/ota/upload"
REALM = "TWC Monitor"

def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def challenge(value):
    if not value or not value.lower().startswith("digest "):
        raise ValueError("ESP did not return a Digest authentication challenge")
    fields = parse_keqv_list(parse_http_list(value[7:]))
    if (fields.get("realm") != REALM or
            fields.get("algorithm", "MD5").upper() != "MD5" or
            "auth" not in fields.get("qop", "").split(",")):
        raise ValueError("Unexpected Digest realm, algorithm or qop")
    for field in ("nonce", "opaque"):
        if not re.fullmatch(r"[a-zA-Z0-9._~+/-]+", fields.get(field, "")):
            raise ValueError(f"Invalid Digest {field}")
    return fields


def authorization(fields, password, method, uri, nc):
    nonce = fields["nonce"]
    cnonce = secrets.token_hex(16)
    count = f"{nc:08x}"
    a1 = md5(f"{USER}:{REALM}:{password}")
    a2 = md5(f"{method}:{uri}")
    response = md5(f"{a1}:{nonce}:{count}:{cnonce}:auth:{a2}")
    return (f'Digest username="{USER}", realm="{REALM}", nonce="{nonce}", '
            f'uri="{uri}", response="{response}", opaque="{fields["opaque"]}", '
            f'qop=auth, nc={count}, cnonce="{cnonce}", algorithm=MD5')


def multipart(image):
    while True:
        boundary = "twc-" + secrets.token_hex(24)
        if boundary.encode("ascii") not in image:
            break
    prefix = (f'--{boundary}\r\n'
              'Content-Disposition: form-data; name="firmware"; filename="firmware-app.bin"\r\n'
              'Content-Type: application/octet-stream\r\n\r\n').encode("ascii")
    suffix = f"\r\n--{boundary}--\r\n".encode("ascii")
    return boundary, prefix + image + suffix


def upload(ip, fields, password, image, sig, diagnostic):
    boundary, body = multipart(image)
    con = http.client.HTTPConnection(ip, 80, timeout=120)
    headers = {
        "Connection": "close",
        "Authorization": authorization(fields, password, "POST", PATH, 2),
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "Content-Length": str(len(body)),
        "X-TWC-Diagnostic": diagnostic,
        "X-Firmware-Size": str(len(image)),
        "X-Firmware-SHA256": hashlib.sha256(image).hexdigest(),
        "X-Firmware-Signature": sig.hex(),
    }
    try:
        con.putrequest("POST", PATH)
        for k, v in headers.items():
            con.putheader(k, v)
        con.endheaders()
        for start in range(0, len(body), 16384):
            packet = body[start:start+16384]
            con.send(packet)
            end = start + len(packet)
            if end % 131072 == 0 or end == len(body):
                print(f"Client sent {end:,}/{len(body):,} bytes", flush=True)
        print("Waiting for ESP signature/image verification result...", flush=True)
        res = con.getresponse()
        return res.status, res.read(65536)
    finally:
        con.close()
