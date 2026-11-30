"""Resume unseen HR source reviews, preserving prior holds and real exit codes.

The WMI-started supervisor owns one worker and invokes the existing freeze gate
only after that worker has exited. No retry flag or external provider is used.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
OUT = REPO.parent / "outputs/klink_hr_ollama_20261111/data"
SCRIPT = REPO / "scripts/ollama_hr_data.py"
PROFILE = "cpu-only-host-cache-zero-20261112"
sys.path.insert(0, str(REPO))


def write(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def process_alive(pid):
    if os.name != "nt":
        raise ValueError("THIS_SUPERVISOR_REQUIRES_WINDOWS_PROCESS_HANDLES")
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x100000, False, int(pid))
    if not handle:
        if ctypes.get_last_error() in {87, 1168}:
            return False
        raise ValueError("CANNOT_PROVE_PREVIOUS_PROCESS_EXITED")
    try:
        result = kernel.WaitForSingleObject(handle, 0)
        if result == 0x102:
            return True
        if result == 0:
            return False
        raise ValueError("CANNOT_PROVE_PREVIOUS_PROCESS_EXITED")
    finally:
        kernel.CloseHandle(handle)


def archive_controls(out):
    archive = out / "revisions" / ("resume-controls-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    names = ["progress.json", "review-process.json", "review-process-exit.json", "freeze-watch-process.json",
             "freeze-error.json", "summary.json", "manifest.json", "active-sources.jsonl",
             "newly-active-sources.jsonl", "source-status-after.jsonl", "remaining-sources.jsonl"]
    hashes = {}
    for name in names:
        source = out / name
        if source.is_file():
            archive.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, archive / name)
            hashes[name] = file_sha(source)
            if hashes[name] != file_sha(archive / name):
                raise ValueError("CONTROL_HISTORY_COPY_HASH_MISMATCH")
    if (out / "freeze-error.json").is_file():
        (out / "freeze-error.json").replace(archive / "freeze-error-original.json")
    write(archive / "archive-checks.json", dict(files=hashes, exact_copies=True, review_or_receipt_modified=False))
    return archive


def run_worker(command, out, repo, stamp):
    stdout_path = out / f"review-{stamp}-cpu-resume.stdout.log"
    stderr_path = out / f"review-{stamp}-cpu-resume.stderr.log"
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        worker = subprocess.Popen(command, cwd=repo, stdout=stdout, stderr=stderr,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        write(out / "review-process.json", dict(pid=worker.pid, launcher_pid=os.getpid(),
            supervisor="python-subprocess-wait-real-returncode", started_at=datetime.now().isoformat(),
            working_directory=str(repo), stdout=str(stdout_path), stderr=str(stderr_path),
            command=command, serving_profile=PROFILE, endpoint="http://127.0.0.1:11536",
            num_gpu=0, host_prompt_cache_mib=0, request_timeout_seconds=600,
            existing_hold_records_preserved=True, recover_transport_once=False, openai_api_calls=0))
        write(out / "freeze-watch-process.json", dict(pid=os.getpid(), worker_pid=worker.pid,
            combined_supervisor=True, freeze_loads_current_code_in_fresh_process=True,
            model_requests_by_supervisor=0, automatic_review_retry=False))
        code = worker.wait()
    # Popen.wait() is the OS exit result, unlike the prior PowerShell null value.
    write(out / "review-process-exit.json", dict(pid=worker.pid, exit_code=code,
        ended_at=datetime.now().isoformat(), state="OS_WORKER_EXIT_CONFIRMED"))
    return code


def supervise():
    if (OUT / "ready-for-evaluation.json").exists():
        raise ValueError("FROZEN_PACKAGE_CANNOT_START_ANOTHER_REVIEW")
    process_file = OUT / "review-process.json"
    if process_file.is_file() and process_alive(read(process_file)["pid"]):
        raise ValueError("EXISTING_DATA_WORKER_STILL_RUNNING_NO_DUPLICATE")
    lock = OUT / "data-supervisor.lock.json"
    if lock.is_file():
        if process_alive(read(lock)["pid"]):
            raise ValueError("EXISTING_DATA_SUPERVISOR_STILL_RUNNING_NO_DUPLICATE")
        previous = OUT / "revisions" / ("closed-supervisor-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
        previous.parent.mkdir(parents=True, exist_ok=True)
        lock.replace(previous)
    with lock.open("x", encoding="utf-8") as stream:
        json.dump(dict(pid=os.getpid(), at=datetime.now().isoformat(), automatic_retry=False), stream)
    archive_controls(OUT)
    from server.ollama_local import BASE, DIGEST, MODEL, OllamaClient, enforce_local_only
    if BASE != "http://127.0.0.1:11536":
        raise ValueError("DEDICATED_CPU_ENDPOINT_REQUIRED")
    enforce_local_only()
    identity = OllamaClient(receipts=OUT / "receipts")  # GET identity only, no generation.
    if identity.model != MODEL or identity.model_digest != DIGEST:
        raise ValueError("PINNED_LOCAL_MODEL_IDENTITY_REQUIRED")
    command = [sys.executable, "-X", "utf8", str(SCRIPT), "review", "--serving-profile", PROFILE]
    code = run_worker(command, OUT, REPO, datetime.now().strftime("%Y%m%d-%H%M%S"))
    if code:
        raise ValueError(f"REVIEW_WORKER_NONZERO_EXIT_{code}")
    completed = subprocess.run([sys.executable, "-X", "utf8", str(SCRIPT), "freeze"], cwd=REPO,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if completed.returncode:
        raise ValueError("CURRENT_CODE_FREEZE_CHILD_FAILED: " + completed.stderr[-3000:])
    # Do not write control records after the freeze child writes the ready marker.


if __name__ == "__main__":
    try:
        supervise()
    except Exception as error:
        if not (OUT / "ready-for-evaluation.json").exists():
            write(OUT / "freeze-error.json", dict(state="SUPERVISOR_STOPPED_NO_EVALUATION_MARKER",
                at=datetime.now().isoformat(), error_class=type(error).__name__, error=str(error),
                automatic_review_retry=False, openai_api_calls=0, supabase_ingestion="HOLD"))
        raise
