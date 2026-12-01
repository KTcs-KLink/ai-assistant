"""Durable ordered local experiment, with immutable input gates and phase logs."""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

REPO=Path(__file__).resolve().parents[1]
WORKSPACE=REPO.parent
OUT=WORKSPACE/'outputs/klink_hr_ollama_20261111'
ROOT=OUT/'pipeline'
RUN=OUT/'evaluation/local-v1'
CONTROLLER_LOCK=None
HAS_CONTROLLER_LOCK=False
COMPACT_PROFILE='compact-body-refs-v1'
PLAN_SCHEMA='klink-hr-judge-profile-plan-v1'
PLAN_STATE='PENDING_POST_GENERATION_HANDOFF'
CORE_GENERATION_FILES={'runtime_sha256':'server/hr_ollama.py','transport_sha256':'server/ollama_local.py','runner_sha256':'scripts/run_ollama_hr_960.py'}
HANDOFF_CODE_FILES=set(CORE_GENERATION_FILES.values())|{'scripts/ollama_hr_pipeline.py','scripts/preflight_ollama_hr_judge.py',
    'scripts/run_ollama_hr_compact_judge.py','scripts/verify_ollama_hr_run.py','server/hr_judge_contract.py',
    'scripts/hr_ollama_preservation.py','scripts/report_ollama_hr_run.py'}


def load(path):
    try:return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return {}


