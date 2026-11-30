"""Versioned HR prompts; public metadata never contains prompt text."""
from functools import lru_cache
import hashlib
from pathlib import Path

VERSION = "hr-integrated-20261123-v13"
DIRECTORY = Path(__file__).resolve().parent / "prompts/hr_integrated_20261119_v7"
GROUNDED_DIRECTORY = DIRECTORY.with_name("hr_integrated_20261120_v8")
GROUNDED_ANSWER_DIRECTORY = DIRECTORY.with_name("hr_integrated_20261123_v13")
NAMES = ("intent", "answer", "review", "memory")
GROUNDED_NAMES = ("grounded_answer", "grounded_review")
CONDITION_DIRECTORY = DIRECTORY.with_name("hr_integrated_20261120_v10")
COVERAGE_DIRECTORY = DIRECTORY.with_name("hr_integrated_20261120_v11")
COVERAGE_NAMES = ("intent_coverage", "grounded_repair", "grounded_followup")
OPTIMIZED_DIRECTORY = DIRECTORY.with_name("hr_integrated_20261120_v12")
OPTIMIZED_NAMES = ("grounded_review_compact",)


@lru_cache(maxsize=None)
def read(name: str) -> str:
    if name == "grounded_answer":
        return (GROUNDED_ANSWER_DIRECTORY / "grounded_answer.txt").read_bytes().decode("utf-8")
    if name == "grounded_condition":
        return (CONDITION_DIRECTORY / "grounded_condition.txt").read_bytes().decode("utf-8")
    if name in COVERAGE_NAMES:
        return (COVERAGE_DIRECTORY / (name + ".txt")).read_bytes().decode("utf-8")
    if name in OPTIMIZED_NAMES:
        return (OPTIMIZED_DIRECTORY / (name + ".txt")).read_bytes().decode("utf-8")
    if name not in (*NAMES, "general", *GROUNDED_NAMES):
        raise ValueError("UNKNOWN_HR_PROMPT")
    directory = GROUNDED_DIRECTORY if name in GROUNDED_NAMES else DIRECTORY
    return (directory / (name + ".txt")).read_bytes().decode("utf-8")


def metadata() -> dict:
    return dict(version=VERSION, prompts={name: dict(sha256=hashlib.sha256(
        read(name).encode("utf-8")).hexdigest()) for name in NAMES},
        general_prompt_sha256=hashlib.sha256(read("general").encode("utf-8")).hexdigest(),
        grounded_prompts={name: dict(sha256=hashlib.sha256(
            read(name).encode("utf-8")).hexdigest())
            for name in (*GROUNDED_NAMES, "grounded_condition", *COVERAGE_NAMES, *OPTIMIZED_NAMES)})
