from __future__ import annotations

from dataclasses import dataclass
from typing import Any


PART_ORDER = ["I", "II", "III", "IV"]
OPTION_LABELS = {"A", "B", "C", "D"}


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str]


def _require(obj: dict[str, Any], key: str, path: str, errors: list[str]) -> Any:
    if key not in obj:
        errors.append(f"{path}: missing key '{key}'")
        return None
    return obj[key]


def validate_exam_json(data: dict[str, Any]) -> ValidationResult:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ValidationResult(False, ["root must be an object"])

    paper_meta = _require(data, "paper_meta", "root", errors)
    parts = _require(data, "parts", "root", errors)
    if not isinstance(paper_meta, dict):
        errors.append("root.paper_meta must be an object")
    else:
        for key in ("source_file", "run_id", "created_at"):
            val = _require(paper_meta, key, "root.paper_meta", errors)
            if val is not None and not isinstance(val, str):
                errors.append(f"root.paper_meta.{key} must be a string")

    if not isinstance(parts, list) or len(parts) == 0:
        errors.append("root.parts must be a non-empty array")
        return ValidationResult(False, errors)

    seen_parts: list[str] = []
    for i, part in enumerate(parts):
        path = f"root.parts[{i}]"
        if not isinstance(part, dict):
            errors.append(f"{path} must be an object")
            continue
        part_id = _require(part, "part_id", path, errors)
        title = _require(part, "title", path, errors)
        raw_text = _require(part, "raw_text", path, errors)
        sections = _require(part, "sections", path, errors)
        questions = _require(part, "questions", path, errors)

        if isinstance(part_id, str):
            seen_parts.append(part_id)
            if part_id not in PART_ORDER:
                errors.append(f"{path}.part_id must be one of {PART_ORDER}")
        else:
            errors.append(f"{path}.part_id must be a string")

        if not isinstance(title, str):
            errors.append(f"{path}.title must be a string")
        if not isinstance(raw_text, str):
            errors.append(f"{path}.raw_text must be a string")
        if not isinstance(sections, list):
            errors.append(f"{path}.sections must be an array")

        if not isinstance(questions, list):
            errors.append(f"{path}.questions must be an array")
        else:
            for qi, q in enumerate(questions):
                qp = f"{path}.questions[{qi}]"
                if not isinstance(q, dict):
                    errors.append(f"{qp} must be an object")
                    continue
                num = _require(q, "number", qp, errors)
                stem = _require(q, "stem", qp, errors)
                opts = _require(q, "options", qp, errors)
                if not isinstance(num, int) or num < 1:
                    errors.append(f"{qp}.number must be integer >= 1")
                if stem is not None and not isinstance(stem, str):
                    errors.append(f"{qp}.stem must be a string")
                if not isinstance(opts, list):
                    errors.append(f"{qp}.options must be an array")
                else:
                    labels = set()
                    for oi, opt in enumerate(opts):
                        op = f"{qp}.options[{oi}]"
                        if not isinstance(opt, dict):
                            errors.append(f"{op} must be an object")
                            continue
                        lb = _require(opt, "label", op, errors)
                        tx = _require(opt, "text", op, errors)
                        if not isinstance(lb, str) or lb not in OPTION_LABELS:
                            errors.append(f"{op}.label must be one of {sorted(OPTION_LABELS)}")
                        else:
                            labels.add(lb)
                        if tx is not None and not isinstance(tx, str):
                            errors.append(f"{op}.text must be a string")
                    if len(opts) > 0 and labels != OPTION_LABELS:
                        errors.append(f"{qp}.options labels should exactly be A/B/C/D")

    known = [p for p in seen_parts if p in PART_ORDER]
    if known and known != sorted(known, key=PART_ORDER.index):
        errors.append("root.parts are not in I->II->III->IV order")

    return ValidationResult(len(errors) == 0, errors)
