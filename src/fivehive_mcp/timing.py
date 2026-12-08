"""Local monotonic timing for complete porting batches."""
from datetime import datetime, timezone
import json
import time
from uuid import UUID, uuid4


def _now():
    return datetime.now(timezone.utc).isoformat()


def _path(config, run_id):
    normalized = str(UUID(run_id))
    root = config.data_dir / "timers"
    root.mkdir(parents=True, exist_ok=True)
    path = (root / f"{normalized}.json").resolve()
    if path.parent != root.resolve():
        raise ValueError("Invalid timer ID")
    return path


def _read(config, run_id):
    path = _path(config, run_id)
    if not path.exists():
        raise FileNotFoundError("Unknown porting timer")
    return path, json.loads(path.read_text(encoding="utf-8"))


def _write(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def start_porting_timer(config, label="Porting batch"):
    label = label.strip()
    if not label or len(label) > 100:
        raise ValueError("Timer label must contain 1 to 100 characters")
    run_id = str(uuid4())
    path = _path(config, run_id)
    value = {
        "runId": run_id,
        "label": label,
        "status": "running",
        "startedAt": _now(),
        "startedMonotonic": time.perf_counter(),
        "marks": [],
        "checkpoints": [],
    }
    _write(path, value)
    return {"runId": run_id, "label": label, "status": "running", "startedAt": value["startedAt"]}


def mark_porting_timer(config, run_id, label):
    label = label.strip()
    if not label or len(label) > 100:
        raise ValueError("Timer mark must contain 1 to 100 characters")
    path, value = _read(config, run_id)
    if value["status"] != "running":
        raise ValueError("Porting timer is already finished")
    now = time.perf_counter()
    previous = value["marks"][-1]["monotonic"] if value["marks"] else value["startedMonotonic"]
    mark = {"label": label, "at": _now(), "monotonic": now, "segmentSeconds": round(now - previous, 3)}
    value["marks"].append(mark)
    _write(path, value)
    return {"runId": value["runId"], "mark": label, "segmentSeconds": mark["segmentSeconds"], "elapsedSeconds": round(now - value["startedMonotonic"], 3)}


def checkpoint_porting_timer(config, run_id, phase):
    phase = phase.strip()
    if not phase or len(phase) > 120:
        raise ValueError("Timer checkpoint must contain 1 to 120 characters")
    path, value = _read(config, run_id)
    if value["status"] != "running":
        raise ValueError("Porting timer is already finished")
    now = time.perf_counter()
    checkpoint = {"phase": phase, "at": _now(), "monotonic": now}
    value.setdefault("checkpoints", []).append(checkpoint)
    _write(path, value)
    return {
        "runId": value["runId"],
        "phase": phase,
        "elapsedSeconds": round(now - value["startedMonotonic"], 3),
    }


def read_porting_timer(config, run_id):
    _, value = _read(config, run_id)
    elapsed = time.perf_counter() - value["startedMonotonic"] if value["status"] == "running" else value["elapsedSeconds"]
    result = {
        "runId": value["runId"], "label": value["label"], "status": value["status"],
        "startedAt": value["startedAt"], "elapsedSeconds": round(elapsed, 3),
        "marks": [{"label": mark["label"], "at": mark["at"], "segmentSeconds": mark["segmentSeconds"]} for mark in value["marks"]],
        "checkpoints": [{"phase": checkpoint["phase"], "at": checkpoint["at"]} for checkpoint in value.get("checkpoints", [])],
    }
    if value.get("checkpoints"):
        result["idleSinceCheckpointSeconds"] = round(time.perf_counter() - value["checkpoints"][-1]["monotonic"], 3) if value["status"] == "running" else None
    if value.get("interruptionReason"):
        result["interruptionReason"] = value["interruptionReason"]
    return result


def finish_porting_timer(config, run_id):
    path, value = _read(config, run_id)
    if value["status"] == "finished":
        return read_porting_timer(config, run_id)
    now = time.perf_counter()
    previous = value["marks"][-1]["monotonic"] if value["marks"] else value["startedMonotonic"]
    elapsed = now - value["startedMonotonic"]
    value["finishedAt"] = _now()
    value["finishedMonotonic"] = now
    value["elapsedSeconds"] = round(elapsed, 3)
    value["status"] = "finished"
    value["marks"].append({"label": "Finished", "at": value["finishedAt"], "monotonic": now, "segmentSeconds": round(now - previous, 3)})
    _write(path, value)
    return read_porting_timer(config, run_id)


def interrupt_porting_timer(config, run_id, reason=""):
    reason = reason.strip()
    if len(reason) > 200:
        raise ValueError("Interruption reason must be at most 200 characters")
    path, value = _read(config, run_id)
    if value["status"] == "interrupted":
        return read_porting_timer(config, run_id)
    if value["status"] != "running":
        raise ValueError("Only a running porting timer can be interrupted")
    now = time.perf_counter()
    elapsed = now - value["startedMonotonic"]
    value["interruptedAt"] = _now()
    value["interruptedMonotonic"] = now
    value["elapsedSeconds"] = round(elapsed, 3)
    value["status"] = "interrupted"
    if reason:
        value["interruptionReason"] = reason
    previous = value["marks"][-1]["monotonic"] if value["marks"] else value["startedMonotonic"]
    value["marks"].append({
        "label": "Interrupted",
        "at": value["interruptedAt"],
        "monotonic": now,
        "segmentSeconds": round(now - previous, 3),
    })
    _write(path, value)
    return read_porting_timer(config, run_id)
