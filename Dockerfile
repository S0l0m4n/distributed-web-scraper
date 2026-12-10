# Recipe for the image the workers, the API and the test server run from (each its own command).
FROM python:3.12-slim

WORKDIR /app

# Layers from the one that changes least to the one that changes most: a changed layer
# rebuilds every layer below it. The cache mounts keep pip's downloads between builds
# (outside the image), so a new library downloads only itself.

# Headless Chromium for sites whose pages are drawn by JavaScript (render: browser),
# plus the system libraries it needs. Large (~300 MB), so first: adding a library
# doesn't rebuild it. Keep the Playwright version the same as in requirements.txt.
# libatomic1 first: Playwright's installer itself needs it, and the slim image lacks it.
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --default-timeout=120 playwright==1.65.2 \
    && apt-get update && apt-get install -y --no-install-recommends libatomic1 \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/*

# Then the libraries; code edits below don't trigger a reinstall.
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --default-timeout=120 -r requirements.txt

COPY sites.yaml .
COPY scraper/ scraper/
COPY api/ api/
COPY prompts/ prompts/
COPY testserver/ testserver/
# The two real Wikibooks pages the test server's benchmark copies (also used by the tests).
COPY tests/fixtures/wikibooks_guacamole.html tests/fixtures/wikibooks_banana_bread.html \
     tests/fixtures/

# Print output straight away instead of buffering it,
# so `docker compose logs` shows lines as they happen.
ENV PYTHONUNBUFFERED=1

CMD ["python", "-m", "scraper.worker"]
