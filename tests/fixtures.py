"""Synthetic inputs for evaluator regressions."""
from pathlib import Path

from llmagentbench.contracts import write_json


GOOD = {
    "numeric": {"answer": {"count": 2}},
    "missing": {"answer": {"value": None}},
    "patch": {"answer": "fixed", "files": [{"path": "calc.py", "content": "VALUE = 2\n"}]},
    "explanation": {"answer": {"status": "ready"}},
}
BAD = {
    "numeric": {"answer": {"count": -1}},
    "missing": {"answer": {"value": 0}},
    "patch": {"answer": "done", "files": []},
    "explanation": {"answer": {"status": "pending"}},
}
JUDGE = {"adapter": "fixture", "responses": {"explanation.rubric": {"answer": {
    "verdict": True, "reason": "The fixture is ready.", "evidence": [{"source": "answer", "quote": "ready"}]
}}}}


def write_smoke_pack(directory: Path) -> None:
    checks = {
        "numeric": [{"id": "count", "type": "number", "path": ["count"], "expected": 2}],
        "missing": [{"id": "null", "type": "json_equal", "path": ["value"], "expected": None}],
        "patch": [{"id": "file", "type": "python", "script": "verify_patch.py"}],
        "explanation": [
            {"id": "status", "type": "json_equal", "path": ["status"], "expected": "ready"},
            {"id": "rubric", "type": "llm_rubric", "criteria": ["Cite the fixture status."]},
        ],
    }
    for name, case_checks in checks.items():
        case_dir = directory / name
        case_dir.mkdir(parents=True)
        case = {"id": name, "category": "coding", "prompt": "Return the test value.",
                "inputs": {}, "allowed_write_paths": [], "checks": case_checks}
        if name == "patch":
            case["inputs"] = {"calc.py": "VALUE = 1\n", "NOTICE.txt": "protected\n"}
            case["allowed_write_paths"] = ["calc.py"]
            (case_dir / "verify_patch.py").write_text(
                "import sys\nfrom pathlib import Path\n"
                "assert (Path(sys.argv[1]) / 'calc.py').read_text().strip() == 'VALUE = 2'\n",
                encoding="utf-8",
            )
        write_json(case_dir / "case.json", case)
    write_json(directory / "pack.json", {
        "schema_version": 1, "id": "fixture", "version": "20261110", "visibility": "public",
        "synthetic": True, "purpose": "smoke", "cases": [f"{name}/case.json" for name in checks],
    })


def demo_config():
    return {
        "schema_version": 1, "repeats": 2, "max_repair_rounds": 1, "timeout_seconds": 20,
        "check_timeout_seconds": 10, "order_seed": 42,
        "candidates": [
            {"id": "fixture-good", "adapter": "fixture", "responses": GOOD},
            {"id": "fixture-bad", "adapter": "fixture", "responses": BAD},
            {"id": "fixture-repair", "adapter": "fixture", "responses": {k: [BAD[k], GOOD[k]] for k in GOOD}},
        ], "judge": JUDGE,
    }
