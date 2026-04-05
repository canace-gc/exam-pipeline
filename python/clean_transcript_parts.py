import argparse
import json
import re
from pathlib import Path
from typing import Any


PART_RULES = [
    ("Part I", "Writing", "writing"),
    ("Part II", "Listening Comprehension", "listeningcomprehension"),
    ("Part III", "Reading Comprehension", "readingcomprehension"),
    ("Part IV", "Translation", "translation"),
]

DEFAULT_THRESHOLDS = {
    "low": {"boundary_alnum_limit": 3, "boundary_conf_limit": 55, "boundary_zone_px": 50},
    "normal": {"boundary_alnum_limit": 8, "boundary_conf_limit": 75, "boundary_zone_px": 70},
    "aggressive": {"boundary_alnum_limit": 14, "boundary_conf_limit": 88, "boundary_zone_px": 95},
}


def compact(s: str) -> str:
    return "".join(ch.lower() for ch in s if ch.isalnum())


def normalize_part_line(line: str) -> str:
    line_stripped = line.strip()
    line_compact = compact(line_stripped)
    if not line_compact:
        return line

    for part_label, phrase, phrase_compact in PART_RULES:
        if phrase_compact not in line_compact:
            continue

        if phrase == "Writing":
            m = re.search(r"writing\b(.*)$", line_stripped, flags=re.IGNORECASE)
        elif phrase == "Listening Comprehension":
            m = re.search(r"listening\s*comprehension\b(.*)$", line_stripped, flags=re.IGNORECASE)
        elif phrase == "Reading Comprehension":
            m = re.search(r"reading\s*comprehension\b(.*)$", line_stripped, flags=re.IGNORECASE)
        else:
            m = re.search(r"translation\b(.*)$", line_stripped, flags=re.IGNORECASE)

        tail = m.group(1) if m else ""
        tail = tail.rstrip()
        if tail:
            return f"{part_label} {phrase}{tail}"
        return f"{part_label} {phrase}"

    return line


def scrub_inline_noise(line: str) -> str:
    s = line.rstrip("\r\n")
    if not s.strip():
        return s
    s = re.sub(r"^(?:[\|,;:·`'\"“”‘’]+)\s+(?=[A-Za-z0-9\(\[])", "", s)
    s = re.sub(r"\s{4,}[:;,.\|]+$", "", s)
    s = re.sub(r"^(Section\s+[A-Z])\s{4,}[A-Za-z]{1,3}[,.:;]?$", r"\1", s, flags=re.IGNORECASE)
    s = re.sub(r"^(?:[\|,;:·`'\"“”‘’]+\s+)+(?=[A-D][\)\.\:、]\s*)", "", s)
    s = re.sub(r"\s{4,}[:;,.\|]+(?=\s*$)", "", s)
    return s


def is_page_marker_line(line: str) -> bool:
    return bool(re.match(r"^\[\[PAGE_BREAK:\d+\]\]$", line.strip(), flags=re.IGNORECASE))


def resolve_paths(input_arg: str) -> tuple[Path, Path]:
    project_root = Path(__file__).resolve().parent.parent
    outputs_root = project_root / "outputs"
    raw_input = Path(input_arg)
    if raw_input.is_absolute():
        input_path = raw_input
    elif raw_input.parent == Path("."):
        input_path = outputs_root / raw_input
    else:
        input_path = project_root / raw_input
    if not input_path.exists():
        raise FileNotFoundError(f"input file not found: {input_path}")
    return project_root, input_path


def auto_lines_meta_path(input_path: Path) -> Path:
    base = input_path.with_suffix("")
    return base.parent / f"{base.name}.lines.json"


def default_rules_path(project_root: Path) -> Path:
    return project_root / "rules" / "learned_rules.json"


