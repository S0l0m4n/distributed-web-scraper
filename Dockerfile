# Recipe for the image the workers and the API run from (each with its own command).
FROM python:3.12-slim

WORKDIR /app

# Install libraries first: Docker caches this layer, so code edits
# don't trigger a reinstall.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY sites.yaml .
COPY scraper/ scraper/
COPY api/ api/

# Print output straight away instead of buffering it,
# so `docker compose logs` shows lines as they happen.
ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "scraper.worker"]