def file_sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def value_sha(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def read_rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def checked_path(root,relative):
    if Path(relative).is_absolute():raise ValueError('HANDOFF_PATH_OUTSIDE_PROJECT')
    candidate=(root/relative).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise ValueError('HANDOFF_PATH_OUTSIDE_PROJECT')
    return candidate


def check_hashes(root,hashes):
    if not isinstance(hashes,dict) or not hashes:raise ValueError('HANDOFF_HASHES_REQUIRED')
    for relative,expected in hashes.items():
        if file_sha(checked_path(root,relative))!=expected:raise ValueError('HANDOFF_FILE_HASH_MISMATCH:'+relative)


def assert_no_main_judge(run=RUN):
    if (run/'judge-protocol.json').exists() or any((run/'judgments').glob('*.json')):
        raise ValueError('MAIN_JUDGE_ALREADY_STARTED_NO_PROFILE_CHANGE')


def validate_profile_plan(path,run=None):
    run=Path(run or RUN).resolve()
    plan=load(path)
    if (plan.get('schema')!=PLAN_SCHEMA or plan.get('state')!=PLAN_STATE or
        plan.get('judge_profile')!=COMPACT_PROFILE or Path(plan.get('run','')).resolve()!=run or run!=RUN.resolve()):
        raise ValueError('INVALID_PENDING_JUDGE_PROFILE_PLAN')
    if not isinstance(plan.get('old_controller_pid'),int) or plan['old_controller_pid']<=0:
        raise ValueError('OLD_CONTROLLER_IDENTITY_REQUIRED')
    codes=plan.get('code_sha256',{})
    if not HANDOFF_CODE_FILES.issubset(codes):raise ValueError('HANDOFF_CRITICAL_CODE_HASHES_REQUIRED')
    check_hashes(REPO,codes)
    required_inputs={str((run/'generation-protocol.json').relative_to(OUT.resolve())).replace('\\','/'),
        str((run/'runtime-sources.json').relative_to(OUT.resolve())).replace('\\','/'),
        'data/active-sources.jsonl','data/manifest.json','data/ready-for-evaluation.json',
        'golden/golden-freeze-manifest.json','golden/current-case-coverage-final.jsonl',
        'golden/generation-questions.jsonl','preservation-before.json'}
    if not required_inputs.issubset(plan.get('input_sha256',{})):
        raise ValueError('HANDOFF_FROZEN_INPUT_HASHES_REQUIRED')
    check_hashes(OUT,plan['input_sha256'])
    return plan


def validate_transport_recovery_checkpoint(run,case_id,path,answer,protocol):
    """Read-only counterpart of the frozen base runner's recovery prerequisites."""
    # Importing the frozen helper does not construct a model client.
    scripts=str(Path(__file__).resolve().parent)
    if scripts not in sys.path:sys.path.insert(0,scripts)
    import run_ollama_hr_960 as base
    receipts=base.transport_receipts(answer,'answers')
    error=answer.get('error')
    if (not receipts or answer['response'].get('status')!='execution_error' or not isinstance(error,dict) or
        error.get('code')!='LOCAL_EXECUTION_ERROR' or error.get('type') not in {row['safe_error_type'] for row in receipts}):
        raise ValueError('ANSWER_EXECUTION_ERROR_NOT_RECOVERABLE_TRANSPORT:'+case_id)
    if protocol.get('recovery_policy')!=base.RECOVERY_POLICY:
        raise ValueError('FROZEN_TRANSPORT_RECOVERY_POLICY_CHANGED')
    if not re.fullmatch(r'[A-Za-z0-9_-]+',case_id):raise ValueError('UNSAFE_TRANSPORT_RECOVERY_ID')
    run=Path(run).resolve();path=Path(path).resolve()
    if not path.is_relative_to(run):raise ValueError('RECOVERY_CHECKPOINT_OUTSIDE_RUN')
    physical={}
    for receipt in receipts:
        rp=(run/'receipts'/(receipt['id']+'.json')).resolve()
        if not rp.is_relative_to(run) or not rp.is_file():raise ValueError('TRANSPORT_RECEIPT_REQUIRED_BEFORE_RECOVERY')
        actual=load(rp)
        if any(key not in actual or actual[key]!=value for key,value in receipt.items() if key!='response_text'):
            raise ValueError('TRANSPORT_CHECKPOINT_RECEIPT_IDENTITY_MISMATCH')
        physical[rp.relative_to(run).as_posix()]=file_sha(rp)
    checkpoint_hash=file_sha(path)
    archive=(run/'transport-recovery-archive/answers'/case_id/('once-'+checkpoint_hash[:16])).resolve()
    claim=(run/'transport-recovery-claims/answers'/(case_id+'.json')).resolve()
    if not archive.is_relative_to(run) or not claim.is_relative_to(run):raise ValueError('RECOVERY_ARCHIVE_OUTSIDE_RUN')
    if claim.exists():raise ValueError('TRANSPORT_RECOVERY_ONCE_ALREADY_USED:'+case_id)
    return dict(checkpoint_sha256=checkpoint_hash,receipt_files_sha256=physical,
        receipt_ids=[row['id'] for row in receipts],recovery_policy=base.RECOVERY_POLICY)


def validate_frozen_answers(plan=None,run=None,require_no_judge=True,require_complete=True,allow_transport_recovery=False):
    """Read-only identity checks; never rebase, freeze, generate, or load a model."""
    run=Path(run or RUN)
    if require_no_judge:assert_no_main_judge(run)
    protocol=load(run/'generation-protocol.json')
    for field,relative in CORE_GENERATION_FILES.items():
        if protocol.get(field)!=file_sha(REPO/relative):raise ValueError('GENERATION_CODE_IDENTITY_CHANGED:'+relative)
    if protocol.get('requested_limit') is not None or protocol.get('questions')!=960:
        raise ValueError('FULL_ORIGINAL_960_GENERATION_REQUIRED')
    if protocol.get('generation_input_contains_gold_answers') is not False or protocol.get('generation_input_contains_rubrics') is not False:
        raise ValueError('GENERATION_GOLD_SEPARATION_NOT_FROZEN')
    questions=OUT/'golden/generation-questions.jsonl'
    if Path(protocol.get('questions_path','')).resolve()!=questions.resolve() or file_sha(questions)!=protocol.get('questions_sha256'):
        raise ValueError('FROZEN_QUESTIONS_CHANGED')
    cases=read_rows(questions);by_id={row['case_id']:row for row in cases}
    if len(cases)!=960 or len(by_id)!=960 or any(set(row)!={'case_id','question'} for row in cases):
        raise ValueError('EXACTLY_960_QUESTION_ONLY_RECORDS_REQUIRED')
    sources=OUT/'data/active-sources.jsonl';manifest_path=OUT/'data/manifest.json'
    manifest=load(manifest_path);ready=load(OUT/'data/ready-for-evaluation.json');source_info=protocol.get('source_manifest',{})
    if (ready.get('state')!='FROZEN_FOR_960' or ready.get('active_sources_sha256')!=file_sha(sources) or
        ready.get('manifest_sha256')!=file_sha(manifest_path) or source_info.get('source_sha256')!=file_sha(sources) or
        source_info.get('manifest_sha256')!=file_sha(manifest_path) or Path(source_info.get('source_path','')).resolve()!=sources.resolve()):
        raise ValueError('FROZEN_SOURCE_PROFILE_CHANGED')
    check_hashes(OUT/'data',manifest.get('package_files'))
    freeze=load(OUT/'golden/golden-freeze-manifest.json')
    if freeze.get('state')!='LOCAL_REVIEW_FINISHED_WITH_DOCUMENTED_HOLDS':raise ValueError('FROZEN_GOLD_REQUIRED')
    check_hashes(OUT/'golden',freeze.get('files'))
    baseline=read_rows(OUT/'golden/baseline-golden.jsonl')
    if ({row['case_id']:row['question'] for row in baseline}!={key:row['question'] for key,row in by_id.items()} or
        len(baseline)!=960 or freeze.get('original_required_points')!=1842 or freeze.get('original_must_not_claim')!=2880 or
        sum(len(row['answer_rubric']['required_points']) for row in baseline)!=1842 or
        sum(len(row['answer_rubric']['must_not_claim']) for row in baseline)!=2880 or
        freeze.get('baseline_original_file_sha256')!=file_sha(OUT/'golden/baseline-golden.jsonl')):
        raise ValueError('FROZEN_ORIGINAL_GOLD_IDENTITY_CHANGED')
    coverage=read_rows(OUT/'golden/current-case-coverage-final.jsonl')
    if len(coverage)!=960 or {row['case_id'] for row in coverage}!=set(by_id):raise ValueError('FINAL_COVERAGE_CASE_SET_CHANGED')
    paths={path.stem:path for path in (run/'answers').glob('*.json')}
    if set(paths)-set(by_id) or (require_complete and set(paths)!=set(by_id)):
        raise ValueError('ALL_960_FINAL_ANSWER_CHECKPOINTS_REQUIRED')
    if allow_transport_recovery and require_complete:
        raise ValueError('TRANSPORT_RECOVERY_ALLOWED_ONLY_FOR_PARTIAL_GENERATION_RESUME')
    protocol_sha=file_sha(run/'generation-protocol.json');answer_hashes={};recovery={}
    for case_id,path in paths.items():
        answer=load(path);response=answer.get('response')
        if (answer.get('case_id')!=case_id or answer.get('question')!=by_id[case_id]['question'] or
            answer.get('question_sha256')!=hashlib.sha256(by_id[case_id]['question'].encode()).hexdigest() or
            answer.get('protocol_sha256')!=protocol_sha or not isinstance(response,dict) or
            answer.get('response_sha256')!=value_sha(response)):
            raise ValueError('ANSWER_FROZEN_IDENTITY_MISMATCH:'+case_id)
        if answer.get('error') or response.get('status') not in {'answered','needs_review'}:
            if not allow_transport_recovery:raise ValueError('ANSWER_EXECUTION_ERROR_REQUIRES_REVIEW:'+case_id)
            recovery[case_id]=validate_transport_recovery_checkpoint(run,case_id,path,answer,protocol)
            continue
        answer_hashes[case_id]=file_sha(path)
    for path in (run/'receipts').glob('*.json'):
        receipt=json.loads(path.read_text(encoding='utf-8-sig'))
        if receipt.get('status')=='request_started':raise ValueError('UNRESOLVED_STARTED_REQUEST_BEFORE_HANDOFF')
    snapshot=dict(answer_files_sha256=answer_hashes,answer_snapshot_sha256=value_sha(answer_hashes),
        generation_protocol_sha256=protocol_sha,questions=960,completed_checkpoints=len(paths),source_manifest_sha256=file_sha(manifest_path),
        frozen_golden_manifest_sha256=file_sha(OUT/'golden/golden-freeze-manifest.json'))
    if allow_transport_recovery:
        snapshot.update(successful_checkpoints=len(answer_hashes),transport_recovery_candidates=recovery)
    return snapshot


def clean_child_environment():
    env={k:v for k,v in os.environ.items() if k.upper() in {
        'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','USERPROFILE','LOCALAPPDATA','APPDATA','HOMEDRIVE','HOMEPATH','COMSPEC','PATHEXT'}}
    env.update(PYTHONIOENCODING='utf-8',PYTHONUNBUFFERED='1',OPENBLAS_NUM_THREADS='2',OMP_NUM_THREADS='2',
        MKL_NUM_THREADS='2',KLINK_SUPABASE_HOLD='1',OLLAMA_NO_CLOUD='1',HF_HUB_OFFLINE='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    return env


def _native_process(pid):
    import ctypes
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];kernel.OpenProcess.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.OpenProcess(0x100000|0x1000,False,pid)
    if not handle:
        error=ctypes.get_last_error()
        if error==87:return None
        raise OSError(error,'Cannot open old controller process')
    return kernel,handle


def _native_identity(kernel,handle,pid):
    import ctypes
    from ctypes import wintypes
    times=[wintypes.FILETIME() for _ in range(4)]
    kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
    if not kernel.GetProcessTimes(handle,*[ctypes.byref(value) for value in times]):raise ctypes.WinError(ctypes.get_last_error())
    image=ctypes.create_unicode_buffer(32768);size=wintypes.DWORD(len(image))
    kernel.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
    if not kernel.QueryFullProcessImageNameW(handle,0,image,ctypes.byref(size)):raise ctypes.WinError(ctypes.get_last_error())
    return dict(pid=pid,creation_filetime=(times[0].dwHighDateTime<<32)|times[0].dwLowDateTime,image_path=image.value)


def process_identity(pid):
    if os.name!='nt':raise RuntimeError('CONTROLLED_HANDOFF_REQUIRES_WINDOWS_NATIVE_PROCESS_IDENTITY')
    opened=_native_process(pid)
    if opened is None:raise ValueError('OLD_CONTROLLER_ALREADY_EXITED_BEFORE_HANDOFF')
    kernel,handle=opened
    try:return _native_identity(kernel,handle,pid)
    finally:kernel.CloseHandle(handle)


def wait_for_controller_exit(pid,expected):
    import ctypes
    from ctypes import wintypes
    opened=_native_process(pid)
    if opened is None:return
    kernel,handle=opened
    try:
        if _native_identity(kernel,handle,pid)!=expected:raise ValueError('OLD_CONTROLLER_PID_REUSED_OR_IDENTITY_CHANGED')
        kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD];kernel.WaitForSingleObject.restype=wintypes.DWORD
        while True:
            result=kernel.WaitForSingleObject(handle,1000)
            if result==0:return
            if result!=258:raise ctypes.WinError(ctypes.get_last_error())
    finally:kernel.CloseHandle(handle)


