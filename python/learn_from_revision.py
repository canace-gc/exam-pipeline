import argparse
import difflib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any


def load_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8", errors="ignore").splitlines()


def load_rules(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "updated_at": "", "drop_patterns": [], "replace_patterns": [], "threshold_profiles": {}, "stats": {"runs": 0}}
    raw = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    return raw if isinstance(raw, dict) else {}


def infer_drop_pattern(line: str) -> tuple[str | None, bool]:
    s = line.strip()
    if not s:
        return None, True
    if re.match(r"^\[\[PAGE_BREAK:\d+\]\]$", s):
        return r"^\[\[PAGE_BREAK:\d+\]\]$", True
    if re.match(r"^[\|/\\\-\._~=\(\)\[\]\{\}:;`'\"!,\?\d\s]+$", s):
        return r"^[\|/\\\-\._~=\(\)\[\]\{\}:;`'\"!,\?\d\s]+$", True
    alnum = "".join(ch for ch in s if ch.isalnum())
    if len(alnum) <= 4:
        return r"^.{0,12}$", True
    return None, False


def update_drop_patterns(rules: dict[str, Any], removed_lines: list[str], lines_meta: list[dict[str, Any]] | None) -> None:
    existing: dict[tuple[str, bool], dict[str, Any]] = {}
    for item in rules.get("drop_patterns", []):
        if not isinstance(item, dict):
            continue
        k = (str(item.get("pattern", "")), bool(item.get("boundary_only", False)))
        existing[k] = item

    meta_map: dict[str, list[dict[str, Any]]] = {}
    if isinstance(lines_meta, list):
        for row in lines_meta:
            t = str(row.get("text", "")).strip()
            if t:
                meta_map.setdefault(t, []).append(row)

    for line in removed_lines:
        pattern, boundary_only = infer_drop_pattern(line)
        if not pattern:
            continue
        rows = meta_map.get(line.strip(), [])
        if rows:
            boundary_only = any(bool(r.get("near_top", False) or r.get("near_tail", False)) for r in rows)
        key = (pattern, boundary_only)
        if key not in existing:
            existing[key] = {"pattern": pattern, "boundary_only": boundary_only, "count": 0, "examples": []}
        existing[key]["count"] = int(existing[key].get("count", 0)) + 1
        ex = existing[key].get("examples", [])
        if line not in ex and len(ex) < 5:
            ex.append(line)
        existing[key]["examples"] = ex
    rules["drop_patterns"] = sorted(existing.values(), key=lambda x: int(x.get("count", 0)), reverse=True)


def update_replace_patterns(rules: dict[str, Any], cleaned_lines: list[str], final_lines: list[str]) -> None:
    existing: dict[tuple[str, str], dict[str, Any]] = {}
    for item in rules.get("replace_patterns", []):
        if not isinstance(item, dict):
            continue
        k = (str(item.get("from", "")), str(item.get("to", "")))
        existing[k] = item
    matcher = difflib.SequenceMatcher(a=cleaned_lines, b=final_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "replace" or i2 - i1 != 1 or j2 - j1 != 1:
            continue
        src = cleaned_lines[i1].strip()
        dst = final_lines[j1].strip()
        if not src or not dst or src == dst:
            continue
        if abs(len(src) - len(dst)) > 20 or len(src) > 200 or len(dst) > 200:
            continue
        key = (src, dst)
        if key not in existing:
            existing[key] = {"from": src, "to": dst, "count": 0}
        existing[key]["count"] = int(existing[key].get("count", 0)) + 1
    rules["replace_patterns"] = sorted(existing.values(), key=lambda x: int(x.get("count", 0)), reverse=True)


def maybe_update_thresholds(rules: dict[str, Any], removed_lines: list[str], lines_meta: list[dict[str, Any]] | None) -> None:
    if not isinstance(lines_meta, list) or not removed_lines:
        return
    removed_set = Counter([x.strip() for x in removed_lines if x.strip()])
    confs = []
    for row in lines_meta:
        t = str(row.get("text", "")).strip()
        if removed_set.get(t, 0) <= 0:
            continue
        if not (bool(row.get("near_top", False)) or bool(row.get("near_tail", False))):
            continue
        try:
            c = float(row.get("avg_conf", -1))
        except Exception:
            c = -1.0
        if c >= 0:
            confs.append(c)
    if not confs:
        return
    avg_conf = sum(confs) / len(confs)
    profiles = rules.setdefault("threshold_profiles", {})
    normal = profiles.setdefault("normal", {})
    old = float(normal.get("boundary_conf_limit", 75))
    normal["boundary_conf_limit"] = round(old * 0.8 + avg_conf * 0.2, 2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleaned", required=True, help="Path to cleaned txt")
    parser.add_argument("--final", required=True, help="Path to final manually corrected txt")
    parser.add_argument("--rules-file", required=True, help="Path to learned_rules.json")
    parser.add_argument("--lines-meta", default="", help="Optional lines metadata json")
    args = parser.parse_args()

    cleaned_path = Path(args.cleaned)
    final_path = Path(args.final)
    rules_path = Path(args.rules_file)
    if not cleaned_path.exists():
        raise FileNotFoundError(f"cleaned file not found: {cleaned_path}")
    if not final_path.exists():
        raise FileNotFoundError(f"final file not found: {final_path}")

    cleaned_lines = load_lines(cleaned_path)
    final_lines = load_lines(final_path)
    cleaned_set = Counter([x.strip() for x in cleaned_lines if x.strip()])
    final_set = Counter([x.strip() for x in final_lines if x.strip()])
    removed_lines: list[str] = []
    for line, cnt in cleaned_set.items():
        diff = cnt - final_set.get(line, 0)
        if diff > 0:
            removed_lines.extend([line] * diff)

    lines_meta = None
    if args.lines_meta:
        meta_path = Path(args.lines_meta)
        if meta_path.exists():
            raw = json.loads(meta_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(raw, list):
                lines_meta = raw

    rules = load_rules(rules_path)
    update_drop_patterns(rules, removed_lines, lines_meta)
    update_replace_patterns(rules, cleaned_lines, final_lines)
    maybe_update_thresholds(rules, removed_lines, lines_meta)
    stats = rules.setdefault("stats", {})
    stats["runs"] = int(stats.get("runs", 0)) + 1
    stats["last_removed_lines"] = len(removed_lines)
    rules["updated_at"] = datetime.now().isoformat(timespec="seconds")

    rules_path.parent.mkdir(parents=True, exist_ok=True)
    rules_path.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"rules_file: {rules_path}")
    print(f"removed_lines: {len(removed_lines)}")
    print(f"replace_patterns: {len(rules.get('replace_patterns', []))}")
    print(f"drop_patterns: {len(rules.get('drop_patterns', []))}")


if __name__ == "__main__":
    main()
