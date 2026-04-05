import argparse
import json
from pathlib import Path

from exam_schema import validate_exam_json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Path to exam JSON")
    args = parser.parse_args()

    p = Path(args.input)
    if not p.exists():
        raise FileNotFoundError(f"input json not found: {p}")
    data = json.loads(p.read_text(encoding="utf-8"))
    result = validate_exam_json(data)
    if result.ok:
        print("valid: true")
        print("errors: 0")
        return
    print("valid: false")
    print(f"errors: {len(result.errors)}")
    for i, e in enumerate(result.errors, start=1):
        print(f"{i}. {e}")
    raise SystemExit(1)


if __name__ == "__main__":
    main()
