import argparse
import json
import shutil
from pathlib import Path
from statistics import median

import fitz
import numpy as np
import pytesseract
from pytesseract import Output


def build_line_text(words: list[dict]) -> str:
    if not words:
        return ""
    words.sort(key=lambda x: x["x0"])
    avg_char_width = max(
        4.0,
        median(max(1.0, (w["x1"] - w["x0"]) / max(1, len(w["text"]))) for w in words),
    )
    parts = []
    prev_x1 = None
    for w in words:
        if prev_x1 is None:
            parts.append(w["text"])
        else:
            gap = max(0.0, w["x0"] - prev_x1)
            spaces = int(round(gap / avg_char_width))
            parts.append((" " * max(1, spaces)) + w["text"])
        prev_x1 = w["x1"]
    return "".join(parts).rstrip()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True, help="Input PDF file path")
    parser.add_argument("--out", required=True, help="Output text file path")
    parser.add_argument("--dpi", type=int, default=220, help="Render DPI for OCR")
    parser.add_argument("--lang", default="eng", help="Tesseract language(s), e.g. eng or chi_sim+eng")
    parser.add_argument("--page-markers", action="store_true", help="Insert [[PAGE_BREAK:n]] lines")
    args = parser.parse_args()

    if shutil.which("tesseract") is None:
        raise RuntimeError("tesseract binary not found in PATH. Install Tesseract OCR first.")

    pdf_path = Path(args.pdf)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    scale = max(args.dpi, 72) / 72.0
    mat = fitz.Matrix(scale, scale)

    pages_text = []
    with fitz.open(str(pdf_path)) as doc:
        pages = doc.page_count
        for idx, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            data = pytesseract.image_to_data(
                img, lang=args.lang, output_type=Output.DICT, config="--oem 1 --psm 6"
            )

            lines_map: dict[tuple[int, int, int], list[dict]] = {}
            n = len(data.get("text", []))
            for i in range(n):
                text = (data["text"][i] or "").strip()
                if not text:
                    continue
                conf = float(data["conf"][i]) if data["conf"][i] != "-1" else -1.0
                if conf >= 0 and conf < 20:
                    continue
                key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
                x0 = float(data["left"][i])
                w = float(data["width"][i])
                y0 = float(data["top"][i])
                token = {"text": text, "x0": x0, "x1": x0 + w, "y0": y0}
                lines_map.setdefault(key, []).append(token)

            ordered_lines = []
            for _, words in sorted(
                lines_map.items(),
                key=lambda kv: (min(w["y0"] for w in kv[1]), min(w["x0"] for w in kv[1])),
            ):
                ordered_lines.append(build_line_text(words))

            page_text = "\n".join(ordered_lines)
            if args.page_markers:
                page_text = f"[[PAGE_BREAK:{idx}]]\n" + page_text
            pages_text.append(page_text)

    text = "\n\n".join(pages_text)
    out_path.write_text(text, encoding="utf-8")
    summary = {
        "engine": "python-tesseract",
        "pages": pages,
        "text_length": len(text),
        "preview": text[:1000],
        "output_text_file": str(out_path),
    }
    print(json.dumps(summary, ensure_ascii=True))


if __name__ == "__main__":
    main()
