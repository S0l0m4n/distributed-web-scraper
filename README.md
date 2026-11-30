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
python -m scraper.seed                                # queue some Wikibooks pages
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
