README
======

Quick start
-----------
```
cd /media/extra/OnRamp/assignment/code
cp .env.example .env                                  # then set your own password
python3 -m venv .venv && source .venv/bin/activate    # private Python env for this project
pip install -r requirements.txt -r requirements-dev.txt

docker compose up -d --build --scale worker=2         # Postgres + 2 workers
docker compose logs -f worker                         # watch the workers
```

Tests
-----
The tests use a separate database, `recipes_test`, and wipe it on every run.
Create it once (use your own user name from `.env`):
```
docker compose exec db psql -U pancakes -d recipes -c "CREATE DATABASE recipes_test;"
```
Then, from the repo root:
```
ruff check .      # lint
pytest -v         # unit tests
```
CI (GitHub Actions) runs the same two commands, then builds the worker and UI images, on every push.

API
---
The `api` container serves the web API on port 8000. Set `JWT_SECRET`, `ADMIN_PASSWORD` and
`VIEWER_PASSWORD` in `.env` first (see `.env.example`), then:
```
docker compose up -d --build --scale worker=2         # db, 2 workers, the api and the ui
```
- Interactive documentation: http://localhost:8000/docs. Click **Authorize**, log in as `admin`
  or `viewer`, then try any endpoint.
- `GET /health` needs no login. Everything else needs a token; admin-only: `POST /scrapes`,
  `GET /dlq`, `POST /dlq/{id}/retry`.

From the command line:
```
TOKEN=$(curl -s -X POST localhost:8000/auth/login -d "username=viewer&password=<VIEWER_PASSWORD>" \
        | python -c 'import sys, json; print(json.load(sys.stdin)["access_token"])')
curl -s -H "Authorization: Bearer $TOKEN" "localhost:8000/search?q=lemon+pasta"
```

Web UI
------
The `ui` container serves the web UI at http://localhost:8501 (started by the same
`docker compose up` command). Log in as `admin` or `viewer` with the passwords from `.env`.
- **Dashboard:** queue, running and dead jobs, active workers, recent scrapes with progress, the
  errors and rejected documents of scrapes that have any, and the workers, updating every 5 s.
  Admins also get **Start a scrape** and the **Dead-letter queue** with a Retry button per job.
- **Search:** keywords with an optional site filter; with no words, every document is listed
  (by site, then title). A result's title and its Open button open the document; its address
  opens the page on the site. Title matches rank highest, then ingredients and method, then
  the rest of the page.
- **Document:** tabs for the recipe in one standard layout for every site, the full cleaned
  page, the original page as fetched (scripts removed; styles and images from the live site
  unless you switch that off), and its HTML source; then the version history.

Pages, searches, documents and versions are in the URL, so the browser's back and forward
buttons work. The login is kept in a browser cookie until the token expires, so reloading
the tab keeps you logged in; Log out deletes it.

The UI only talks to the API. To run it from the laptop instead (with the API on port 8000):
```
python -m streamlit run ui/app.py
```
