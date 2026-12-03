from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


def origin(url):
    p = urlsplit(url)
    if (p.scheme not in ('https', 'http') or not p.hostname or p.username is not None or
            p.password is not None or any(ch in url for ch in '\\\r\n\t') or p.query or p.fragment):
        raise ValueError('无效的站点 URL')
    return p.scheme, p.hostname, p.port if p.port is not None else (443 if p.scheme == 'https' else 80)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward credentials or payloads on a redirect.


open_request = build_opener(NoRedirect()).open
