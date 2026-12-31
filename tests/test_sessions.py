"""Several chats port at the same time on one computer. Each runs its own server process on the same data folder."""
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from fivehive_mcp import batch, port, session

CHAT = """
import json, sys
from pathlib import Path
from types import SimpleNamespace
from fivehive_mcp import batch, port, session
config = SimpleNamespace(data_dir=Path(sys.argv[1]))
def start(created):
    import uuid
    name = str(uuid.uuid4()); root = port.ports_root(config) / name; root.mkdir()
    port._write_json(root / "job.json", {"jobId": name, "createdAt": created, "session": session.current(config)})
    return name
for line in sys.stdin:
    try: said = eval(line)
    except port.PortError as error: said = f"ERROR {error}"
    print(json.dumps(said), flush=True)
"""


class Chat:
    def __init__(self, folder):
        self.process = subprocess.Popen([sys.executable, "-c", CHAT, str(folder)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})

    def __call__(self, code):
        self.process.stdin.write(code + "\n")
        self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())

    def end(self):
        self.process.kill()
        self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()


@pytest.fixture
def chat(tmp_path):
    started = []

    def start():
        started.append(Chat(tmp_path))
        return started[-1]
    yield start
    for one in started:
        if one.process.poll() is None:
            one.end()


ADD = "batch.open_batch(config).add({!r}, False)"
JOBS = "[e['job'] for e in batch.load(config).jobs.values()]"


def test_chats_at_the_same_time_keep_their_own_numbers(chat):
    first, second = chat(), chat()
    assert first(ADD.format("a1")) == "1" and second(ADD.format("b1")) == "1"
    assert first(ADD.format("a2")) == "2" and second(ADD.format("b2")) == "2"
    assert first(JOBS) == ["a1", "a2"] and second(JOBS) == ["b1", "b2"]


def test_an_open_chat_is_never_taken_over(chat):
    first, second = chat(), chat()
    first(ADD.format("a1"))
    assert second(JOBS) == [] and second("batch.entry_for(config, 'a1')") is None
    assert first(JOBS) == ["a1"]


def test_a_restarted_server_goes_on_where_it_was(chat):
    first = chat()
    first(ADD.format("a1"))
    first.end()
    again = chat()
    assert again(JOBS) == ["a1"] and again(ADD.format("a2")) == "2"


def test_a_new_chat_does_not_inherit_what_a_closed_one_left(chat):
    first = chat()
    first(ADD.format("a1"))
    first.end()
    new = chat()
    assert new("len(batch.open_batch(config).jobs)") == 0       # an import that fails adds nothing
    assert new(JOBS) == [] and new(ADD.format("b1")) == "1" and new(JOBS) == ["b1"]


def test_leftovers_of_several_chats_are_not_guessed_at(chat):
    for job in ("a1", "b1"):
        one = chat()
        one(ADD.format(job))
        one.end()
    new = chat()
    assert "Several earlier chats" in new(JOBS)
    assert new("batch.entry_for(config, 'b1')") == "1" and new(JOBS) == ["b1"]


def test_old_leftovers_are_not_picked_up(chat, tmp_path):
    first = chat()
    first(ADD.format("a1"))
    first.end()
    for path in (tmp_path / "batches").glob("*.json"):
        os.utime(path, (time.time() - 2 * batch.RESUMABLE,) * 2)
    assert chat()(JOBS) == []


def test_the_latest_port_is_this_chats_own(chat):
    first, second = chat(), chat()
    mine, other = first("start('2026-01-01')"), second("start('2026-01-02')")
    assert first("port.latest_job(config)") == mine and second("port.latest_job(config)") == other
    third = chat()
    assert third("port.latest_job(config)") is None     # both are being worked on
    first.end()
    assert third("port.latest_job(config)") == mine


def test_ports_from_before_chats_were_recorded_are_still_found(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    root = port.ports_root(config) / "old"
    root.mkdir()
    port._write_json(root / "job.json", {"jobId": "old", "createdAt": "2025-01-01"})
    assert port.latest_job(config) == "old" and not session.elsewhere(config, None)