def system_awake(active):
    if os.name=='nt':
        import ctypes
        if not ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if active else 0x80000000):
            raise ctypes.WinError()


def launch_controlled_handoff(plan_path,run=None):
    """Called only by the freshly launched legacy preflight CLI, after all answers."""
    run=Path(run or RUN);plan=validate_profile_plan(plan_path,run);snapshot=validate_frozen_answers(plan,run)
    old=load(ROOT/'state.json')
    if old.get('pid')!=plan['old_controller_pid'] or old.get('phase')!='preflight_judge_960':
        raise ValueError('OLD_CONTROLLER_NOT_AT_POST_GENERATION_PREFLIGHT')
    identity=process_identity(plan['old_controller_pid'])
    if plan.get('old_controller_creation_filetime') not in (None,identity['creation_filetime']):
        raise ValueError('OLD_CONTROLLER_CREATION_IDENTITY_MISMATCH')
    directory=ROOT/'handoff'/(file_sha(plan_path)[:16]+'-'+str(plan['old_controller_pid']))
    directory.mkdir(parents=True,exist_ok=True)
    record_path=directory/'launch.json'
    record=dict(schema='klink-hr-controller-handoff-v1',state='INTENT_RECORDED_BEFORE_DETACHED_LAUNCH',
        plan_path=str(Path(plan_path).resolve()),plan_sha256=file_sha(plan_path),judge_profile=COMPACT_PROFILE,
        old_controller_identity=identity,run=str(run.resolve()),frozen_answers=snapshot,
        model_calls=0,old_controller_stop_requested=False)
    with record_path.open('x',encoding='utf-8') as stream:json.dump(record,stream,ensure_ascii=False,indent=2)
    stdout=directory/'controller.stdout.log';stderr=directory/'controller.stderr.log'
    argv=[sys.executable,'-X','utf8','-u',str(REPO/'scripts/ollama_hr_pipeline.py'),
        '--resume-frozen-answers','--wait-for-controller-pid',str(plan['old_controller_pid']),
        '--judge-profile',COMPACT_PROFILE,'--handoff-record',str(record_path)]
    flags=(subprocess.DETACHED_PROCESS|subprocess.CREATE_NEW_PROCESS_GROUP|subprocess.CREATE_NO_WINDOW) if os.name=='nt' else 0
    with stdout.open('ab') as output,stderr.open('ab') as error:
        child=subprocess.Popen(argv,cwd=REPO,env=clean_child_environment(),stdin=subprocess.DEVNULL,
            stdout=output,stderr=error,close_fds=True,creationflags=flags)
    write(directory/'spawn.json',dict(pid=child.pid,command=argv,stdout=str(stdout),stderr=str(stderr),
        creationflags=flags,stdin='DEVNULL',environment_policy='ALLOWLISTED_OS_VARIABLES_ONLY',
        exit_code_for_old_preflight=75,model_calls=0,old_process_stop_requested=False))
    return record_path


