"""Request-local timings. No request payload or model input is collected."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter


_trace = ContextVar("hr_trace", default=None)
_parent = ContextVar("hr_trace_parent", default=None)
MAX_SPANS = 32


@contextmanager
def capture():
    spans = []
    token = _trace.set((perf_counter(), spans))
    try:
        yield spans
    finally:
        _trace.reset(token)


@contextmanager
def stage(name):
    trace = _trace.get()
    if trace is None or len(trace[1]) >= MAX_SPANS:
        yield
        return
    origin, spans = trace
    start = perf_counter()
    span = dict(id=len(spans)+1, parent=_parent.get(), stage=name,
                start_ms=round((start-origin)*1000), status="ok")
    spans.append(span)
    token = _parent.set(span["id"])
    try:
        yield
    except Exception:
        span["status"] = "error"
        raise
    finally:
        _parent.reset(token)
        span["duration_ms"] = round((perf_counter()-start)*1000)


def timed(name):
    def decorate(function):
        @wraps(function)
        def tracked(*args, **kwargs):
            with stage(name):
                return function(*args, **kwargs)
        return tracked
    return decorate
