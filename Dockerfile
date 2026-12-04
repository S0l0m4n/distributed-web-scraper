# Recipe for the image the workers, the API and the test server run from (each its own command).
FROM python:3.12-slim

WORKDIR /app

# Install libraries first: Docker caches this layer, so code edits
# don't trigger a reinstall.
COPY requirements.txt .
RUN pip install --no-cache-dir --default-timeout=120 -r requirements.txt
# Headless Chromium for sites whose pages are drawn by JavaScript (render: browser),
# plus the system libraries it needs. Large (~300 MB): its own cached layer.
# libatomic1 first: Playwright's installer itself needs it, and the slim image lacks it.
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

COPY sites.yaml .
COPY scraper/ scraper/
COPY api/ api/
COPY testserver/ testserver/
# The two real Wikibooks pages the test server's benchmark copies (also used by the tests).
COPY tests/fixtures/wikibooks_guacamole.html tests/fixtures/wikibooks_banana_bread.html \
     tests/fixtures/

# Print output straight away instead of buffering it,
# so `docker compose logs` shows lines as they happen.
ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "scraper.worker"]
