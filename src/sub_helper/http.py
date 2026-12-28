from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject cross-origin redirects when Authorization headers are present."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        has_auth = any(k.lower() == "authorization" for k in req.header_items() for k in (k[0],))
        if has_auth:
            old_origin = urllib.parse.urlsplit(req.full_url)
            new_origin = urllib.parse.urlsplit(urllib.parse.urljoin(req.full_url, newurl))
            if (old_origin.scheme, old_origin.netloc) != (new_origin.scheme, new_origin.netloc):
                raise urllib.error.HTTPError(
                    req.full_url,
                    code,
                    f"refused cross-origin redirect to {new_origin.scheme}://{new_origin.netloc}",
                    headers,
                    fp,
                )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def request_json(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    timeout: float = 60,
) -> tuple[int, Any, str]:
    if params:
        encoded = urllib.parse.urlencode(
            {key: str(val) for key, val in params.items() if val is not None}
        )
        if encoded:
            url = url + ("&" if "?" in url else "?") + encoded
    data = None
    hdrs = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    context = ssl.create_default_context()
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=context),
        _SafeRedirectHandler(),
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            status = int(resp.status)
            text = raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = int(exc.code)
        text = raw.decode("utf-8", "replace")
    parsed: Any = None
    if text.strip():
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
    return status, parsed, text
