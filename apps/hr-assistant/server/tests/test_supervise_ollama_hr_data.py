import json
from pathlib import Path
import sys

from scripts import supervise_ollama_hr_data as supervisor


def test_actual_nonzero_worker_exit_is_preserved_not_recorded_as_null(tmp_path):
    code = supervisor.run_worker([sys.executable, "-c", "import sys; print('local probe'); sys.exit(7)"],
                                 tmp_path, tmp_path, "exit-probe")
    exit_record = json.loads((tmp_path / "review-process-exit.json").read_text(encoding="utf-8"))
    assert code == 7 and exit_record["exit_code"] == 7
    assert (tmp_path / "review-exit-probe-cpu-resume.stdout.log").read_bytes().strip() == b"local probe"


def test_archived_controls_preserve_failure_evidence_and_clear_stale_primary_error(tmp_path):
    failure = b'{"state":"old-http-failure"}\n'
    (tmp_path / "freeze-error.json").write_bytes(failure)
    (tmp_path / "review-process-exit.json").write_text('{"exit_code":null}', encoding="utf-8")
    archive = supervisor.archive_controls(tmp_path)
    assert (archive / "freeze-error.json").read_bytes() == failure
    assert (archive / "freeze-error-original.json").read_bytes() == failure
    assert not (tmp_path / "freeze-error.json").exists()
    assert json.loads((archive / "review-process-exit.json").read_text())["exit_code"] is None
