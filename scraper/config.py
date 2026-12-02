"""Shared settings: our User-Agent, and site configuration read from sites.yaml."""
from pathlib import Path

import yaml

# Sent with every request we make, robots.txt included. Sites ask bots to identify
# themselves with a contact address, and the brief requires it.
USER_AGENT = "OnRampScraperBot/0.1 (+https://github.com/S0l0m4n/distributed-web-scraper)"

SITES_FILE = Path(__file__).resolve().parent.parent / "sites.yaml"

DEFAULT_REQUEST_INTERVAL = 1.0  # seconds between requests to one host, if sites.yaml gives none


def load_sites(path=SITES_FILE):
    """Return {site name: settings dict}, exactly as written in sites.yaml."""
    with open(path) as f:
        return yaml.safe_load(f)
