import time
from types import SimpleNamespace

import pytest

from fivehive_mcp.timing import (
    finish_porting_timer,
    checkpoint_porting_timer,
    interrupt_porting_timer,
    mark_porting_timer,
    read_porting_timer,
    start_porting_timer,
)


def test_porting_timer_measures_total_and_marked_segments(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    started = start_porting_timer(config, "benchmark")
    time.sleep(0.005)
    first = mark_porting_timer(config, started["runId"], "article checked")
    time.sleep(0.005)
    result = finish_porting_timer(config, started["runId"])

    assert first["segmentSeconds"] > 0
    assert result["status"] == "finished"
    assert result["elapsedSeconds"] >= first["segmentSeconds"]
    assert [mark["label"] for mark in result["marks"]] == ["article checked", "Finished"]
    assert finish_porting_timer(config, started["runId"]) == result


def test_porting_timer_can_report_elapsed_so_far_and_reject_bad_ids(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    started = start_porting_timer(config)
    assert read_porting_timer(config, started["runId"])["status"] == "running"
    with pytest.raises(ValueError):
        read_porting_timer(config, "../../outside")


def test_porting_timer_can_be_closed_as_interrupted(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    started = start_porting_timer(config, "abandoned benchmark")
    time.sleep(0.005)
    result = interrupt_porting_timer(config, started["runId"], "agent stopped before the first item")

    assert result["status"] == "interrupted"
    assert result["elapsedSeconds"] > 0
    assert result["interruptionReason"] == "agent stopped before the first item"
    assert result["marks"][-1]["label"] == "Interrupted"
    assert interrupt_porting_timer(config, started["runId"], "ignored repeat") == result
    with pytest.raises(ValueError, match="already finished"):
        mark_porting_timer(config, started["runId"], "late mark")


def test_porting_timer_tracks_in_item_checkpoints_without_marking_completion(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    started = start_porting_timer(config)
    checkpoint = checkpoint_porting_timer(config, started["runId"], "article section 2 authored")
    current = read_porting_timer(config, started["runId"])

    assert checkpoint["phase"] == "article section 2 authored"
    assert current["status"] == "running"
    assert current["marks"] == []
    assert current["checkpoints"][-1]["phase"] == checkpoint["phase"]
    assert current["idleSinceCheckpointSeconds"] >= 0

    finish_porting_timer(config, started["runId"])
    with pytest.raises(ValueError, match="already finished"):
        checkpoint_porting_timer(config, started["runId"], "late progress")


def test_porting_timer_rejects_interrupting_a_finished_run_and_long_reason(tmp_path):
    config = SimpleNamespace(data_dir=tmp_path)
    started = start_porting_timer(config)
    finish_porting_timer(config, started["runId"])
    with pytest.raises(ValueError, match="Only a running"):
        interrupt_porting_timer(config, started["runId"], "late")

    still_running = start_porting_timer(config)
    with pytest.raises(ValueError, match="at most 200"):
        interrupt_porting_timer(config, still_running["runId"], "x" * 201)
