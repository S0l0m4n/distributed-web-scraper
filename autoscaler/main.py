"""Autoscaler: keeps as many worker containers running as the queue needs.

Every few seconds it reads the queue length from Postgres, works out how many workers that
needs, and starts or stops worker containers through Docker. It never creates or removes
them: `--scale worker=4` creates four, which is therefore the most it can run. A stopped
container uses no CPU or memory and starts again in about a second.

Runs in its own container, only when asked for (a Compose profile):
    docker compose --profile autoscale up -d --build --scale worker=4
"""
import math
import os
import time
from collections import deque

import docker
from docker.errors import APIError

from scraper.db import connect, create_tables

JOBS_PER_WORKER = int(os.environ.get("JOBS_PER_WORKER", "20"))  # queued jobs that justify a worker
MIN_WORKERS = 1  # always one, so a new scrape starts at once
POLL = 5  # seconds between readings of the queue
LOOK_BACK = 6  # readings a lower need must last before a worker is stopped (6 x 5 s = 30 s)


def queue_length(conn):
    """Jobs waiting for a worker: the same number as the dashboard's "Queue"."""
    return conn.execute("SELECT count(*) FROM jobs WHERE status = 'queued'").fetchone()[0]


def workers_needed(queued, most):
    """One worker per JOBS_PER_WORKER queued jobs, at least MIN_WORKERS, at most `most`."""
    return min(max(MIN_WORKERS, math.ceil(queued / JOBS_PER_WORKER)), most)


def target(recent, needed):
    """How many workers should run now: the highest need among the last LOOK_BACK readings.

    So a higher need counts at once, a lower one only when it has lasted. Without this, a
    queue hovering around a limit would start and stop the same worker again and again.
    recent: a deque(maxlen=LOOK_BACK), updated here.
    """
    recent.append(needed)
    return max(recent)


def worker_containers(client, project):
    """This Compose project's worker containers, running or not, in Compose's order.

    Compose labels every container it makes. oneoff=False leaves out `docker compose run`
    containers, such as the benchmark's workers.
    """
    found = client.containers.list(all=True, ignore_removed=True, filters={"label": [
        f"com.docker.compose.project={project}",
        "com.docker.compose.service=worker",
        "com.docker.compose.oneoff=False",
    ]})
    return sorted(found, key=lambda c: int(c.labels["com.docker.compose.container-number"]))


def running(containers):
    return [c for c in containers if c.status in ("running", "restarting")]


def scale(containers, wanted):
    """Start every missing worker, or stop one worker too many (the next reading stops the
    next one). stop() waits while the worker finishes its job: see stop_grace_period."""
    on = running(containers)
    if len(on) < wanted:
        off = [c for c in containers if c.status in ("exited", "created")]
        for c in off[:wanted - len(on)]:
            print(f"[autoscaler] starting {c.name}")
            c.start()
    elif len(on) > wanted:
        print(f"[autoscaler] stopping {on[-1].name}")
        on[-1].stop()


def main():
    client = docker.from_env()  # through the Docker socket mounted into this container
    project = os.environ["COMPOSE_PROJECT"]
    # As if the workers running now had been needed all along: none is stopped straight away.
    recent = deque([len(running(worker_containers(client, project)))] * LOOK_BACK,
                   maxlen=LOOK_BACK)
    print(f"[autoscaler] started: 1 worker per {JOBS_PER_WORKER} queued jobs")
    with connect() as conn:
        create_tables(conn)
        while True:
            try:
                containers = worker_containers(client, project)
                queued = queue_length(conn)
                wanted = target(recent, workers_needed(queued, len(containers)))
                on = len(running(containers))
                if on != wanted:
                    print(f"[autoscaler] {queued} queued, {on} of {len(containers)} workers "
                          f"running, want {wanted}")
                scale(containers, wanted)
            except APIError as e:
                # E.g. `docker compose up --scale` removed a container meanwhile: look again.
                print(f"[autoscaler] Docker: {e}")
            time.sleep(POLL)


if __name__ == "__main__":
    main()
