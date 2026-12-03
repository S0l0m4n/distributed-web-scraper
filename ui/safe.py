"""Showing scraped content safely. Scraped pages are untrusted: their text must be shown as
plain text, and their HTML must not run scripts inside the UI.
"""
import base64
import functools
import hashlib
import html
import re
from pathlib import Path

import streamlit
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

# Streamlit's frame (st.iframe with height="content") appends a small script to the page
# that reports the page's height, so the frame can be as tall as the page and the whole UI
# scrolls as one. This is where that script lives, and the message it sends.
STREAMLIT_JS = Path(streamlit.__file__).parent / "static" / "static" / "js"
RESIZER = re.compile(r"=`<script>(.*?)<\\/script>`", re.S)


@functools.cache
def resizer_hash():
    """The CSP source that allows Streamlit's height-reporting script and nothing else:
    "'sha256-...'" of the script's text, read from the installed Streamlit, so it stays
    right after an upgrade. None if the script can't be found (the frame then keeps
    Streamlit's default height and scrolls inside)."""
    for path in STREAMLIT_JS.glob("IFrame.*.js"):
        source = path.read_text(encoding="utf-8")
        script, message = RESIZER.search(source), re.search(r"(\w+)=`(streamlit:[\w:]+)`", source)
        if script and message:
            text = script.group(1).replace("${%s}" % message.group(1), message.group(2))
            return "'sha256-%s'" % base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
    return None


def csp(live):
    """Content-Security-Policy for a shown page: no script but Streamlit's own height
    report; with the live site off, nothing at all loaded from outside (inline styles only)."""
    scripts = "script-src " + (resizer_hash() or "'none'")
    if live:
        return f"{scripts}; object-src 'none'; frame-src 'none'"
    return f"default-src 'none'; style-src 'unsafe-inline'; img-src data:; {scripts}"


def original_page(page_html, url, live):
    """The fetched HTML, made safe to show in a frame.

    Scripts, frames, event handlers (onclick=...) and javascript: links are removed.
    A <base> tag makes the page's relative addresses point at the site, and its links open
    there in a new tab. The Content-Security-Policy decides what may load:
    live=True: the page's styles and images, from the live site (today's versions).
    live=False: nothing from outside: our HTML only, unstyled.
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
    policy = soup.new_tag("meta", attrs={"http-equiv": "Content-Security-Policy",
                                         "content": csp(live)})
    head.insert(0, policy)
    head.insert(1, soup.new_tag("base", attrs={"href": url, "target": "_blank"}))
    return str(soup)
