"""Every call the UI makes to the API. The UI never talks to the database.

API_URL says where the API is: http://localhost:8000 from the laptop (the default),
http://api:8000 inside Compose.
"""
import base64
import json
import os

import requests

API_URL = os.environ.get("API_URL", "http://localhost:8000")
TIMEOUT = 10  # seconds per request
ASK_TIMEOUT = 70  # POST /ask waits up to 60 s for workers: let its own 504 arrive first


class ApiError(Exception):
    """The API answered with an error (or couldn't be reached). `detail` is its message."""

    def __init__(self, status, detail):
        super().__init__(f"{status}: {detail}")
        self.status, self.detail = status, detail


class SessionExpired(ApiError):
    """401: the token expired (8 hours) or isn't valid any more. Log in again."""


def request(method, path, token=None, timeout=TIMEOUT, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        r = requests.request(method, API_URL + path, headers=headers, timeout=timeout, **kwargs)
    except requests.RequestException as e:
        raise ApiError(0, f"API not reachable at {API_URL} ({type(e).__name__})")
    if r.ok:
        return r.json()
    try:
        detail = r.json().get("detail", r.text)
    except ValueError:
        detail = r.text
    if not isinstance(detail, str):
        detail = json.dumps(detail)  # a validation error: a list of problems
    if r.status_code == 401 and token:
        raise SessionExpired(401, detail)
    raise ApiError(r.status_code, detail)


def login(name, password):
    """A token for the user, or ApiError (401 "Wrong user name or password")."""
    body = request("POST", "/auth/login", data={"username": name, "password": password})
    return body["access_token"]


def token_claims(token):
    """What's written inside a token: {"sub": user, "role": ..., "exp": expiry}. Read
    without checking the signature: the UI only uses it to choose what to show; the API
    checks the signature on every request."""
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def token_role(token):
    return token_claims(token)["role"]


class Api:
    """The API, as one logged-in user."""

    def __init__(self, token):
        self.token = token

    def get(self, path, **params):
        params = {k: v for k, v in params.items() if v is not None}
        return request("GET", path, self.token, params=params)

    def post(self, path, body=None):
        return request("POST", path, self.token, json=body)

    def health(self):
        return request("GET", "/health")  # public

    def sites(self):
        return self.get("/sites")

    def workers(self):
        return self.get("/workers")

    def scrapes(self, limit=20):
        return self.get("/scrapes", limit=limit)

    def scrape(self, scrape_id):
        return self.get(f"/scrapes/{scrape_id}")

    def start_scrape(self, site, kind, max_pages=None):
        return self.post("/scrapes", {"site": site, "kind": kind, "max_pages": max_pages})

    def dead_jobs(self):
        return self.get("/dlq", limit=200)

    def retry(self, job_id):
        return self.post(f"/dlq/{job_id}/retry")

    def documents(self, site=None, page=1, page_size=10):
        return self.get("/documents", site=site, page=page, page_size=page_size)

    def search(self, q, site=None, limit=10, offset=0):
        return self.get("/search", q=q, site=site, limit=limit, offset=offset)

    def document(self, page_id, version=None):
        return self.get(f"/documents/{page_id}", version=version)

    def versions(self, page_id):
        return self.get(f"/documents/{page_id}/versions")

    def raw_page(self, page_id, scrape_id=None):
        return self.get(f"/pages/{page_id}/raw", scrape_id=scrape_id)

    def graph_nodes(self, q):
        return self.get("/graph/nodes", q=q)

    def graph_neighbors(self, node_id, limit=None):
        return self.get(f"/graph/nodes/{node_id}/neighbors", limit=limit)

    def ask(self, question, site=None, mode="rag"):
        body = {"question": question, "mode": mode} | ({"site": site} if site else {})
        return request("POST", "/ask", self.token, timeout=ASK_TIMEOUT, json=body)
