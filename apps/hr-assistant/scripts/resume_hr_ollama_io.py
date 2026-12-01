"""Explicit archived recovery plus bounded file-write retries, never HTTP retries.

The frozen inference driver, low-batch model options, sources and successful
outcomes stay byte-identical. Only this dedicated process's JSON writers gain
a short PermissionError backoff for Windows/OneDrive sharing conflicts.
"""
from __future__ import annotations
import argparse
import ctypes
from datetime import datetime,timezone
import json
from pathlib import Path
import sys
import time

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO));sys.path.insert(0,str(REPO/'scripts'))
import run_hr_ollama_continuation as driver
from server import ollama_local as frozen


def retry_file_write(function,path,value,*,pause=time.sleep,attempts=20,on_retry=None):
    for attempt in range(attempts):
        try:return function(path,value)
        except PermissionError as error:
            if on_retry:on_retry(error,path,attempt+1)
            if attempt+1==attempts:raise
            pause(min(0.05*(attempt+1),0.5))


def archive_permission_error(out,case_id):
    if case_id!='KEPCO-HR-08-026':raise ValueError('ONLY_OBSERVED_PERMISSION_RECOVERY_AUTHORIZED')
    folder=out/'runtime/manual-recoveries/answers'/case_id
    marker=folder/'attempt1.json'
    if marker.exists():
        raise ValueError('PERMISSION_RECOVERY_ALREADY_CLAIMED_NO_DUPLICATE')
    path=out/'answers'/(case_id+'.json');record=driver.read(path)
    if (record.get('error')!={'type':'PermissionError','code':'LOCAL_EXECUTION_ERROR'} or
        record.get('case_id')!=case_id or record.get('protocol_sha256')!=driver.file_sha(out/'generation-protocol.json') or
        record.get('response_sha256')!=driver.value_sha(record.get('response'))):
        raise ValueError('OBSERVED_PERMISSION_FAILURE_IDENTITY_CHANGED')
    ids=record.get('provider_receipt_ids')
    if ids!=['570aa34ab4874dcaabc7aa0fafc50364']:raise ValueError('OBSERVED_PERMISSION_RECEIPT_CHANGED')
    receipts={}
    for rid in ids:
        rp=out/'receipts'/(rid+'.json');r=driver.read(rp)
        if (r.get('status')!='error' or r.get('safe_error_type')!='PermissionError' or
            r.get('token_usage_unknown') is not True or r.get('token_usage_known') is not False or
            r.get('done') is not None or r.get('response_text')):
            raise ValueError('OBSERVED_UNKNOWN_PERMISSION_ATTEMPT_CHANGED')
        receipts[rp.relative_to(out).as_posix()]=driver.file_sha(rp)
    successes={}
    for ap in (out/'answers').glob('*.json'):
        if ap==path:continue
        if driver.read(ap).get('error'):raise ValueError('OTHER_FAILURE_REQUIRES_SEPARATE_REVIEW')
        successes[ap.relative_to(out).as_posix()]=driver.file_sha(ap)
    if len(successes)!=759:raise ValueError('EXPECTED_759_PRESERVED_OUTCOMES_CHANGED')
    folder.mkdir(parents=True,exist_ok=True);archive=folder/'failed-checkpoint.json'
    if not path.resolve().is_relative_to(out.resolve()) or not archive.resolve().is_relative_to(out.resolve()):
        raise ValueError('RECOVERY_ARCHIVE_OUTSIDE_INTENDED_OUTPUT')
    original_hash=driver.file_sha(path)
    plan=dict(schema='klink.hr.local-fs-recovery.v1',phase='answers',case_id=case_id,attempt=1,
        error_type='PermissionError',prior_checkpoint_path=archive.relative_to(out).as_posix(),
        prior_checkpoint_sha256=original_hash,prior_receipt_files=receipts,
        preserved_successful_answer_files=successes,request_completion_unknown=True,
        unknown_usage_assumed_zero=False,no_http_auto_retry=True,new_receipt_id_required=True,
        cause_confirmed=False,reason='PERMISSION_ERROR_DURING_JOURNAL_OR_TRANSPORT_UNCONFIRMED',
        authorized_by='USER_CONTINUE_LOCAL_OLLAMA_960',recorded_at=datetime.now(timezone.utc).isoformat())
    with marker.open('x',encoding='utf-8') as stream:json.dump(plan,stream,ensure_ascii=False,indent=2)
    path.rename(archive)
    if driver.file_sha(archive)!=original_hash:raise RuntimeError('FAILED_CHECKPOINT_BYTE_PRESERVATION_FAILED')
    print(json.dumps(dict(state='FAILED_ATTEMPT_ARCHIVED',preserved_successful_outcomes=759,unknown_usage_preserved=True)),flush=True)
    return plan


def install_durable_writers(out):
    original_native=frozen.write_json
    original_driver=driver.saved_api_driver.write
    events=out/'runtime/fs-retry-events.jsonl'
    def observe(error,path,attempt):
        p=Path(path).resolve()
        relative=p.relative_to(out.resolve()).as_posix() if p.is_relative_to(out.resolve()) else p.name
        event=dict(at=datetime.now(timezone.utc).isoformat(),attempt=attempt,path=relative,
            errno=getattr(error,'errno',None),winerror=getattr(error,'winerror',None),http_retried=False)
        try:
            with events.open('a',encoding='utf-8') as stream:stream.write(json.dumps(event,ensure_ascii=False)+'\n')
        except OSError:pass
    def native(path,value):return retry_file_write(original_native,path,value,on_retry=observe)
    def writes(path,value):return retry_file_write(original_driver,path,value,on_retry=observe)
    frozen.write_json=native
    driver.saved_api_driver.write=writes
    driver.write=writes
    policy=dict(schema='klink.hr.filesystem-write-policy.v1',helper_sha256=driver.file_sha(Path(__file__)),
        frozen_transport_sha256=driver.file_sha(REPO/'server/ollama_local.py'),
        inference_driver_sha256=driver.file_sha(REPO/'scripts/run_hr_ollama_continuation.py'),
        low_memory_transport_sha256=driver.file_sha(REPO/'server/hr_ollama_low_memory.py'),
        writer_functions=['server.ollama_local.write_json','run_hr_api_960.write','run_hr_ollama_continuation.write'],
        retries_only='PermissionError_from_JSON_file_write',maximum_write_attempts=20,
        maximum_delay_seconds_per_retry=0.5,http_retries=0,model_parameters_changed=False,
        sources_changed=False,new_openai_api_calls=0,supabase_ingestion='HOLD')
    path=out/'runtime/io-write-policy.json'
    if path.exists() and driver.read(path)!=policy:raise ValueError('IO_WRITE_POLICY_CHANGED')
    if not path.exists():writes(path,policy)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--recover-case',required=True);a=p.parse_args()
    out=driver.OUTPUT
    # msvcrt holds this byte until exit, preventing a second recovery process.
    import msvcrt
    lock=(out/'runtime/io-resume.lock').open('a+b')
    if lock.tell()==0:lock.write(b'0');lock.flush()
    lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    frozen.enforce_local_only()
    archive_permission_error(out,a.recover_case)
    install_durable_writers(out)
    sys.argv=[str(REPO/'scripts/run_hr_ollama_continuation.py'),'--phase','all']
    driver.main()


if __name__=='__main__':main()
