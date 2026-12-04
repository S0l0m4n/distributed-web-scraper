"""Tests for the autoscaler (autoscaler/main.py): the decision, and starting and stopping
containers. Docker itself is replaced by stand-in containers that only record their state."""
from collections import deque

from autoscaler.main import JOBS_PER_WORKER, LOOK_BACK, queue_length, scale, target, workers_needed
from scraper.queue import claim
from scraper.start import start_scrape


class FakeContainer:
    def __init__(self, name, status):
        self.name, self.status = name, status

    def start(self):
        self.status = "running"

    def stop(self):
        self.status = "exited"


def fakes(*statuses):
    return [FakeContainer(f"worker-{i}", status) for i, status in enumerate(statuses, 1)]


def statuses(containers):
    return [c.status for c in containers]


def test_queue_length_counts_only_waiting_jobs(conn):
    sites = {"demo": {"start_urls": ["https://x.com/1", "https://x.com/2", "https://x.com/3"],
                      "max_pages": 10, "max_depth": 1}}
    start_scrape(conn, "demo", sites)
    claim(conn, "w1")  # running: it has its worker already
    assert queue_length(conn) == 2


def test_one_worker_per_so_many_jobs_between_one_and_the_most():
    assert workers_needed(0, most=4) == 1  # an idle system keeps one worker
    assert workers_needed(JOBS_PER_WORKER, most=4) == 1
    assert workers_needed(JOBS_PER_WORKER + 1, most=4) == 2
    assert workers_needed(JOBS_PER_WORKER * 100, most=4) == 4


def test_a_higher_need_counts_at_once_a_lower_one_only_when_it_lasts():
    recent = deque([1] * LOOK_BACK, maxlen=LOOK_BACK)
    assert target(recent, 4) == 4
    for _ in range(LOOK_BACK - 1):
        assert target(recent, 1) == 4
    assert target(recent, 1) == 1


def test_scaling_up_starts_every_missing_worker():
    workers = fakes("running", "exited", "created", "exited")
    scale(workers, 3)
    assert statuses(workers) == ["running", "running", "running", "exited"]


def test_scaling_down_stops_one_worker_at_a_time_the_last_first():
    workers = fakes("running", "running", "running")
    scale(workers, 1)
    assert statuses(workers) == ["running", "running", "exited"]
    scale(workers, 1)
    assert statuses(workers) == ["running", "exited", "exited"]
    scale(workers, 1)
    assert statuses(workers) == ["running", "exited", "exited"]  # as wanted: nothing to do
