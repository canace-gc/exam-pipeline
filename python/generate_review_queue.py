import argparse
import json
import re
from pathlib import Path
from typing import Any


def load_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="ignore").splitlines()


def score_line(text: str, near_top: bool, near_tail: bool, avg_conf: float) -> tuple[int, list[str]]:
    score = 0
    reasons: list[str] = []
    s = text.strip()
    if not s:
        return score, reasons
    if near_top or near_tail:
        score += 2
        reasons.append("page_boundary")
    if avg_conf >= 0 and avg_conf < 70:
        score += 2
        reasons.append("low_confidence")
    if re.match(r"^[\|/\\\-\._~=\(\)\[\]\{\}:;`'\"!,\?\d\s]+$", s):
        score += 3
        reasons.append("symbol_only")
    if len("".join(ch for ch in s if ch.isalnum())) <= 4:
        score += 1
        reasons.append("very_short")
    if "[[PAGE_BREAK:" in s:
        score += 3
        reasons.append("page_marker")
    return score, reasons


def build_review_queue(lines_meta: list[dict[str, Any]], cleaned_lines: set[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in sorted(lines_meta, key=lambda x: (int(x.get("page", 0)), int(x.get("line_index", 0)))):
        text = str(row.get("text", ""))
        if not text.strip():
            continue
        near_top = bool(row.get("near_top", False))
        near_tail = bool(row.get("near_tail", False))
        try:
            avg_conf = float(row.get("avg_conf", -1))
        except Exception:
            avg_conf = -1.0
        score, reasons = score_line(text, near_top, near_tail, avg_conf)
        removed_in_cleaned = text not in cleaned_lines
        if removed_in_cleaned:
            score += 2
            reasons.append("removed_in_cleaned")
        if score < 3:
            continue
        items.append(
            {
                "id": f"p{int(row.get('page', 0))}_l{int(row.get('line_index', 0))}",
                "page": int(row.get("page", 0)),
                "line_index": int(row.get("line_index", 0)),
                "text": text,
                "avg_conf": avg_conf,
                "near_top": near_top,
                "near_tail": near_tail,
                "removed_in_cleaned": removed_in_cleaned,
                "risk_score": score,
                "reasons": reasons,
                "suggested_action": "drop" if score >= 5 else "review",
            }
        )
    items.sort(key=lambda x: (-int(x["risk_score"]), int(x["page"]), int(x["line_index"])))
    return items


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lines-meta", required=True, help="Path to *.lines.json")
    parser.add_argument("--cleaned", required=True, help="Path to cleaned txt")
    parser.add_argument("--out", required=True, help="Output review_queue.json path")
    args = parser.parse_args()

    lines_meta_path = Path(args.lines_meta)
    cleaned_path = Path(args.cleaned)
    out_path = Path(args.out)
    if not lines_meta_path.exists():
        raise FileNotFoundError(f"lines meta not found: {lines_meta_path}")
    if not cleaned_path.exists():
        raise FileNotFoundError(f"cleaned txt not found: {cleaned_path}")

    meta = json.loads(lines_meta_path.read_text(encoding="utf-8", errors="ignore"))
    if not isinstance(meta, list):
        raise ValueError("lines meta file is not an array")
    cleaned_lines = {ln.strip() for ln in load_lines(cleaned_path) if ln.strip()}
    queue = build_review_queue(meta, cleaned_lines)
    payload = {"lines_meta": str(lines_meta_path), "cleaned_file": str(cleaned_path), "items": queue, "count": len(queue)}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"output: {out_path}")
    print(f"items: {len(queue)}")


if __name__ == "__main__":
    main()
