import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from exam_schema import validate_exam_json


PART_HEADER_PATTERNS = [
    ("I", re.compile(r"^\s*Part\s+I\s+Writing(?:\s*\(.*minutes.*\))?\s*$", flags=re.IGNORECASE), "Writing"),
    ("II", re.compile(r"^\s*Part\s+II\s+Listening\s*Comprehension(?:\s*\(.*minutes.*\))?\s*$", flags=re.IGNORECASE), "Listening Comprehension"),
    ("III", re.compile(r"^\s*Part\s+III\s+Reading\s*Comprehension(?:\s*\(.*minutes.*\))?\s*$", flags=re.IGNORECASE), "Reading Comprehension"),
    ("IV", re.compile(r"^\s*Part\s+IV\s+Translation(?:\s*\(.*minutes.*\))?\s*$", flags=re.IGNORECASE), "Translation"),
]
SECTION_RE = re.compile(r"^\s*Section\s+([A-Z])\s*$", flags=re.IGNORECASE)
Q_START_RE = re.compile(r"^\s*(\d{1,3})[\.\,:、]\s*(.*)$")
OPT_RE = re.compile(r"([A-D])[\)\.\:、]\s*([^A-D]*?)(?=(?:\s+[A-D][\)\.\:、]\s*)|$)")


def parse_part_header(line: str) -> tuple[str, str] | None:
    for part_id, pat, title in PART_HEADER_PATTERNS:
        if pat.match(line):
            return part_id, title
    return None


def split_parts(lines: list[str]) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines:
        header = parse_part_header(line.strip())
        if header is not None:
            if current:
                parts.append(current)
            part_id, title = header
            current = {"part_id": part_id, "title": title, "lines": []}
            continue
        if current is not None:
            current["lines"].append(line)
    if current:
        parts.append(current)
    return parts


def split_sections(lines: list[str]) -> list[dict[str, str]]:
    sections: list[dict[str, str]] = []
    cur_name = "Main"
    cur_lines: list[str] = []
    for line in lines:
        m = SECTION_RE.match(line.strip())
        if m:
            if cur_lines:
                sections.append({"name": cur_name, "raw_text": "\n".join(cur_lines).strip()})
            cur_name = f"Section {m.group(1).upper()}"
            cur_lines = []
            continue
        cur_lines.append(line)
    if cur_lines:
        sections.append({"name": cur_name, "raw_text": "\n".join(cur_lines).strip()})
    return sections


def parse_questions(lines: list[str], source_part: str) -> list[dict[str, Any]]:
    questions: list[dict[str, Any]] = []
    cur_q: dict[str, Any] | None = None

    def flush_question() -> None:
        nonlocal cur_q
        if cur_q is None:
            return
        if cur_q["options"]:
            labels = ["A", "B", "C", "D"]
            opts = {o["label"]: o["text"] for o in cur_q["options"]}
            cur_q["options"] = [{"label": lb, "text": opts.get(lb, "")} for lb in labels]
        questions.append(cur_q)
        cur_q = None

    for line in lines:
        s = line.strip()
        if not s:
            continue
        qm = Q_START_RE.match(s)
        if qm:
            flush_question()
            q_num = int(qm.group(1))
            rest = qm.group(2).strip()
            cur_q = {"number": q_num, "stem": "", "options": [], "source_part": source_part}
            if rest:
                option_hits = OPT_RE.findall(rest)
                if option_hits:
                    for lb, tx in option_hits:
                        cur_q["options"].append({"label": lb, "text": tx.strip()})
                else:
                    cur_q["stem"] = rest
            continue
        if cur_q is None:
            continue
        option_hits = OPT_RE.findall(s)
        if option_hits:
            for lb, tx in option_hits:
                cur_q["options"].append({"label": lb, "text": tx.strip()})
        else:
            cur_q["stem"] = f"{cur_q['stem']} {s}".strip()
    flush_question()
    return questions


def build_exam_obj(final_txt: Path, source_file: str, run_id: str, engine: str) -> dict[str, Any]:
    lines = final_txt.read_text(encoding="utf-8", errors="ignore").splitlines()
    part_blks = split_parts(lines)
    parts: list[dict[str, Any]] = []
    for blk in part_blks:
        lines_in_part = blk["lines"]
        parts.append(
            {
                "part_id": blk["part_id"],
                "title": blk["title"],
                "raw_text": "\n".join(lines_in_part).strip(),
                "sections": split_sections(lines_in_part),
                "questions": parse_questions(lines_in_part, blk["part_id"]),
            }
        )
    return {
        "paper_meta": {
            "source_file": source_file,
            "run_id": run_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "engine": engine,
        },
        "parts": parts,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Path to final txt")
    parser.add_argument("--out", required=True, help="Output exam JSON path")
    parser.add_argument("--source-file", required=True, help="Original source PDF filename")
    parser.add_argument("--run-id", required=True, help="Pipeline run id")
    parser.add_argument("--engine", default="", help="OCR engine name")
    args = parser.parse_args()

    input_path = Path(args.input)
    out_path = Path(args.out)
    if not input_path.exists():
        raise FileNotFoundError(f"final txt not found: {input_path}")
    obj = build_exam_obj(input_path, args.source_file, args.run_id, args.engine)
    result = validate_exam_json(obj)
    if not result.ok:
        raise ValueError("exam json validation failed: " + " | ".join(result.errors[:5]))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"output: {out_path}")
    print(f"parts: {len(obj['parts'])}")
    print(f"questions: {sum(len(p['questions']) for p in obj['parts'])}")


if __name__ == "__main__":
    main()
