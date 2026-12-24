"""Curated coding assessment problem bank loader and schema validator."""

from __future__ import annotations

import json
import os
from typing import Any, Optional

SUPPORTED_LANGUAGES = ("python", "java", "cpp", "javascript")
DIFFICULTIES = ("Easy", "Medium", "Hard")
DEFAULT_CODING_BANK_PATH = os.path.join(
    os.path.dirname(__file__), "coding_bank.json"
)


class CodingBankError(ValueError):
    """Raised when the coding problem bank fails validation or lookup."""


def _validate_test_cases(
    cases: Any,
    problem_id: str,
    label: str,
    min_count: int,
    max_count: Optional[int] = None,
    require_explanation: bool = False,
) -> None:
    if not isinstance(cases, list) or len(cases) < min_count:
        raise CodingBankError(
            f"Problem {problem_id!r} must define at least {min_count} {label}."
        )
    if max_count is not None and len(cases) > max_count:
        raise CodingBankError(
            f"Problem {problem_id!r} exceeds maximum {max_count} {label}."
        )
    for idx, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            raise CodingBankError(
                f"Problem {problem_id!r} {label} #{idx} must be an object."
            )
        if not isinstance(case.get("input"), str) or not case["input"].strip():
            raise CodingBankError(
                f"Problem {problem_id!r} {label} #{idx} is missing non-empty 'input'."
            )
        if not isinstance(case.get("expected_output"), str) or not case["expected_output"].strip():
            raise CodingBankError(
                f"Problem {problem_id!r} {label} #{idx} is missing non-empty 'expected_output'."
            )
        if require_explanation and not str(case.get("explanation", "")).strip():
            raise CodingBankError(
                f"Problem {problem_id!r} {label} #{idx} is missing 'explanation'."
            )


def validate_coding_bank(data: Any) -> dict:
    """Validate structure, counts, languages, and test cases of the coding bank."""
    if not isinstance(data, dict) or not isinstance(data.get("problems"), list):
        raise CodingBankError("Coding bank JSON must contain a 'problems' list.")

    problems = data["problems"]
    if len(problems) != 9:
        raise CodingBankError(f"Expected 9 coding problems, found {len(problems)}.")

    seen_ids: set[str] = set()
    seen_titles: set[str] = set()
    diff_counts = {diff: 0 for diff in DIFFICULTIES}

    for idx, prob in enumerate(problems, start=1):
        if not isinstance(prob, dict):
            raise CodingBankError(f"Problem entry #{idx} must be an object.")

        pid = str(prob.get("id", "")).strip()
        title = str(prob.get("title", "")).strip()
        difficulty = str(prob.get("difficulty", "")).strip()
        topic = str(prob.get("topic", "")).strip()

        if not pid or pid in seen_ids:
            raise CodingBankError(f"Missing or duplicate problem id: {pid!r}")
        if not title or title.lower() in seen_titles:
            raise CodingBankError(f"Missing or duplicate problem title: {title!r}")
        if difficulty not in diff_counts:
            raise CodingBankError(f"Problem {pid!r} has invalid difficulty: {difficulty!r}")
        if not topic:
            raise CodingBankError(f"Problem {pid!r} is missing 'topic'.")

        seen_ids.add(pid)
        seen_titles.add(title.lower())
        diff_counts[difficulty] += 1

        for field_name in ("statement", "input_format", "output_format"):
            if not str(prob.get(field_name, "")).strip():
                raise CodingBankError(f"Problem {pid!r} is missing {field_name!r}.")

        constraints = prob.get("constraints")
        if not isinstance(constraints, list) or not all(str(c).strip() for c in constraints):
            raise CodingBankError(f"Problem {pid!r} must have non-empty 'constraints' list.")

        starter = prob.get("starter_code")
        if not isinstance(starter, dict):
            raise CodingBankError(f"Problem {pid!r} is missing 'starter_code' dict.")
        for lang in SUPPORTED_LANGUAGES:
            if not str(starter.get(lang, "")).strip():
                raise CodingBankError(f"Problem {pid!r} is missing starter code for {lang!r}.")

        _validate_test_cases(
            prob.get("sample_test_cases"),
            pid,
            "sample_test_cases",
            min_count=2,
            require_explanation=True,
        )
        _validate_test_cases(
            prob.get("hidden_test_cases"),
            pid,
            "hidden_test_cases",
            min_count=5,
            max_count=8,
            require_explanation=False,
        )

        refs = prob.get("reference_solutions")
        if not isinstance(refs, dict) or not str(refs.get("python", "")).strip():
            raise CodingBankError(f"Problem {pid!r} must include verified 'reference_solutions'.")

    for diff, count in diff_counts.items():
        if count != 3:
            raise CodingBankError(f"Difficulty {diff!r} has {count} problems, expected 3.")

    return data


