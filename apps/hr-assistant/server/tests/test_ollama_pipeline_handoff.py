"""Offline controller handoff tests: no live process, provider, or task inputs."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def module(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def lines(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(value, ensure_ascii=False) for value in values), encoding="utf-8")


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    p = module("pipeline_handoff_test", "ollama_hr_pipeline.py")
    base = module("pipeline_base_policy_fixture", "run_ollama_hr_960.py")
    repo = tmp_path / "repo"
    out = tmp_path / "outputs/task"
    run = out / "evaluation/local-v1"
    for key, value in dict(REPO=repo, OUT=out, ROOT=out / "pipeline", RUN=run).items():
        monkeypatch.setattr(p, key, value)
    for name in p.HANDOFF_CODE_FILES:
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("frozen fixture " + name, encoding="utf-8")
    cases = [dict(case_id=f"KEPCO-HR-FIXTURE-{i:04}", question=f"질문 {i}") for i in range(960)]
    questions = out / "golden/generation-questions.jsonl"
    lines(questions, cases)
    baseline = [case | dict(answer_rubric=dict(required_points=["기준"] * (2 if i < 882 else 1),
        must_not_claim=["금지"] * 3)) for i, case in enumerate(cases)]
    lines(out / "golden/baseline-golden.jsonl", baseline)
    lines(out / "golden/current-case-coverage-final.jsonl", [dict(case_id=c["case_id"]) for c in cases])
    gold_files = ["generation-questions.jsonl", "baseline-golden.jsonl", "current-case-coverage-final.jsonl"]
    dump(out / "golden/golden-freeze-manifest.json", dict(state="LOCAL_REVIEW_FINISHED_WITH_DOCUMENTED_HOLDS",
        original_required_points=1842, original_must_not_claim=2880,
        baseline_original_file_sha256=p.file_sha(out / "golden/baseline-golden.jsonl"),
        files={name: p.file_sha(out / "golden" / name) for name in gold_files}))
    sources = out / "data/active-sources.jsonl"
    lines(sources, [dict(id="S1", text="동결 원문")])
    manifest = out / "data/manifest.json"
    dump(manifest, dict(package_files={sources.name: p.file_sha(sources)}))
    dump(out / "data/ready-for-evaluation.json", dict(state="FROZEN_FOR_960",
        active_sources_sha256=p.file_sha(sources), manifest_sha256=p.file_sha(manifest)))
    dump(out / "preservation-before.json", dict(unique_files=1279))
    dump(run / "runtime-sources.json", [dict(id="S1", text="동결 원문")])
    protocol = dict(questions=960, requested_limit=None, questions_path=str(questions),
        recovery_policy=base.RECOVERY_POLICY,
        questions_sha256=p.file_sha(questions), generation_input_contains_gold_answers=False,
        generation_input_contains_rubrics=False, source_manifest=dict(source_path=str(sources),
            source_sha256=p.file_sha(sources), manifest_sha256=p.file_sha(manifest)),
        **{key: p.file_sha(repo / name) for key, name in p.CORE_GENERATION_FILES.items()})
    dump(run / "generation-protocol.json", protocol)
    for case in cases:
        response = dict(status="needs_review", paragraphs=[])
        dump(run / "answers" / (case["case_id"] + ".json"), dict(**case,
            question_sha256=p.hashlib.sha256(case["question"].encode()).hexdigest(),
            protocol_sha256=p.file_sha(run / "generation-protocol.json"),
            error=None, response=response, response_sha256=p.value_sha(response)))
    input_files = [run / "generation-protocol.json", run / "runtime-sources.json", sources, manifest,
        out / "data/ready-for-evaluation.json", out / "golden/golden-freeze-manifest.json",
        out / "golden/current-case-coverage-final.jsonl", questions, out / "preservation-before.json"]
    plan = dict(schema=p.PLAN_SCHEMA, state=p.PLAN_STATE, judge_profile=p.COMPACT_PROFILE,
        run=str(run), old_controller_pid=123,
        code_sha256={name: p.file_sha(repo / name) for name in p.HANDOFF_CODE_FILES},
        input_sha256={path.relative_to(out).as_posix(): p.file_sha(path) for path in input_files})
    plan_path = out / "pipeline/judge-profile-plan.json"
    dump(plan_path, plan)
    dump(p.ROOT / "state.json", dict(phase="preflight_judge_960", pid=123))
    return SimpleNamespace(p=p, plan=plan, plan_path=plan_path, cases=cases, run=run, out=out)


def test_frozen_resume_requires_960_identity_no_started_and_original_code(frozen):
    f = frozen
    assert f.p.validate_profile_plan(f.plan_path) == f.plan
    snapshot = f.p.validate_frozen_answers(f.plan)
    assert snapshot["questions"] == len(snapshot["answer_files_sha256"]) == 960
    path = f.run / "answers" / (f.cases[-1]["case_id"] + ".json")
    saved = path.read_bytes()
    path.unlink()
    with pytest.raises(ValueError, match="ALL_960_FINAL_ANSWER"):
        f.p.validate_frozen_answers(f.plan)
    path.write_bytes(saved)
    receipt = f.run / "receipts/interrupted.json"
    dump(receipt, dict(status="request_started"))
    with pytest.raises(ValueError, match="UNRESOLVED_STARTED"):
        f.p.validate_frozen_answers(f.plan)
    receipt.unlink()
    changed = json.loads(saved)
    changed["response"]["status"] = "answered"
    dump(path, changed)
    with pytest.raises(ValueError, match="ANSWER_FROZEN_IDENTITY_MISMATCH"):
        f.p.validate_frozen_answers(f.plan)
    path.write_bytes(saved)
    core = f.p.REPO / "server/hr_ollama.py"
    core.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="GENERATION_CODE_IDENTITY_CHANGED"):
        f.p.validate_frozen_answers(f.plan)
    with pytest.raises(ValueError, match="HANDOFF_FILE_HASH_MISMATCH"):
        f.p.validate_profile_plan(f.plan_path)


def test_launch_is_detached_clean_and_does_not_write_old_state_or_launch_twice(frozen, monkeypatch):
    f = frozen
    identity = dict(pid=123, creation_filetime=456, image_path="fixture-python.exe")
    monkeypatch.setattr(f.p, "process_identity", lambda pid: identity)
    monkeypatch.setenv("OPENAI_API_KEY", "fixture-not-a-real-key")
    monkeypatch.setenv("HTTPS_PROXY", "fixture-proxy")
    calls = []
    # Replace this module's subprocess reference, not the shared stdlib Popen
    # used by pytest plugins or unrelated threads.
    subprocess_fixture = SimpleNamespace(**{name: getattr(f.p.subprocess, name) for name in
        ("DEVNULL", "DETACHED_PROCESS", "CREATE_NEW_PROCESS_GROUP", "CREATE_NO_WINDOW")})
    subprocess_fixture.Popen = lambda argv, **kw: calls.append((argv, kw)) or SimpleNamespace(pid=789)
    monkeypatch.setattr(f.p, "subprocess", subprocess_fixture)
    state_before = (f.p.ROOT / "state.json").read_bytes()
    record_path = f.p.launch_controlled_handoff(f.plan_path)
    record = f.p.load(record_path)
    assert record["old_controller_identity"] == identity
    assert record["old_controller_stop_requested"] is False
    assert len(record["frozen_answers"]["answer_files_sha256"]) == 960
    argv, kwargs = calls[0]
    assert "--resume-frozen-answers" in argv and "--wait-for-controller-pid" in argv
    assert kwargs["stdin"] == f.p.subprocess.DEVNULL and kwargs["close_fds"] is True
    assert "OPENAI_API_KEY" not in kwargs["env"] and "HTTPS_PROXY" not in kwargs["env"]
    assert kwargs["env"]["OLLAMA_NO_CLOUD"] == "1"
    if f.p.os.name == "nt":
        assert kwargs["creationflags"] & f.p.subprocess.DETACHED_PROCESS
        assert kwargs["creationflags"] & f.p.subprocess.CREATE_NO_WINDOW
    assert (f.p.ROOT / "state.json").read_bytes() == state_before
    with pytest.raises(FileExistsError):
        f.p.launch_controlled_handoff(f.plan_path)
    assert len(calls) == 1


def test_resume_waits_then_locks_before_state_and_never_regenerates(tmp_path, monkeypatch):
    p = module("pipeline_resume_order_test", "ollama_hr_pipeline.py")
    monkeypatch.setattr(p, "OUT", tmp_path)
    monkeypatch.setattr(p, "ROOT", tmp_path / "pipeline")
    monkeypatch.setattr(p, "RUN", tmp_path / "evaluation/local-v1")
    plan_path = p.ROOT / "judge-profile-plan.json"
    dump(plan_path, dict(fixture=True))
    snapshot = dict(answer_snapshot_sha256="frozen")
    record_path = p.ROOT / "handoff/fixture/launch.json"
    record = dict(schema="klink-hr-controller-handoff-v1", judge_profile=p.COMPACT_PROFILE,
        old_controller_identity=dict(pid=123), run=str(p.RUN), plan_path=str(plan_path),
        plan_sha256=p.file_sha(plan_path), frozen_answers=snapshot)
    dump(record_path, record)
    dump(tmp_path / "preservation-before.json", dict(unique_files=1279))
    events = []
    monkeypatch.setattr(p, "system_awake", lambda active: events.append(("awake", active)))
    monkeypatch.setattr(p, "validate_profile_plan", lambda *a: dict(old_controller_pid=123))
    monkeypatch.setattr(p, "wait_for_controller_exit", lambda *a: events.append(("native_exit", True)))
    monkeypatch.setattr(p, "acquire_resume_lock", lambda: events.append(("lock", True)))
    monkeypatch.setattr(p, "validate_frozen_answers", lambda *a, **kw: copy.deepcopy(snapshot))
    monkeypatch.setattr(p, "choose_judge_profile", lambda *a: p.COMPACT_PROFILE)
    monkeypatch.setattr(p, "selected_main_profile", lambda: None)

    def state(phase, **kwargs):
        assert ("native_exit", True) in events and ("lock", True) in events
        events.append(("state", phase))

    def phase(name, *args):
        events.append(("phase", name))
        if name == "summarize_960":
            dump(p.RUN / "summary.json", dict(answers=960, judgments=960, answer_execution_errors=0, judge_errors=0))
        if name in {"verify_960", "preservation"}:
            output = Path(args[args.index("--output") + 1])
            dump(output, dict(passed=True, protected_files_checked=1279))

    monkeypatch.setattr(p, "state", state)
    monkeypatch.setattr(p, "run", phase)
    p.resume_frozen_answers(SimpleNamespace(handoff_record=record_path, judge_profile=p.COMPACT_PROFILE, wait_for_controller_pid=123))
    assert events[:3] == [("awake", True), ("native_exit", True), ("lock", True)]
    assert events[-1] == ("awake", False)
    phases = [value for kind, value in events if kind == "phase"]
    assert phases == ["compact_judge_960", "summarize_960", "verify_960", "preservation", "report"]
    assert ("state", "completed") in events
    events.clear()
    monkeypatch.setattr(p, "wait_for_controller_exit", lambda *a: (_ for _ in ()).throw(ValueError("identity changed")))
    with pytest.raises(ValueError, match="identity changed"):
        p.resume_frozen_answers(SimpleNamespace(handoff_record=record_path, judge_profile=p.COMPACT_PROFILE, wait_for_controller_pid=123))
    assert events == [("awake", True), ("awake", False)]
    events.clear()
    monkeypatch.setattr(p, "wait_for_controller_exit", lambda *a: events.append(("native_exit", True)))
    selected = {"changed": False}

    def select_then_change(*args):
        selected["changed"] = True
        return p.COMPACT_PROFILE

    monkeypatch.setattr(p, "choose_judge_profile", select_then_change)
    monkeypatch.setattr(p, "validate_frozen_answers", lambda *a, **kw:
        dict(answer_snapshot_sha256="changed") if selected["changed"] else copy.deepcopy(snapshot))
    with pytest.raises(ValueError, match="FROZEN_ANSWERS_CHANGED_BEFORE_MAIN_JUDGE"):
        p.resume_frozen_answers(SimpleNamespace(handoff_record=record_path, judge_profile=p.COMPACT_PROFILE, wait_for_controller_pid=123))
    assert not any(kind == "phase" for kind, _ in events)


def test_failed_functional_pilot_falls_back_without_using_score_or_changing_started_profile(tmp_path, monkeypatch):
    p = module("pipeline_selection_test", "ollama_hr_pipeline.py")
    monkeypatch.setattr(p, "OUT", tmp_path)
    monkeypatch.setattr(p, "RUN", tmp_path / "evaluation/local-v1")
    directory = tmp_path / "handoff"
    directory.mkdir()
    marker_path = tmp_path / "pilot-compact-body-refs-v1/compact-pilot-verification.json"
    dump(marker_path, dict(state="CHECK_FAILED", judge_driver_profile=p.COMPACT_PROFILE, semantic_complete=3))
    marker_before = marker_path.read_bytes()
    calls = []

    def phase(name, *args):
        calls.append(name)
        if name == "compact_preflight":
            dump(p.RUN / "compact-judge-preflight.json", dict(summary=dict(state="PASSED", judge_driver_profile=p.COMPACT_PROFILE)))
        if name == "compact_pilot":raise RuntimeError("PHASE_FAILED:compact_pilot")

    monkeypatch.setattr(p, "run", phase)
    record = dict(plan_sha256="approved-code", frozen_answers=dict(answer_snapshot_sha256="answers"))
    assert p.choose_judge_profile({}, record, directory) == "legacy-body-quotes-v1"
    assert calls == ["compact_preflight", "compact_pilot"]
    assert marker_path.read_bytes() == marker_before
    dump(p.RUN / "judge-protocol.json", dict(judge_driver_profile=p.COMPACT_PROFILE))
    with pytest.raises(ValueError, match="PROFILE_CHANGE_FORBIDDEN"):
        p.choose_judge_profile({}, record, directory)
    (p.RUN / "judge-protocol.json").unlink()
    passed_directory = tmp_path / "passed-handoff"
    passed_directory.mkdir()
    dump(marker_path, dict(state="PASSED", judge_driver_profile=p.COMPACT_PROFILE,
                          functional_only_not_answer_accuracy=True, semantic_complete=0))

    def successful_phase(name, *args):
        if name == "compact_preflight":
            dump(p.RUN / "compact-judge-preflight.json", dict(summary=dict(state="PASSED", judge_driver_profile=p.COMPACT_PROFILE)))

    monkeypatch.setattr(p, "run", successful_phase)
    assert p.choose_judge_profile({}, record, passed_directory) == p.COMPACT_PROFILE


def test_preflight_cli_is_legacy_without_plan_and_handoff_exits_75_only_when_selected(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    gate = module("preflight_handoff_cli_test", "preflight_ollama_hr_judge.py")
    monkeypatch.setattr(gate, "OUTPUT", tmp_path)
    monkeypatch.setattr(gate, "enforce_local_only", lambda: None)
    calls = []
    monkeypatch.setattr(gate, "audit", lambda args: calls.append("legacy") or True)
    argv = ["preflight", "--run", str(tmp_path / "evaluation/local-v1"), "--output", str(tmp_path / "check.json")]
    monkeypatch.setattr(sys, "argv", argv)
    gate.main()
    assert calls == ["legacy"]
    dump(tmp_path / "pipeline/judge-profile-plan.json", dict(fixture=True))
    monkeypatch.setitem(sys.modules, "ollama_hr_pipeline", SimpleNamespace(
        launch_controlled_handoff=lambda *args: calls.append("controlled-launch") or tmp_path / "launch.json"))
    with pytest.raises(SystemExit) as error:
        gate.main()
    assert error.value.code == 75 and calls == ["legacy", "controlled-launch"]
    monkeypatch.setattr(sys, "argv", argv + ["--no-handoff"])
    gate.main()
    assert calls[-1] == "legacy"


def test_native_wait_rejects_reused_pid_and_waits_on_the_open_handle(monkeypatch):
    p = module("pipeline_native_wait_test", "ollama_hr_pipeline.py")
    events = []
    results = iter([258, 0])

    def wait(handle, milliseconds):
        events.append((handle, milliseconds))
        return next(results)

    kernel = SimpleNamespace(WaitForSingleObject=wait, CloseHandle=lambda handle: events.append(("closed", handle)))
    monkeypatch.setattr(p, "_native_process", lambda pid: (kernel, 999))
    identity = dict(pid=123, creation_filetime=456, image_path="python.exe")
    monkeypatch.setattr(p, "_native_identity", lambda *args: identity)
    with pytest.raises(ValueError, match="PID_REUSED_OR_IDENTITY_CHANGED"):
        p.wait_for_controller_exit(123, identity | dict(creation_filetime=1))
    assert events == [("closed", 999)]
    events.clear()
    p.wait_for_controller_exit(123, identity)
    assert events == [(999, 1000), (999, 1000), ("closed", 999)]


def test_explicit_generation_resume_preserves_successes_and_skips_preparation(tmp_path, monkeypatch):
    p = module("pipeline_generation_resume_test", "ollama_hr_pipeline.py")
    for key, value in dict(OUT=tmp_path / "out", ROOT=tmp_path / "out/pipeline",
                           RUN=tmp_path / "out/evaluation/local-v1", REPO=tmp_path / "repo").items():
        monkeypatch.setattr(p, key, value)
    paths = [p.OUT / "data/active-sources.jsonl", p.OUT / "data/manifest.json",
        p.OUT / "data/ready-for-evaluation.json", p.OUT / "golden/golden-freeze-manifest.json",
        p.OUT / "golden/generation-questions.jsonl", p.OUT / "golden/baseline-golden.jsonl",
        p.OUT / "golden/current-case-coverage-final.jsonl", p.OUT / "golden/essential-condition-checks.jsonl",
        p.RUN / "generation-protocol.json", p.RUN / "runtime-sources.json"]
    paths += [p.REPO / name for name in p.CORE_GENERATION_FILES.values()]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("frozen", encoding="utf-8")
    existing = p.RUN / "answers/C1.json"
    dump(existing, dict(fixture="successful preserved checkpoint"))
    original_bytes = existing.read_bytes()
    partial = dict(completed_checkpoints=601, answer_files_sha256={"C1": p.file_sha(existing)}, answer_snapshot_sha256="601-snapshot")
    events = []
    recovery_flags = []
    expected_recovery = {"enabled": False}

    def validate(*args, **kwargs):
        events.append(("validate", kwargs.get("require_complete", True)))
        if kwargs.get("require_complete") is False:
            recovery_flags.append(kwargs.get("allow_transport_recovery"))
            return copy.deepcopy(partial)
        return dict(answer_files_sha256={"C1": p.file_sha(existing), "C2": p.file_sha(p.RUN / "answers/C2.json")})

    monkeypatch.setattr(p, "validate_frozen_answers", validate)
    monkeypatch.setattr(p, "system_awake", lambda active: events.append(("awake", active)))
    monkeypatch.setattr(p, "acquire_resume_lock", lambda: events.append(("lock", True)))
    monkeypatch.setattr(p, "state", lambda phase, **kwargs: events.append(("state", phase)))

    def phase(name, *args):
        assert name == "answers_960" and args[args.index("--phase") + 1] == "answers"
        assert ("--recover-transport-once" in args) is expected_recovery["enabled"]
        assert existing.read_bytes() == original_bytes
        dump(p.RUN / "answers/C2.json", dict(fixture="new checkpoint"))
        events.append(("phase", name))

    def continue_after(sources, verify):
        verify()
        events.append(("continue", "post-generation-preflight"))

    monkeypatch.setattr(p, "run", phase)
    monkeypatch.setattr(p, "continue_legacy_after_answers", continue_after)
    p.main(["--resume-generation-checkpoints"])
    assert events[:3] == [("awake", True), ("lock", True), ("validate", False)]
    assert ("validate", True) in events and ("continue", "post-generation-preflight") in events
    assert events[-1] == ("awake", False) and existing.read_bytes() == original_bytes
    assert recovery_flags == [False]
    events.clear()
    expected_recovery["enabled"] = True
    p.main(["--resume-generation-checkpoints", "--recover-transport-once"])
    assert recovery_flags == [False, True]
    assert ("continue", "post-generation-preflight") in events
    assert existing.read_bytes() == original_bytes
    events.clear()
    with pytest.raises(ValueError, match="TRANSPORT_RECOVERY_REQUIRES_EXPLICIT_GENERATION_RESUME"):
        p.main(["--recover-transport-once"])
    with pytest.raises(ValueError, match="GENERATION_RESUME_AND_HANDOFF_MODES_ARE_EXCLUSIVE"):
        p.main(["--resume-generation-checkpoints", "--resume-frozen-answers", "--recover-transport-once"])
    assert events == []
    events.clear()

    def corrupt_success(name, *args):
        existing.write_text("unexpected overwrite", encoding="utf-8")

    monkeypatch.setattr(p, "run", corrupt_success)
    with pytest.raises(ValueError, match="EXISTING_SUCCESSFUL_ANSWER_CHECKPOINT_CHANGED"):
        p.main(["--resume-generation-checkpoints"])
    assert not any(kind == "continue" for kind, _ in events)


def test_manual_transport_recovery_gate_is_read_only_and_rejects_nontransport_or_used_claims(frozen, monkeypatch):
    f = frozen
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import run_ollama_hr_960 as base
    monkeypatch.setattr(base, "OllamaClient", lambda *a, **kw: pytest.fail("Recovery gate constructed a model client"))
    case = f.cases[-1]
    path = f.run / "answers" / (case["case_id"] + ".json")
    receipt = dict(id="transport-fixture", provider="ollama", endpoint=base.BASE + "/api/generate",
        model_digest=base.DIGEST, phase="answer", status="error", safe_error_type="RemoteDisconnected",
        token_usage_known=False)
    receipt_path = f.run / "receipts" / (receipt["id"] + ".json")
    dump(receipt_path, receipt)
    answer = f.p.load(path)
    answer.update(error=dict(type="RemoteDisconnected", code="LOCAL_EXECUTION_ERROR"),
        response=dict(status="execution_error", paragraphs=[], provider_calls=[receipt]))
    answer["response_sha256"] = f.p.value_sha(answer["response"])
    dump(path, answer)
    prior = {item: item.read_bytes() for item in (path, receipt_path)}
    with pytest.raises(ValueError, match="ANSWER_EXECUTION_ERROR_REQUIRES_REVIEW"):
        f.p.validate_frozen_answers(require_complete=False)
    snapshot = f.p.validate_frozen_answers(require_complete=False, allow_transport_recovery=True)
    assert snapshot["completed_checkpoints"] == 960 and snapshot["successful_checkpoints"] == 959
    assert case["case_id"] not in snapshot["answer_files_sha256"]
    candidate = snapshot["transport_recovery_candidates"][case["case_id"]]
    assert candidate["checkpoint_sha256"] == f.p.file_sha(path)
    assert candidate["receipt_files_sha256"] == {receipt_path.relative_to(f.run).as_posix(): f.p.file_sha(receipt_path)}
    assert all(item.read_bytes() == data for item, data in prior.items())
    assert not (f.run / "transport-recovery-claims").exists()
    assert not (f.run / "transport-recovery-archive").exists()
    protocol = f.p.load(f.run / "generation-protocol.json")
    for error_type, http_status in (("LocalModelError", None), ("HTTPError", 400)):
        rejected = copy.deepcopy(answer)
        rejected["error"]["type"] = error_type
        rejected["response"]["provider_calls"][0].update(safe_error_type=error_type, http_status=http_status)
        with pytest.raises(ValueError, match="NOT_RECOVERABLE_TRANSPORT"):
            f.p.validate_transport_recovery_checkpoint(f.run, case["case_id"], path, rejected, protocol)
    with pytest.raises(ValueError, match="FROZEN_TRANSPORT_RECOVERY_POLICY_CHANGED"):
        f.p.validate_transport_recovery_checkpoint(f.run, case["case_id"], path, answer, protocol | dict(recovery_policy={}))
    dump(receipt_path, receipt | dict(model_digest="wrong-model"))
    with pytest.raises(ValueError, match="RECEIPT_IDENTITY_MISMATCH"):
        f.p.validate_transport_recovery_checkpoint(f.run, case["case_id"], path, answer, protocol)
    receipt_path.write_bytes(prior[receipt_path])
    dump(f.run / "transport-recovery-claims/answers" / (case["case_id"] + ".json"), dict(already_used=True))
    with pytest.raises(ValueError, match="TRANSPORT_RECOVERY_ONCE_ALREADY_USED"):
        f.p.validate_transport_recovery_checkpoint(f.run, case["case_id"], path, answer, protocol)
    assert all(item.read_bytes() == data for item, data in prior.items())