def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    tmp.replace(path)


def state(phase,**kwargs):
    write(ROOT/'state.json',dict(phase=phase,pid=os.getpid(),updated_utc=datetime.now(timezone.utc).isoformat(),
        openai_api_calls=0,external_database_writes=0,supabase_ingestion='HOLD',**kwargs))


def run(name,*arguments):
    env={k:v for k,v in os.environ.items() if k.upper() in {
        'SYSTEMROOT','WINDIR','PATH','TEMP','TMP','USERPROFILE','LOCALAPPDATA','APPDATA','HOMEDRIVE','HOMEPATH','COMSPEC','PATHEXT'}}
    env.update(PYTHONIOENCODING='utf-8',OPENBLAS_NUM_THREADS='2',OMP_NUM_THREADS='2',MKL_NUM_THREADS='2',
        KLINK_SUPABASE_HOLD='1',OLLAMA_NO_CLOUD='1',HF_HUB_OFFLINE='1',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    ROOT.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    stdout=ROOT/f'{stamp}-{name}.stdout.log';stderr=ROOT/f'{stamp}-{name}.stderr.log'
    argv=[sys.executable,'-X','utf8','-u',*map(str,arguments)]
    with stdout.open('ab') as out,stderr.open('ab') as err:
        child=subprocess.Popen(argv,cwd=REPO,env=env,stdout=out,stderr=err,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        state(name,child_pid=child.pid,stdout=str(stdout),stderr=str(stderr),command=argv)
        result=child.wait()
    write(ROOT/f'{stamp}-{name}-exit.json',dict(exit_code=result,stdout=str(stdout),stderr=str(stderr)))
    if result:raise RuntimeError('PHASE_FAILED:'+name)


def wait_for(name,predicate):
    while not predicate():
        state('waiting_'+name,data=load(OUT/'data/progress.json'),golden=load(OUT/'golden/local-review-progress.json'))
        time.sleep(15)


def acquire_resume_lock():
    global CONTROLLER_LOCK,HAS_CONTROLLER_LOCK
    if os.name!='nt':raise RuntimeError('NATIVE_WINDOWS_CONTROLLER_LOCK_REQUIRED')
    import msvcrt
    CONTROLLER_LOCK=(ROOT/'controller.lock').open('a+b')
    if CONTROLLER_LOCK.tell()==0:CONTROLLER_LOCK.write(b'0');CONTROLLER_LOCK.flush()
    CONTROLLER_LOCK.seek(0)
    try:msvcrt.locking(CONTROLLER_LOCK.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:raise RuntimeError('CONTROLLER_LOCK_STILL_HELD_AFTER_NATIVE_EXIT')
    HAS_CONTROLLER_LOCK=True


def selected_main_profile():
    protocol=load(RUN/'judge-protocol.json')
    return protocol.get('judge_driver_profile','legacy-body-quotes-v1') if protocol else None


def choose_judge_profile(plan,record,directory):
    selection_path=directory/'profile-selection.json'
    if selection_path.exists():
        selection=load(selection_path)
        if (selection.get('plan_sha256')!=record['plan_sha256'] or
            selection.get('answer_snapshot_sha256')!=record['frozen_answers']['answer_snapshot_sha256'] or
            selection.get('profile') not in {COMPACT_PROFILE,'legacy-body-quotes-v1'}):
            raise ValueError('PRIOR_PROFILE_SELECTION_IDENTITY_MISMATCH')
        if selected_main_profile() not in (None,selection['profile']):raise ValueError('MAIN_JUDGE_PROFILE_CHANGE_FORBIDDEN')
        return selection['profile']
    assert_no_main_judge(RUN)
    pilot=OUT/'pilot-compact-body-refs-v1'
    run('compact_preflight','scripts/run_ollama_hr_compact_judge.py','--phase','preflight','--out',RUN,'--pilot-out',pilot)
    checked=load(RUN/'compact-judge-preflight.json').get('summary',{})
    if checked.get('state')!='PASSED' or checked.get('judge_driver_profile')!=COMPACT_PROFILE:
        raise ValueError('COMPACT_FULL_INPUT_PREFLIGHT_NOT_PASSED')
    pilot_failed=False
    try:run('compact_pilot','scripts/run_ollama_hr_compact_judge.py','--phase','pilot','--out',RUN,'--pilot-out',pilot)
    except RuntimeError as error:
        if str(error)!='PHASE_FAILED:compact_pilot':raise
        pilot_failed=True
    marker=load(pilot/'compact-pilot-verification.json')
    marker_profile=marker.get('judge_driver_profile',marker.get('profile'))
    passed=(not pilot_failed and marker.get('state')=='PASSED' and marker_profile==COMPACT_PROFILE
        and marker.get('functional_only_not_answer_accuracy') is True)
    # Do not use COMPLETE, scores, or any semantic verdict to select a profile.
    assert_no_main_judge(RUN)
    profile=COMPACT_PROFILE if passed else 'legacy-body-quotes-v1'
    selection=dict(profile=profile,plan_sha256=record['plan_sha256'],
        answer_snapshot_sha256=record['frozen_answers']['answer_snapshot_sha256'],
        selection_basis='FORMAT_BODY_REFERENCE_FUNCTIONAL_CHECKS_ONLY_NO_SCORE_SELECTION',
        compact_pilot_state=marker.get('state'),compact_pilot_failure_preserved=not passed,
        pilot_marker_sha256=file_sha(pilot/'compact-pilot-verification.json') if marker else None)
    with selection_path.open('x',encoding='utf-8') as stream:json.dump(selection,stream,ensure_ascii=False,indent=2)
    return profile


def resume_frozen_answers(args):
    """Wait outside the old lock/state, then continue judging frozen answers only."""
    system_awake(True)
    try:
        path=Path(args.handoff_record).resolve()
        if not path.is_relative_to((ROOT/'handoff').resolve()):raise ValueError('HANDOFF_RECORD_OUTSIDE_TASK_DIRECTORY')
        record=load(path)
        if (record.get('schema')!='klink-hr-controller-handoff-v1' or record.get('judge_profile')!=COMPACT_PROFILE or
            args.judge_profile!=COMPACT_PROFILE or record.get('old_controller_identity',{}).get('pid')!=args.wait_for_controller_pid or
            Path(record.get('run','')).resolve()!=RUN.resolve()):
            raise ValueError('HANDOFF_LAUNCH_IDENTITY_MISMATCH')
        plan_path=Path(record['plan_path'])
        if file_sha(plan_path)!=record['plan_sha256']:raise ValueError('HANDOFF_PLAN_CHANGED_AFTER_LAUNCH')
        plan=validate_profile_plan(plan_path,RUN)
        if plan['old_controller_pid']!=args.wait_for_controller_pid:raise ValueError('HANDOFF_OLD_CONTROLLER_PLAN_MISMATCH')
        # No main state.json writes or controller lock acquisition before this wait.
        wait_for_controller_exit(args.wait_for_controller_pid,record['old_controller_identity'])
        acquire_resume_lock()
        selection_exists=(path.parent/'profile-selection.json').exists()
        snapshot=validate_frozen_answers(plan,RUN,require_no_judge=not selection_exists)
        if snapshot!=record['frozen_answers']:raise ValueError('FROZEN_ANSWERS_CHANGED_DURING_HANDOFF')
        state('resuming_frozen_answers',judge_profile=args.judge_profile,handoff_record=str(path))
        profile=choose_judge_profile(plan,record,path.parent)
        if selected_main_profile() not in (None,profile):raise ValueError('MAIN_JUDGE_PROFILE_CHANGE_FORBIDDEN')
        validate_profile_plan(plan_path,RUN)
        if validate_frozen_answers(plan,RUN,require_no_judge=False)!=snapshot:
            raise ValueError('FROZEN_ANSWERS_CHANGED_BEFORE_MAIN_JUDGE')
        if profile==COMPACT_PROFILE:
            run('compact_judge_960','scripts/run_ollama_hr_compact_judge.py','--phase','judge','--out',RUN,
                '--pilot-out',OUT/'pilot-compact-body-refs-v1')
        else:
            stamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            run('legacy_preflight_after_compact_pilot','scripts/preflight_ollama_hr_judge.py','--no-handoff',
                '--run',RUN,'--output',OUT/f'verification/judge-input-preflight-legacy-fallback-{stamp}.json')
            run('judge_960','scripts/run_ollama_hr_960.py','--phase','judge','--out',RUN)
        run('summarize_960','scripts/run_ollama_hr_960.py','--phase','report','--out',RUN)
        if validate_frozen_answers(plan,RUN,require_no_judge=False)!=snapshot:
            raise ValueError('FROZEN_ANSWERS_CHANGED_DURING_JUDGING')
        validate_profile_plan(plan_path,RUN)
        stamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        verification=OUT/f'verification/full-960-{stamp}.json';preservation=OUT/f'verification/preservation-final-{stamp}.json'
        run('verify_960','scripts/verify_ollama_hr_run.py','--run',RUN,'--sources',OUT/'data/active-sources.jsonl',
            '--allowed',OUT/'data/active-sources.jsonl','--output',verification)
        run('preservation','scripts/hr_ollama_preservation.py','verify','--manifest',OUT/'preservation-before.json','--output',preservation)
        run('report','scripts/report_ollama_hr_run.py')
        summary=load(RUN/'summary.json');before=load(OUT/'preservation-before.json');after=load(preservation)
        if (summary.get('answers')!=960 or summary.get('judgments')!=960 or
            summary.get('answer_execution_errors')!=0 or summary.get('judge_errors')!=0):
            raise ValueError('FULL_960_COUNTS_OR_ERROR_GATE_FAILED')
        if load(verification).get('passed') is not True:raise ValueError('FINAL_960_VERIFICATION_NOT_PASSED')
        if before.get('unique_files')!=1279 or after.get('passed') is not True or after.get('protected_files_checked')!=before['unique_files']:
            raise ValueError('FINAL_PRESERVATION_1279_NOT_PASSED')
        state('completed',summary=summary,judge_profile=profile,handoff_record=str(path))
    finally:
        system_awake(False)


def continue_legacy_after_answers(sources,verify_sources):
    preflight_stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    run('preflight_judge_960','scripts/preflight_ollama_hr_judge.py','--run',RUN,
        '--output',OUT/f'verification/judge-input-preflight-{preflight_stamp}.json')
    verify_sources()
    run('judge_960','scripts/run_ollama_hr_960.py','--phase','judge','--out',RUN)
    run('summarize_960','scripts/run_ollama_hr_960.py','--phase','report','--out',RUN)
    verify_sources()
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    run('verify_960','scripts/verify_ollama_hr_run.py','--run',RUN,'--sources',sources,
        '--allowed',sources,'--output',OUT/f'verification/full-960-{stamp}.json')
    run('preservation','scripts/hr_ollama_preservation.py','verify','--manifest',OUT/'preservation-before.json',
        '--output',OUT/f'verification/preservation-final-{stamp}.json')
    run('report','scripts/report_ollama_hr_run.py')
    summary=load(RUN/'summary.json')
    if summary.get('answers')!=960 or summary.get('judgments')!=960:
        raise ValueError('FULL_960_NOT_COMPLETE')
    if summary.get('answer_execution_errors') or summary.get('judge_errors'):
        raise ValueError('FULL_960_HAS_EXECUTION_OR_JUDGE_ERRORS_REQUIRING_REVIEW')
    state('completed',summary=summary)


def resume_generation_checkpoints(recover_transport_once=False):
    """Explicit reboot recovery: resume the frozen answer loop, no preparation."""
    system_awake(True)
    try:
        acquire_resume_lock()
        prior=validate_frozen_answers(require_complete=False,allow_transport_recovery=recover_transport_once)
        sources=OUT/'data/active-sources.jsonl'
        inputs=[sources,OUT/'data/manifest.json',OUT/'data/ready-for-evaluation.json',
            OUT/'golden/golden-freeze-manifest.json',OUT/'golden/generation-questions.jsonl',
            OUT/'golden/baseline-golden.jsonl',OUT/'golden/current-case-coverage-final.jsonl',
            OUT/'golden/essential-condition-checks.jsonl',RUN/'generation-protocol.json',RUN/'runtime-sources.json']
        inputs += [REPO/relative for relative in CORE_GENERATION_FILES.values()]
        recovery=prior.get('transport_recovery_candidates',{})
        inputs += [checked_path(RUN,relative) for item in recovery.values() for relative in item['receipt_files_sha256']]
        hashes={path:file_sha(path) for path in inputs}
        for item in recovery.values():
            if any(hashes[checked_path(RUN,relative)]!=expected for relative,expected in item['receipt_files_sha256'].items()):
                raise ValueError('TRANSPORT_RECEIPT_CHANGED_BEFORE_RECOVERY')
        answers=dict(prior['answer_files_sha256'])

        def verify_inputs():
            if any(file_sha(path)!=expected for path,expected in hashes.items()):
                raise ValueError('FROZEN_GENERATION_INPUT_CHANGED_ON_RESUME')
            if any(file_sha(RUN/'answers'/(case_id+'.json'))!=expected for case_id,expected in answers.items()):
                raise ValueError('EXISTING_SUCCESSFUL_ANSWER_CHECKPOINT_CHANGED')

        state('resuming_generation_checkpoints',completed_previous=prior['completed_checkpoints'],
            prior_answer_snapshot_sha256=prior['answer_snapshot_sha256'],preparation_reexecuted=False,
            successful_previous=len(answers),recover_transport_once=recover_transport_once,transport_recovery_candidates=recovery)
        verify_inputs()
        if any(file_sha(RUN/'answers'/(case_id+'.json'))!=item['checkpoint_sha256'] for case_id,item in recovery.items()):
            raise ValueError('TRANSPORT_CHECKPOINT_CHANGED_BEFORE_RECOVERY')
        # The immutable base runner skips every identity-matching success.
        recovery_flags=['--recover-transport-once'] if recover_transport_once else []
        run('answers_960','scripts/run_ollama_hr_960.py','--phase','answers','--out',RUN,'--sources',sources,*recovery_flags)
        verify_inputs()
        complete=validate_frozen_answers()
        answers.update(complete['answer_files_sha256'])
        continue_legacy_after_answers(sources,verify_inputs)
    finally:
        system_awake(False)


def main(argv=None):
    global CONTROLLER_LOCK
    parser=argparse.ArgumentParser()
    parser.add_argument('--resume-frozen-answers',action='store_true')
    parser.add_argument('--resume-generation-checkpoints',action='store_true')
    parser.add_argument('--recover-transport-once',action='store_true',
        help='Only with --resume-generation-checkpoints: let the frozen base runner archive and recover transport errors once')
    parser.add_argument('--wait-for-controller-pid',type=int)
    parser.add_argument('--judge-profile',choices=['legacy-body-quotes-v1',COMPACT_PROFILE],default='legacy-body-quotes-v1')
    parser.add_argument('--handoff-record',type=Path)
    args=parser.parse_args(argv)
    if args.recover_transport_once and not args.resume_generation_checkpoints:
        raise ValueError('TRANSPORT_RECOVERY_REQUIRES_EXPLICIT_GENERATION_RESUME')
    if args.resume_generation_checkpoints:
        if args.resume_frozen_answers or args.wait_for_controller_pid is not None or args.handoff_record is not None:
            raise ValueError('GENERATION_RESUME_AND_HANDOFF_MODES_ARE_EXCLUSIVE')
        return resume_generation_checkpoints(recover_transport_once=args.recover_transport_once)
    if args.resume_frozen_answers:
        if args.wait_for_controller_pid is None or args.handoff_record is None:raise ValueError('CONTROLLED_HANDOFF_ARGUMENTS_REQUIRED')
        return resume_frozen_answers(args)
    ROOT.mkdir(parents=True,exist_ok=True)
    if os.name=='nt':
        import ctypes
        import msvcrt
        CONTROLLER_LOCK=(ROOT/'controller.lock').open('a+b')
        if CONTROLLER_LOCK.tell()==0:
            CONTROLLER_LOCK.write(b'0');CONTROLLER_LOCK.flush()
        CONTROLLER_LOCK.seek(0)
        try:msvcrt.locking(CONTROLLER_LOCK.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            print('Existing task controller holds the lock; no duplicate run started.',flush=True)
            return
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    if load(ROOT/'state.json').get('phase')=='completed' and load(RUN/'summary.json').get('answers')==960:
        return
    state('waiting_for_frozen_data')
    # Data worker publishes a manifest even at a checkpoint; require all records.
    wait_for('complete_data',lambda:load(OUT/'data/summary.json').get('state')=='LOCAL_DATA_REVIEW_COMPLETE'
        and load(OUT/'data/summary.json').get('local_review_records')==load(OUT/'data/summary.json').get('local_review_queue')
        and (OUT/'data/manifest.json').is_file()
        and load(OUT/'data/ready-for-evaluation.json').get('state')=='FROZEN_FOR_960')
    sources=OUT/'data/active-sources.jsonl'
    manifest=load(OUT/'data/manifest.json')
    source_hash=hashlib.sha256(sources.read_bytes()).hexdigest()
    manifest_hash=hashlib.sha256((OUT/'data/manifest.json').read_bytes()).hexdigest()
    ready=load(OUT/'data/ready-for-evaluation.json')
    if (manifest.get('package_files',{}).get(sources.name)!=source_hash or
        ready.get('active_sources_sha256')!=source_hash or ready.get('manifest_sha256')!=manifest_hash):
        raise ValueError('FINAL_DATA_MANIFEST_MISMATCH')
    def verify_sources():
        if hashlib.sha256(sources.read_bytes()).hexdigest()!=source_hash or hashlib.sha256((OUT/'data/manifest.json').read_bytes()).hexdigest()!=manifest_hash:
            raise ValueError('FROZEN_DATA_CHANGED_DURING_PIPELINE')
    wait_for('complete_golden_review',lambda:load(OUT/'golden/local-review-summary.json').get('processed_cases')==296
        and load(OUT/'golden/local-review-summary.json').get('state')=='LOCAL_SEMANTIC_REVIEW_DRAFT_COMPLETE')
    run('rebase_golden','scripts/ollama_hr_golden.py','--rebase-runtime','--runtime-data',sources)
    verify_sources()
    run('freeze_golden','scripts/ollama_hr_golden.py','--freeze-local')
    run('verify_frozen_data','scripts/ollama_hr_data.py','freeze')
    # A pilot is separate; full 960 never silently inherits selected cases.
    wait_for('verified_cpu_pilot',lambda:load(OUT/'pilot-cpu-first2/summary.json').get('answers')==2
        and load(OUT/'pilot-cpu-first2/summary.json').get('judgments')==2
        and load(OUT/'pilot-cpu-first2/summary.json').get('judge_errors')==0
        and load(OUT/'pilot-cpu-first2/summary.json').get('answer_execution_errors')==0
        and load(OUT/'verification/pilot-cpu-functional.json').get('state')=='PASSED'
        and load(OUT/'verification/pilot-cpu-functional.json').get('completed_answer_receipts')==2
        and load(OUT/'verification/pilot-cpu-functional.json').get('model_judgment_receipts',0)>=1
        and load(OUT/'verification/pilot-cpu-judge-body-only.json').get('state')=='PASSED'
        and load(OUT/'verification/pilot-cpu-judge-body-only.json').get('candidate_citation_quote_leaks')==0
        and load(OUT/'verification/pilot-cpu-judge-body-only.json').get('effective_met_points_without_valid_body_quote')==0)
    verify_sources()
    run('answers_960','scripts/run_ollama_hr_960.py','--phase','answers','--out',RUN,'--sources',sources)
    verify_sources()
    continue_legacy_after_answers(sources,verify_sources)


if __name__=='__main__':
    try:main()
    except Exception as error:
        if any(flag in sys.argv for flag in ('--resume-frozen-answers','--resume-generation-checkpoints')) and not HAS_CONTROLLER_LOCK:
            # The old controller still owns state/lock; only this process's stable
            # stderr log may record a pre-lock failure.
            print(json.dumps(dict(state='HANDOFF_STOPPED_BEFORE_LOCK',error_type=type(error).__name__,safe_error=str(error))),file=sys.stderr,flush=True)
        else:state('stopped_with_checkpoint',error_type=type(error).__name__,safe_error=str(error))
        raise