def load_coding_bank(bank_path: Optional[str] = None) -> dict:
    """Load and validate the coding problem bank from JSON."""
    target = bank_path or DEFAULT_CODING_BANK_PATH
    with open(target, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    return validate_coding_bank(data)


def public_problem_payload(problem: dict) -> dict:
    """Return frontend-safe problem metadata without hidden test cases or reference answers."""
    samples = [
        {
            "input": case["input"],
            "expected_output": case["expected_output"],
            "explanation": case.get("explanation", ""),
        }
        for case in problem.get("sample_test_cases", [])
    ]
    hidden_count = len(problem.get("hidden_test_cases", []))
    return {
        "id": problem["id"],
        "title": problem["title"],
        "difficulty": problem["difficulty"],
        "topic": problem["topic"],
        "points": int(problem.get("points", 0)),
        "time_limit_seconds": float(problem.get("time_limit_seconds", 2.0)),
        "memory_limit_kb": int(problem.get("memory_limit_kb", 262144)),
        "statement": problem["statement"],
        "constraints": list(problem.get("constraints", [])),
        "input_format": problem["input_format"],
        "output_format": problem["output_format"],
        "starter_code": dict(problem["starter_code"]),
        "sample_test_cases": samples,
        "hidden_test_count": hidden_count,
        "total_test_count": len(samples) + hidden_count,
    }


def list_public_problems(
    difficulty: Optional[str] = None,
    bank_path: Optional[str] = None,
) -> list[dict]:
    """Return sanitized public problem payloads, optionally filtered by difficulty."""
    bank = load_coding_bank(bank_path)
    problems = bank["problems"]
    if difficulty:
        problems = [p for p in problems if p["difficulty"] == difficulty]
    return [public_problem_payload(p) for p in problems]


def get_problem(problem_id: str, bank_path: Optional[str] = None) -> dict:
    """Return full server-side problem record (including hidden tests) by ID."""
    bank = load_coding_bank(bank_path)
    for prob in bank["problems"]:
        if prob["id"] == problem_id:
            return prob
    raise CodingBankError(f"Unknown coding problem ID: {problem_id!r}")


def get_problem_test_cases(
    problem_id: str,
    include_hidden: bool = False,
    bank_path: Optional[str] = None,
) -> list[dict]:
    """Return tagged test cases for deterministic server-side evaluation."""
    prob = get_problem(problem_id, bank_path=bank_path)
    cases: list[dict] = []
    for idx, case in enumerate(prob.get("sample_test_cases", []), start=1):
        cases.append(
            {
                "index": idx,
                "is_hidden": False,
                "input": case["input"],
                "expected_output": case["expected_output"],
            }
        )
    if include_hidden:
        offset = len(cases)
        for idx, case in enumerate(prob.get("hidden_test_cases", []), start=offset + 1):
            cases.append(
                {
                    "index": idx,
                    "is_hidden": True,
                    "input": case["input"],
                    "expected_output": case["expected_output"],
                }
            )
    return cases
