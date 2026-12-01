"""Site configuration: reads sites.yaml from the repo root."""
from pathlib import Path

import yaml

SITES_FILE = Path(__file__).resolve().parent.parent / "sites.yaml"


def load_sites(path=SITES_FILE):
    """Return {site name: settings dict}, exactly as written in sites.yaml."""
    with open(path) as f:
        return yaml.safe_load(f)
