"""URL normalization: give every page one spelling, so the "seen" set works.

Two links that point to the same page must become the same string, or the page
gets queued (and fetched) twice. Uses Python's built-in urllib.parse, which
splits a URL into its parts and joins them back.
"""
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit, urlunsplit

DEFAULT_PORTS = {"http": 80, "https": 443}
# Query parameters added by ad and social sites to track clicks. They never change the page.
TRACKING_PARAMS = {"fbclid", "gclid"}  # plus anything starting with utm_


def is_tracking(key):
    return key.startswith("utm_") or key in TRACKING_PARAMS


def normalize(href, base=None):
    """Return the normalized absolute URL for a link, or None if it isn't a web page link.

    href: the link as written in the page, e.g. "/wiki/Cookbook:Pancake" or "../x".
    base: the URL of the page the link was found on, to resolve relative links.
    """
    url = urljoin(base, href.strip()) if base else href.strip()
    parts = urlsplit(url)

    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS or not parts.hostname:
        return None  # mailto:, javascript:, tel:, or no host at all

    host = parts.hostname  # already lower-cased by urlsplit; drops any user:password@
    if parts.port and parts.port != DEFAULT_PORTS[scheme]:
        host = f"{host}:{parts.port}"

    path = parts.path or "/"  # trailing slashes are left alone: see the concept sketch, 5
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not is_tracking(k)]

    path, query = rewrite_mediawiki_listing(path, query)

    # Sorting makes ?a=1&b=2 and ?b=2&a=1 the same string. The #fragment is dropped:
    # it's a position inside the page, not a different page.
    return urlunsplit((scheme, host, path, urlencode(sorted(query)), ""))


def rewrite_mediawiki_listing(path, query):
    """Rewrite a MediaWiki category "next page" link to the form robots.txt allows.

    Wikibooks links to /w/index.php?title=Category:Recipes&pagefrom=X, but its robots.txt
    disallows /w/. The same listing is served at /wiki/Category:Recipes?pagefrom=X.
    Only links with exactly title + pagefrom are rewritten. Anything else under /w/
    (edit, history, ...) is left alone, so robots.txt still blocks it.
    """
    params = dict(query)
    if path != "/w/index.php" or set(params) != {"title", "pagefrom"}:
        return path, query
    title = params["title"].replace(" ", "_")  # MediaWiki writes spaces in titles as _
    return "/wiki/" + quote(title, safe=":/"), [("pagefrom", params["pagefrom"])]
