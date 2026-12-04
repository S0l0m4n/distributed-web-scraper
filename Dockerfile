# Recipe for the image the workers, the API and the test server run from (each its own command).
FROM python:3.12-slim

WORKDIR /app

# Install libraries first: Docker caches this layer, so code edits
# don't trigger a reinstall.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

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
