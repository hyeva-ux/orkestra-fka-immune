"""Access boundary for the three Modal web apps. Local preview never installs it."""
import base64
import os
import re
import secrets

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse

from .modal_hosts import DESK, STAGING_DESK, modal_workspace

USER = "demo"


def password():
    name = "STAGING_DEMO_PASSWORD" if "ORKESTRA_STAGING_WORKSPACE" in os.environ else "DEMO_PASSWORD"
    value = os.environ.get(name, "")
    if not re.fullmatch(r"[!-~]{20,128}", value):
        raise RuntimeError(f"Set {name} to 20–128 random printable ASCII characters without spaces.")
    return value


def desk_credentials(origin):
    """Scope Chromium's HTTP challenge response to the configured Modal desk."""
    staging = os.getenv("ORKESTRA_STAGING_WORKSPACE")
    owner = modal_workspace(origin, STAGING_DESK if staging is not None else DESK)
    if not owner or (staging is not None and owner != staging):
        raise RuntimeError("DESK_URL must be the team's HTTPS Modal desk origin.")
    return {"origin": origin, "username": USER, "password": password()}


def private_demo(app):
    """Require browser sign-in or a server token, including for static assets and APIs."""
    key = password().encode("ascii")
    basic = b"Basic " + base64.b64encode(USER.encode() + b":" + key)
    bearer = b"Bearer " + key

    async def protected(scope, receive, send):
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http":
            return await app(scope, receive, send)

        headers = Headers(scope=scope)
        auth = headers.get("authorization", "").encode("latin-1")
        if not (secrets.compare_digest(auth, basic) or secrets.compare_digest(auth, bearer)):
            denied = PlainTextResponse("Private demo", 401, headers={
                "WWW-Authenticate": 'Basic realm="Orkestra team"',
                "Cache-Control": "no-store",
            })
            return await denied(scope, receive, send)

        # Browsers can automatically reuse Basic credentials on cross-site requests.
        if scope["method"] not in {"GET", "HEAD", "OPTIONS"}:
            origin = headers.get("origin")
            if (headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}
                    or (origin and origin != "https://" + headers.get("host", ""))):
                return await PlainTextResponse("Cross-site request denied", 403)(scope, receive, send)

        async def secure_send(message):
            if message["type"] == "http.response.start":
                response = MutableHeaders(scope=message)
                response["Cache-Control"] = "no-store"
                # Chromium sends Origin: null on native form POSTs under no-referrer.
                # Keep the real origin on claim forms without sharing it across sites.
                claim_page = scope["path"].startswith("/claim/")
                response["Referrer-Policy"] = "same-origin" if claim_page else "no-referrer"
                response["X-Frame-Options"] = "DENY"
            await send(message)

        clean = [(k, v) for k, v in scope["headers"] if k.lower() != b"authorization"]
        state = {**scope.get("state", {}), "demo_authenticated": True}
        await app({**scope, "state": state, "headers": clean}, receive, secure_send)

    return protected
