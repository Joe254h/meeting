"""Shared-workspace authentication and narrowly scoped media links.

This is for one trusted team. Separate organizations need an identity provider
and per-user ownership; a shared workspace token is not multi-tenant isolation.
"""
import hmac
import os
from urllib.parse import urlsplit

from flask import jsonify, request
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.exceptions import BadRequest


def install_security(app, token=None, allow_unauthenticated=False):
    token = token if token is not None else os.environ.get("APP_ACCESS_TOKEN", "")
    if not token and not (allow_unauthenticated or os.environ.get("ALLOW_UNAUTHENTICATED_LOCAL") == "1"):
        raise RuntimeError("Set APP_ACCESS_TOKEN to a random secret (at least 32 characters). "
                           "Only for local development: ALLOW_UNAUTHENTICATED_LOCAL=1.")
    if token and len(token) < 32:
        raise ValueError("APP_ACCESS_TOKEN must contain at least 32 characters.")
    signer = URLSafeTimedSerializer(token, salt="meeting-media-v1") if token else None
    origins = {o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()}
    if "*" in origins:
        raise ValueError("ALLOWED_ORIGINS must list exact trusted origins, never '*'.")

    @app.before_request
    def protect_api():
        if not request.path.startswith("/api/"):
            return None
        origin = request.headers.get("Origin", "").rstrip("/")
        if origin and origin != request.host_url.rstrip("/") and origin not in origins:
            return jsonify(error="This website is not allowed to access this workspace."), 403
        if request.method == "OPTIONS":
            return "", 204
        if token:
            supplied = request.headers.get("Authorization", "").removeprefix("Bearer ")
            authorized = hmac.compare_digest(supplied.encode(), token.encode())
            if not authorized and request.method == "GET" and request.endpoint in {"audio", "download", "transcript_txt", "report_md"}:
                try:
                    scope = signer.loads(request.args.get("access", ""), max_age=3600)
                    authorized = scope == {"sid": request.view_args.get("sid"), "purpose": "media"}
                except (BadSignature, SignatureExpired):
                    pass
            if not authorized:
                return jsonify(error="Sign in with your workspace access token."), 401
        if request.is_json:
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                raise BadRequest("Send a JSON object.")
            limits = {"title": 140, "report": 500000, "template": 20000, "model": 200,
                      "language": 8, "report_language": 8, "timezone": 80,
                      "vocabulary": 5000, "instructions": 5000, "header": 5000, "footer": 5000}
            for key, limit in limits.items():
                if key in body and (not isinstance(body[key], str) or len(body[key]) > limit):
                    raise BadRequest(f"{key} must be text of at most {limit} characters.")
            if "report_only" in body and not isinstance(body["report_only"], bool):
                raise BadRequest("report_only must be true or false.")

    @app.after_request
    def response_security(response):
        origin = request.headers.get("Origin", "").rstrip("/")
        if origin in origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers.add("Vary", "Origin")
            response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(BadRequest)
    def invalid_request(error):
        return jsonify(error=error.description), 400

    def media_token(sid):
        return signer.dumps({"sid": sid, "purpose": "media"}) if signer else ""

    return media_token