def load_learned_rules(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    return raw if isinstance(raw, dict) else {}


def apply_replacements(line: str, rules: dict[str, Any]) -> str:
    out = line
    rep = rules.get("replace_patterns", [])
    if isinstance(rep, dict):
        for k, v in rep.items():
            out = out.replace(str(k), str(v))
    elif isinstance(rep, list):
        for item in rep:
            if not isinstance(item, dict):
                continue
            src = str(item.get("from", ""))
            dst = str(item.get("to", ""))
            if src:
                out = out.replace(src, dst)
    return out


def matches_learned_drop(line: str, rules: dict[str, Any], boundary: bool) -> bool:
    drop = rules.get("drop_patterns", [])
    if not isinstance(drop, list):
        return False
    for item in drop:
        if not isinstance(item, dict):
            continue
        pattern = str(item.get("pattern", ""))
        if not pattern:
            continue
        boundary_only = bool(item.get("boundary_only", False))
        if boundary_only and not boundary:
            continue
        if re.search(pattern, line, flags=re.IGNORECASE):
            return True
    return False


def is_probable_page_noise(line: str, prev_line: str, next_line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if is_page_marker_line(s):
        return True
    surrounded_by_blank = (not prev_line.strip()) and (not next_line.strip())
    alnum = "".join(ch for ch in s if ch.isalnum())
    symbols = "".join(ch for ch in s if not ch.isalnum() and not ch.isspace())
    if surrounded_by_blank and len(alnum) <= 6:
        return True
    if len(alnum) <= 3 and len(symbols) >= 1:
        return True
    if re.match(r"^[\|\-_=~\.\s\d]+$", s):
        return True
    return False


def is_noise_with_meta(
    line: str,
    near_top: bool,
    near_tail: bool,
    avg_conf: float,
    prev_line: str,
    next_line: str,
    rules: dict[str, Any],
    cfg: dict[str, float],
) -> bool:
    s = line.strip()
    if is_probable_page_noise(s, prev_line, next_line):
        return True
    boundary = near_top or near_tail
    if matches_learned_drop(s, rules, boundary=boundary):
        return True
    if not boundary:
        return False
    alnum = "".join(ch for ch in s if ch.isalnum())
    alpha = "".join(ch for ch in s if ch.isalpha())
    symbols = "".join(ch for ch in s if not ch.isalnum() and not ch.isspace())
    if len(alnum) <= 2:
        return True
    if len(alnum) <= int(cfg["boundary_alnum_limit"]) and avg_conf >= 0 and avg_conf < cfg["boundary_conf_limit"]:
        return True
    if len(alpha) <= 6 and len(symbols) >= 2:
        return True
    return False


def drop_page_noise_with_meta(
    lines_meta: list[dict[str, Any]],
    keep_page_noise: bool,
    rules: dict[str, Any],
    cfg: dict[str, float],
) -> list[str]:
    ordered = sorted(lines_meta, key=lambda x: (int(x.get("page", 0)), int(x.get("line_index", 0))))
    if keep_page_noise:
        return [str(x.get("text", "")) for x in ordered]
    kept: list[str] = []
    for i, item in enumerate(ordered):
        text = str(item.get("text", ""))
        prev_line = str(ordered[i - 1].get("text", "")) if i > 0 else ""
        next_line = str(ordered[i + 1].get("text", "")) if i + 1 < len(ordered) else ""
        avg_conf_raw = item.get("avg_conf", -1)
        try:
            avg_conf = float(avg_conf_raw)
        except Exception:
            avg_conf = -1.0
        y_top = float(item.get("y_top", 99999))
        y_bottom = float(item.get("y_bottom", -1))
        zone = float(cfg["boundary_zone_px"])
        near_top = bool(item.get("near_top", False)) or y_top <= zone
        near_tail = bool(item.get("near_tail", False)) or y_bottom >= (1754 - zone)
        if is_noise_with_meta(text, near_top, near_tail, avg_conf, prev_line, next_line, rules, cfg):
            continue
        kept.append(text)
    return kept


def drop_page_noise_text_only(lines: list[str], keep_page_noise: bool, rules: dict[str, Any]) -> list[str]:
    if keep_page_noise:
        return lines
    kept: list[str] = []
    for i, line in enumerate(lines):
        prev_line = lines[i - 1] if i > 0 else ""
        next_line = lines[i + 1] if i + 1 < len(lines) else ""
        if is_probable_page_noise(line, prev_line, next_line):
            continue
        if matches_learned_drop(line.strip(), rules, boundary=False):
            continue
        kept.append(line)
    return kept


def choose_profile(rules: dict[str, Any], noise_level: str) -> dict[str, float]:
    cfg = dict(DEFAULT_THRESHOLDS[noise_level])
    profiles = rules.get("threshold_profiles", {})
    if isinstance(profiles, dict):
        custom = profiles.get(noise_level, {})
        if isinstance(custom, dict):
            for k in cfg.keys():
                if k in custom:
                    try:
                        cfg[k] = float(custom[k])
                    except Exception:
                        pass
    return cfg


def clean_transcript(
    input_path: Path,
    lines_meta_path: Path | None,
    keep_page_noise: bool,
    rules: dict[str, Any],
    noise_level: str,
) -> tuple[list[str], str]:
    cfg = choose_profile(rules, noise_level)
    source_mode = "text-only"
    if lines_meta_path and lines_meta_path.exists():
        meta = json.loads(lines_meta_path.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(meta, list):
            lines = drop_page_noise_with_meta(meta, keep_page_noise, rules, cfg)
            source_mode = "lines-meta"
        else:
            lines = input_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            lines = drop_page_noise_text_only(lines, keep_page_noise, rules)
    else:
        lines = input_path.read_text(encoding="utf-8", errors="ignore").splitlines()
        lines = drop_page_noise_text_only(lines, keep_page_noise, rules)

    normalized = [normalize_part_line(scrub_inline_noise(apply_replacements(line, rules))) for line in lines]
    part_i_index = None
    for i, line in enumerate(normalized):
        if line.strip().lower().startswith("part i "):
            part_i_index = i
            break
    if part_i_index is not None:
        normalized = normalized[part_i_index:]
    return normalized, source_mode


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Input txt path. Filename-only resolves under outputs/.")
    parser.add_argument("--output-name", default="", help="Optional output filename. Defaults to input filename.")
    parser.add_argument("--output-dir", default="", help="Optional output directory. Defaults to result/first.")
    parser.add_argument("--keep-page-noise", action="store_true", help="Keep probable page-break noise lines.")
    parser.add_argument("--lines-meta", default="", help="Optional .lines.json path. Defaults to input sibling.")
    parser.add_argument("--rules-file", default="", help="Optional learned rules JSON path.")
    parser.add_argument("--noise-level", default="normal", choices=["low", "normal", "aggressive"])
    args = parser.parse_args()

    project_root, input_path = resolve_paths(args.input)
    result_root = Path(args.output_dir).resolve() if args.output_dir else (project_root / "result" / "first")
    result_root.mkdir(parents=True, exist_ok=True)
    output_name = args.output_name.strip() or input_path.name
    output_path = result_root / output_name
    lines_meta_path = Path(args.lines_meta).resolve() if args.lines_meta else auto_lines_meta_path(input_path)
    rules_path = Path(args.rules_file).resolve() if args.rules_file else default_rules_path(project_root)
    rules = load_learned_rules(rules_path)

    fixed_lines, source_mode = clean_transcript(
        input_path=input_path,
        lines_meta_path=lines_meta_path,
        keep_page_noise=args.keep_page_noise,
        rules=rules,
        noise_level=args.noise_level,
    )
    output_path.write_text("\n".join(fixed_lines) + "\n", encoding="utf-8")
    print(f"input: {input_path}")
    print(f"mode: {source_mode}")
    print(f"output: {output_path}")
    print(f"lines: {len(fixed_lines)}")


if __name__ == "__main__":
    main()
