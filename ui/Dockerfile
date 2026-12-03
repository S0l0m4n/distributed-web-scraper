# Recipe for the UI image: Streamlit and the ui/ package only. Built from the repo root
# (docker-compose.yml: context ".", dockerfile "ui/Dockerfile"), so paths are repo paths.
FROM python:3.12-slim

WORKDIR /app

# Libraries first: Docker caches this layer, so code edits don't trigger a reinstall.
COPY ui/requirements.txt ui/requirements.txt
RUN pip install --no-cache-dir -r ui/requirements.txt

COPY ui/ ui/

ENV PYTHONUNBUFFERED=1

# "python -m" puts /app on the import path, so `from ui import ...` works.
# headless: no browser to open inside a container. gatherUsageStats false: no usage
# statistics sent to Streamlit. serverAddress localhost: the address we open it at; without
# it, Streamlit asks an outside service for the laptop's public IP address at start-up.
CMD ["python", "-m", "streamlit", "run", "ui/app.py", "--server.address", "0.0.0.0", \
     "--server.port", "8501", "--server.headless", "true", "--browser.gatherUsageStats", "false", \
     "--browser.serverAddress", "localhost"]
