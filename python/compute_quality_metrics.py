import argparse
import difflib
import json
from pathlib import Path
from typing import Any


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="ignore").splitlines()


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(a=a, b=b).ratio()


def extract_exam_stats(exam_json_path: Path) -> dict[str, Any]:
    if not exam_json_path.exists():
        return {"parts_count": 0, "questions_count": 0, "part_ids": []}
    obj = json.loads(exam_json_path.read_text(encoding="utf-8", errors="ignore"))
    parts = obj.get("parts", []) if isinstance(obj, dict) else []
    if not isinstance(parts, list):
        parts = []
    q_count = 0
    ids: list[str] = []
    for p in parts:
        if not isinstance(p, dict):
            continue
        pid = str(p.get("part_id", ""))
        if pid:
            ids.append(pid)
        qs = p.get("questions", [])
        if isinstance(qs, list):
            q_count += len(qs)
    return {"parts_count": len(parts), "questions_count": q_count, "part_ids": ids}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ocr", required=True, help="OCR txt path")
    parser.add_argument("--cleaned", required=True, help="cleaned txt path")
    parser.add_argument("--final", required=True, help="final txt path")
    parser.add_argument("--exam-json", required=True, help="structured exam json path")
    parser.add_argument("--out", required=True, help="output metrics json path")
    args = parser.parse_args()

    ocr = Path(args.ocr)
    cleaned = Path(args.cleaned)
    final = Path(args.final)
    exam_json = Path(args.exam_json)
    out = Path(args.out)
    for p in (ocr, cleaned, final):
        if not p.exists():
            raise FileNotFoundError(f"missing file: {p}")

    ocr_text = ocr.read_text(encoding="utf-8", errors="ignore")
    cleaned_text = cleaned.read_text(encoding="utf-8", errors="ignore")
    final_text = final.read_text(encoding="utf-8", errors="ignore")
    ocr_lines = read_lines(ocr)
    cleaned_lines = read_lines(cleaned)
    final_lines = read_lines(final)
    exam_stats = extract_exam_stats(exam_json)

    metrics = {
        "line_counts": {"ocr": len(ocr_lines), "cleaned": len(cleaned_lines), "final": len(final_lines)},
        "reduction_ratio": {
            "ocr_to_cleaned": round((len(ocr_lines) - len(cleaned_lines)) / max(len(ocr_lines), 1), 4),
            "cleaned_to_final": round((len(cleaned_lines) - len(final_lines)) / max(len(cleaned_lines), 1), 4),
        },
        "text_similarity": {
            "cleaned_vs_final": round(similarity(cleaned_text, final_text), 4),
            "ocr_vs_final": round(similarity(ocr_text, final_text), 4),
        },
        "structure": exam_stats,
        "checks": {
            "has_all_parts": set(exam_stats["part_ids"]) >= {"I", "II", "III", "IV"},
            "question_count_nonzero": exam_stats["questions_count"] > 0,
        },
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"output: {out}")
    print(f"parts: {exam_stats['parts_count']}, questions: {exam_stats['questions_count']}")


if __name__ == "__main__":
    main()
