"""Optional native public client. Tokens never unlock a vault or enter the command service."""

from __future__ import annotations

import base64
import hashlib
import importlib
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from siri.identity.records import Data, Denied, fields, require, sha


class Challenge:
    def __init__(self, config: Data):
        fields(config, "issuer", "client", "redirect", "authorize", "token", "public_key")
        for key in ("issuer", "authorize", "token"):
            url = urlsplit(config[key])
            require(
                url.scheme == "https"
                and url.hostname
                and not url.username
                and not url.query
                and not url.fragment,
                "Expected pinned HTTPS endpoint",
            )
        redirect = urlsplit(config["redirect"])
        require(
            redirect.scheme == "http"
            and redirect.hostname == "127.0.0.1"
            and redirect.port
            and not redirect.username
            and not redirect.query
            and not redirect.fragment,
            "Loopback redirect required",
        )
        self.config = config
        self.state = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(56)
        self.deadline = time.monotonic() + 180
        self.used = False

    def url(self) -> str:
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
            .decode()
            .rstrip("=")
        )
        return (
            str(self.config["authorize"])
            + "?"
            + urlencode(
                {
                    "client_id": self.config["client"],
                    "scope": "openid",
                    "response_type": "code",
                    "redirect_uri": self.config["redirect"],
                    "state": self.state,
                    "nonce": self.nonce,
                    "code_challenge": challenge,
                    "code_challenge_method": "S256",
                }
            )
        )

    def resolve(self, callback: str, client: httpx.Client) -> Data:
        require(not self.used and time.monotonic() < self.deadline, "Expired sign-in")
        self.used = True
        params = parse_qs(urlsplit(callback).query, strict_parsing=True, max_num_fields=8)
        c = self.config
        require(
            callback.split("?")[0] == c["redirect"]
            and not urlsplit(callback).fragment
            and params.get("state") == [self.state]
            and len(params.get("code", [])) == 1
            and params.get("iss", [c["issuer"]]) == [c["issuer"]]
            and "error" not in params,
            "Callback mismatch",
        )
        try:
            jwt = importlib.import_module("jwt")
            result = client.post(
                c["token"],
                follow_redirects=False,
                data={
                    "client_id": c["client"],
                    "redirect_uri": c["redirect"],
                    "grant_type": "authorization_code",
                    "code": params["code"][0],
                    "code_verifier": self.verifier,
                },
            )
            result.raise_for_status()
            identity = jwt.decode(
                result.json()["id_token"],
                c["public_key"],
                algorithms=["RS256"],
                audience=c["client"],
                issuer=c["issuer"],
                options={
                    "require": ["exp", "iat", "sub", "nonce", "aud", "iss"],
                    "strict_aud": True,
                },
            )
            require(
                identity["nonce"] == self.nonce
                and identity.get("azp", c["client"]) == c["client"]
                and identity["sub"],
                "Invalid nonce or party",
            )
            return {
                "issuer": c["issuer"],
                "client": c["client"],
                "subject": sha({"sub": identity["sub"]}),
            }
        except Exception as exc:
            raise Denied("Provider unavailable or assertion rejected", "unauthenticated") from exc


def browser_sign_in(config: Data) -> Data:
    import webbrowser
    from http.server import BaseHTTPRequestHandler, HTTPServer

    request = Challenge(config)
    redirect = urlsplit(config["redirect"])
    assert redirect.port
    callbacks = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            if (
                self.headers.get("Host") != redirect.netloc
                or urlsplit(self.path).path != redirect.path
            ):
                self.send_error(404)
                return
            callbacks.append("http://" + redirect.netloc + self.path)
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Return to SIRI to verify the result.")

    with HTTPServer(("127.0.0.1", redirect.port), Receiver) as server:
        server.timeout = 1
        from siri.node.network import service_access

        service_access(request.url())
        require(webbrowser.open(request.url()), "System browser unavailable")
        while not callbacks and time.monotonic() < request.deadline:
            server.handle_request()
    require(callbacks, "No callback", "unreachable")
    service_access(config["token"])
    with httpx.Client(trust_env=False, timeout=15) as client:
        return request.resolve(callbacks[0], client)
