"""Filesystem retry is bounded and never repeats an inference operation."""
import importlib.util
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('local_io_resume_test',Path(__file__).resolve().parents[2]/'scripts/resume_hr_ollama_io.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


def test_transient_write_permission_failure_retries_identical_value_only():
    calls=[];pauses=[];value={'unchanged':'request intent'}
    def write(path,record):
        calls.append((path,record))
        if len(calls)<3:raise PermissionError('simulated sharing conflict')
        return 'saved'
    assert m.retry_file_write(write,'receipt.json',value,pause=pauses.append)=='saved'
    assert len(calls)==3 and all(record is value for _,record in calls)
    assert pauses==[0.05,0.1]


def test_persistent_failure_is_bounded_and_other_errors_are_not_retried():
    calls=[]
    def denied(*args):calls.append(1);raise PermissionError()
    with pytest.raises(PermissionError):m.retry_file_write(denied,'p',{},pause=lambda _:None,attempts=4)
    assert len(calls)==4
    calls.clear()
    def other(*args):calls.append(1);raise ValueError('not a filesystem sharing failure')
    with pytest.raises(ValueError):m.retry_file_write(other,'p',{},pause=lambda _:None)
    assert len(calls)==1
