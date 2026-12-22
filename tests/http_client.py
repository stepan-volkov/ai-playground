"""Minimal stdlib HTTP client for API tests.

Replaces the third-party `requests` package so the API suites run with only
the standard library and `pytest`. Responses expose `status_code`,
`headers`, `text`, `content`, and `json()`. HTTP 4xx/5xx responses are
returned as normal responses (like `requests`), and redirects are only
followed when `allow_redirects` is true. Network-level failures raise
`RequestException`.
"""

import json as json_lib
import urllib.error
import urllib.request


class RequestException(Exception):
    pass


class Response:
    def __init__(self, status_code, headers, body):
        self.status_code = status_code
        self.headers = headers
        self.content = body or b''

    @property
    def text(self):
        return self.content.decode('utf-8', errors='replace')

    def json(self):
        return json_lib.loads(self.text)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _request(method, url, timeout=10.0, json=None, data=None,
             headers=None, allow_redirects=True):
    if json is not None:
        body = json_lib.dumps(json).encode('utf-8')
        request_headers = {'Content-Type': 'application/json'}
    elif data is not None:
        body = data.encode('utf-8') if isinstance(data, str) else data
        request_headers = {}
    else:
        body = None
        request_headers = {}
    request_headers.update(headers or {})

    request = urllib.request.Request(url, data=body, method=method)
    for key, value in request_headers.items():
        request.add_header(key, value)

    opener = (
        urllib.request.build_opener()
        if allow_redirects
        else urllib.request.build_opener(_NoRedirect)
    )
    try:
        resp = opener.open(request, timeout=timeout)
        return Response(resp.getcode(), resp.headers, resp.read())
    except urllib.error.HTTPError as exc:
        return Response(exc.code, exc.headers, exc.read())
    except urllib.error.URLError as exc:
        raise RequestException(str(exc)) from exc


def get(url, **kwargs):
    return _request('GET', url, **kwargs)


def post(url, **kwargs):
    return _request('POST', url, **kwargs)
