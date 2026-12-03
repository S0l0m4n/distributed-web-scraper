"""Showing scraped content safely. Scraped pages are untrusted: their text must be shown as
plain text, and their HTML must not run scripts inside the UI.
"""
import html
import re

from bs4 import BeautifulSoup

# Characters Markdown gives a meaning to; a backslash in front makes each one literal.
# Not "<", ">" and "&": those are HTML-escaped instead (md), or already were (md_snippet).
MARKDOWN_CHARS = re.compile(r"([\\`*_{}\[\]()#+\-.!|~$])")


def md(text):
    """Scraped text for st.markdown, shown exactly as written: "*not bold*", "<b>" and
    "# not a heading" stay plain text."""
    return MARKDOWN_CHARS.sub(r"\\\1", html.escape(" ".join(text.split()), quote=False))


def md_snippet(snippet):
    """A search snippet for st.markdown(..., unsafe_allow_html=True). The API has already
    HTML-escaped it apart from its own <mark> tags; this escapes Markdown as well."""
    return " ".join(MARKDOWN_CHARS.sub(r"\\\1", snippet).split())


# Tags that run code or embed other pages; removed before a fetched page is shown.
ACTIVE_TAGS = ["script", "iframe", "frame", "frameset", "object", "embed", "applet", "base"]
URL_ATTRIBUTES = {"href", "src", "action", "formaction", "xlink:href"}
LAZY_SRC = ["data-lazy-src", "data-src"]  # lazy-loaded images keep their real address here

# Content-Security-Policy for the shown page: no scripts in either mode; with the live site
# off, nothing at all is loaded from outside (inline styles only).
CSP_LIVE = "script-src 'none'; object-src 'none'; frame-src 'none'"
CSP_OFFLINE = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"


def original_page(page_html, url, live):
    """The fetched HTML, made safe to show in a frame.

    Scripts, frames, event handlers (onclick=...) and javascript: links are removed.
    live=True: a <base> tag lets the browser load the page's styles and images from the
    live site (today's versions), and links open there in a new tab.
    live=False: nothing is loaded from outside: our HTML only, unstyled.
    """
    soup = BeautifulSoup(page_html, "html.parser")
    for tag in soup.find_all(ACTIVE_TAGS):
        tag.decompose()
    for tag in soup.find_all("meta", attrs={"http-equiv": True}):
        tag.decompose()  # e.g. a refresh that would navigate the frame away
    for tag in soup.find_all(True):
        for name in list(tag.attrs):
            value = tag.attrs[name]
            if name.lower().startswith("on"):
                del tag.attrs[name]
            elif (name.lower() in URL_ATTRIBUTES and isinstance(value, str)
                  and value.strip().lower().startswith("javascript:")):
                del tag.attrs[name]
    if live:
        for img in soup.find_all("img"):
            lazy = next((img[a] for a in LAZY_SRC if img.get(a)), None)
            if lazy and (not img.get("src") or img["src"].startswith("data:")):
                img["src"] = lazy  # the page's script would have done this
    head = soup.head
    if head is None:
        head = soup.new_tag("head")
        (soup.html or soup).insert(0, head)
    csp = soup.new_tag("meta", attrs={"http-equiv": "Content-Security-Policy",
                                      "content": CSP_LIVE if live else CSP_OFFLINE})
    head.insert(0, csp)
    if live:
        head.insert(1, soup.new_tag("base", attrs={"href": url, "target": "_blank"}))
    return str(soup)
