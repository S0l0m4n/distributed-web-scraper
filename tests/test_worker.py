"""Tests for the worker's heartbeat (scraper/worker.py), against the test database."""
from scraper.worker import HEARTBEAT_EVERY, heartbeat


def last_seen(conn):
    return conn.execute("SELECT worker_id, last_seen FROM workers").fetchall()


def test_heartbeat_creates_the_row_then_updates_it_at_most_every_few_seconds(conn):
    sent = heartbeat(conn, "w1")
    [(worker, first)] = last_seen(conn)
    assert worker == "w1"

    assert heartbeat(conn, "w1", sent) == sent  # too soon: nothing sent
    assert last_seen(conn) == [("w1", first)]

    heartbeat(conn, "w1", sent - HEARTBEAT_EVERY)  # pretend 5 s have passed
    [(_, later)] = last_seen(conn)
    assert later > first
