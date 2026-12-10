# CLAUDE.md — Distributed Web Scraper (Phase 2)

## Who I am
Sam (`S0l0m4n`). Embedded C background (microcontrollers), some Python. Not a full-stack engineer.
- Explain every new tool or concept in plain words when it first appears: what it is, why we need it. Embedded comparisons help.
- Be blunt and concise. No flattery.

## How we work
- Build the bare minimum, one small step at a time, like a tutorial.
- Before each step: a few lines on what we're adding and why, then wait for my go.
- After each step: I run it, we check it works, I commit. **You don't commit** unless I ask. Separate changes get separate commits (e.g. a bug fix gets its own).
- Only test what the step builds. Nothing extra.
- If a test fails during implementation, stop and tell me. Don't edit it to make it pass.
- The concept sketch (`docs/concept_sketch.md`) is where we're heading, not a to-do list. Say when we deviate from it.
- Progress = `git log`. No progress file.
- DB examples: always `-U pancakes -d recipes`, e.g.
  `docker compose exec db psql -U pancakes -d recipes -c "SELECT id, status, worker_id, attempts, last_error FROM jobs ORDER BY id;"`

## Deadline
Phase 2 working and report submitted by end of **Sat 12 Dec 2026**. The video is recorded after the report.
If late, cut in the order given in `docs/phase2_plan.md`. The plan's steps and design decisions are the to-do list for Phase 2.

## Layout
- `scraper/` — our Python package. Run modules from the repo root: `python -m scraper.worker`, `python -m scraper.start wikibooks --max-pages 20`. What each file does: `docs/repo_layout.md`.
- `api/` — the FastAPI app (`uvicorn api.main:app`), Swagger at http://localhost:8000/docs. Logins from `.env` (`ADMIN_PASSWORD`, `VIEWER_PASSWORD`, `JWT_SECRET`).
- `ui/` — the Streamlit UI (`python -m streamlit run ui/app.py`), http://localhost:8501. Talks only to the API; own image (`ui/Dockerfile`).
- `autoscaler/` — starts and stops worker containers by queue length, through the Docker socket; own image; off unless `--profile autoscale`.
- `tests/` — pytest, against database `recipes_test` (wiped every test; created once with `CREATE DATABASE recipes_test;`).
- `.github/workflows/ci.yml` — on push: ruff, pytest (Postgres service), worker, UI and autoscaler image builds.
- `docker-compose.yml` — `db` (pgvector/pgvector:pg16-trixie: Postgres 16 plus pgvector), `worker` (scaled with `--scale`), `api` (port 8000; same image as the workers), `ui` (port 8501) and `autoscaler` (optional profile).
- `.env` (git-ignored) holds DB settings and the model providers' keys; laptop scripts use `POSTGRES_HOST=localhost`, containers use `db`.
- `docs/repo_layout.md` – lists the important files only (modules, entry points, prompts, deliverables), not every test or fixture. Update it when a commit adds, moves or removes one of those.

## Common commands
```bash
docker compose up -d --build --scale worker=2      # always give --scale, or it drops to 1
python -m scraper.start wikibooks --max-pages 20   # start a scrape (sites in sites.yaml)
docker compose logs -f worker
ruff check . && pytest -v
```

## Decisions (differ from the concept sketch; the report must explain them)
- Package is `scraper/`, not `crawler/`; worker is `scraper/worker.py`.
- `requests`, not `httpx`. No async: parallelism comes from containers (the brief says threads/processes inside one container don't count), and per-site rate limits are the bottleneck anyway.
- Plain SQL through psycopg. No SQLAlchemy/Alembic for now.
- Model calls only through `scraper/models.py`. Anthropic through its SDK; Voyage through plain `requests` (its SDK pulls in langchain, huggingface_hub and tokenizers for one POST). Neither client retries: the queue does. Tests replace `models.voyage_post` and `models.llm_client` with fakes: no test calls a provider.
- Python 3.12, `python:3.12-slim` image (not Alpine: Playwright needs glibc).
- Rate limit is per host (`domain_slots`), not per site. A robots.txt download doesn't book a slot: at most one extra request per worker per host per hour (< 0.1% at 1 req/s).

## Gotchas
- If Sam has a file open in his editor while you change it, his editor may save the old version back. Ask him to reload.
- With the autoscaler on, `--scale worker=N` is the maximum, and workers you start by hand are stopped again when idle. Sam's Docker is rootless: the autoscaler needs `DOCKER_SOCKET` in `.env`.
- `docker compose up -d worker` without `--scale` scales back to 1.
- `CREATE TABLE IF NOT EXISTS` doesn't change an existing table: use `ALTER TABLE … ADD COLUMN IF NOT EXISTS`, or drop it.
- Sam's connection is slow (~0.4 MB/s): first image pulls take minutes.
- The db image's Debian release must match the one that created the `pgdata` volume (trixie, glibc 2.41): text indexes are sorted by the C library's rules, and another glibc version reads them with a different order. Postgres warns "collation version mismatch" when they differ.
