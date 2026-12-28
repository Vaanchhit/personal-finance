"""Response headers for every API answer: this is private JSON, so no cache may
keep it, no page may frame it and no browser may treat it as anything else."""
HEADERS = [
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
]


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        docs = scope["path"] in ("/docs", "/redoc")     # local only; they load scripts

        async def with_headers(message):
            if message["type"] == "http.response.start":
                ours = [h for h in HEADERS if not (docs and h[0] == b"content-security-policy")]
                names = {name for name, _ in ours}
                message["headers"] = [h for h in message.get("headers", []) if h[0].lower() not in names] + ours
            await send(message)
        await self.app(scope, receive, with_headers)
