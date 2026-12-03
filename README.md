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
CI (GitHub Actions) runs the same two commands, then builds the worker image, on every push.

API
---
The `api` container serves the web API on port 8000. Set `JWT_SECRET`, `ADMIN_PASSWORD` and
`VIEWER_PASSWORD` in `.env` first (see `.env.example`), then:
```
docker compose up -d --build --scale worker=2         # db, 2 workers and the api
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
