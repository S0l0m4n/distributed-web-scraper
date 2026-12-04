# Recipe for the autoscaler image: no browser and no scraping packages, so it stays small.
# Built from the repo root (docker-compose.yml: context "."), so paths are repo paths.
FROM python:3.12-slim

WORKDIR /app

# Libraries first: Docker caches this layer, so code edits don't trigger a reinstall.
COPY autoscaler/requirements.txt autoscaler/requirements.txt
RUN pip install --no-cache-dir -r autoscaler/requirements.txt

COPY scraper/__init__.py scraper/db.py scraper/
COPY autoscaler/ autoscaler/

ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "autoscaler.main"]
