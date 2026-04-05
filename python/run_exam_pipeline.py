import argparse
import json
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from build_exam_json import build_exam_obj
from clean_transcript_parts import clean_transcript, default_rules_path
from compute_quality_metrics import main as _unused_metrics_main  # noqa: F401
from exam_schema import validate_exam_json
from generate_review_queue import build_review_queue


@dataclass
class PipelineContext:
    project_root: Path
    run_id: str
    run_root: Path
    engine: str
    dpi: int
    lang: str
    psm: int
    noise_level: str
    manual_mode: str
    use_cleaned_as_final: bool


def run_cmd(cmd: list[str], cwd: Path) -> None:
    try:
        proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8")
    except FileNotFoundError as e:
        raise RuntimeError(f"command not found: {cmd[0]}. Please ensure it is installed and in PATH.") from e
    if proc.returncode != 0:
        raise RuntimeError(f"command failed: {' '.join(cmd)}\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")


def run_ocr(ctx: PipelineContext, pdf_path: Path, out_txt: Path, out_lines_meta: Path) -> None:
    if ctx.engine == "go-tesseract":
        cmd = [
            "go",
            "run",
            r".\tesseract",
            "--pdf",
            str(pdf_path),
            "--out",
            str(out_txt),
            "--lang",
            ctx.lang,
            "--dpi",
            str(ctx.dpi),
            "--psm",
            str(ctx.psm),
            "--page-markers=true",
            "--line-meta=true",
            "--meta-out",
            str(out_lines_meta),
        ]
        run_cmd(cmd, cwd=ctx.project_root / "go")
        return

    if ctx.engine == "python-tesseract":
        cmd = [
            "python",
            str(ctx.project_root / "python" / "extract_tesseract.py"),
            "--pdf",
            str(pdf_path),
            "--out",
            str(out_txt),
            "--dpi",
            str(ctx.dpi),
            "--lang",
            ctx.lang,
            "--page-markers",
        ]
        run_cmd(cmd, cwd=ctx.project_root)
        return

    raise ValueError(f"unsupported engine: {ctx.engine}")


def write_review_queue(lines_meta_path: Path, cleaned_path: Path, out_path: Path) -> int:
    if not lines_meta_path.exists():
        payload = {"count": 0, "items": [], "reason": "lines_meta_missing"}
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    meta = json.loads(lines_meta_path.read_text(encoding="utf-8", errors="ignore"))
    if not isinstance(meta, list):
        payload = {"count": 0, "items": [], "reason": "lines_meta_invalid"}
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    cleaned_lines = {ln.strip() for ln in cleaned_path.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()}
    items = build_review_queue(meta, cleaned_lines)
    payload = {"count": len(items), "items": items, "generated_at": datetime.now().isoformat(timespec="seconds")}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(items)


def copy_if_missing(src: Path, dst: Path) -> bool:
    if dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    return True


def run_learning(ctx: PipelineContext, cleaned_path: Path, final_path: Path, lines_meta_path: Path) -> None:
    if not final_path.exists() or not cleaned_path.exists():
        return
    if cleaned_path.read_text(encoding="utf-8", errors="ignore") == final_path.read_text(encoding="utf-8", errors="ignore"):
        return
    rules_path = default_rules_path(ctx.project_root)
    cmd = [
        "python",
        str(ctx.project_root / "python" / "learn_from_revision.py"),
        "--cleaned",
        str(cleaned_path),
        "--final",
        str(final_path),
        "--rules-file",
        str(rules_path),
    ]
    if lines_meta_path.exists():
        cmd += ["--lines-meta", str(lines_meta_path)]
    run_cmd(cmd, cwd=ctx.project_root)


def run_metrics(ctx: PipelineContext, ocr_path: Path, cleaned_path: Path, final_path: Path, exam_json: Path, out_metrics: Path) -> None:
    cmd = [
        "python",
        str(ctx.project_root / "python" / "compute_quality_metrics.py"),
        "--ocr",
        str(ocr_path),
        "--cleaned",
        str(cleaned_path),
        "--final",
        str(final_path),
        "--exam-json",
        str(exam_json),
        "--out",
        str(out_metrics),
    ]
    run_cmd(cmd, cwd=ctx.project_root)


def process_one_pdf(ctx: PipelineContext, pdf_path: Path) -> dict:
    stem = pdf_path.stem
    case_root = ctx.run_root / stem
    ocr_dir = case_root / "ocr"
    clean_dir = case_root / "clean"
    review_dir = case_root / "review"
    final_dir = case_root / "final"
    json_dir = case_root / "json"
    metrics_dir = case_root / "metrics"
    for d in (ocr_dir, clean_dir, review_dir, final_dir, json_dir, metrics_dir):
        d.mkdir(parents=True, exist_ok=True)

    ocr_txt = ocr_dir / f"{stem}.txt"
    lines_meta = ocr_dir / f"{stem}.lines.json"
    run_ocr(ctx, pdf_path, ocr_txt, lines_meta)

    rules = {}
    rules_path = default_rules_path(ctx.project_root)
    if rules_path.exists():
        raw = json.loads(rules_path.read_text(encoding="utf-8", errors="ignore"))
        if isinstance(raw, dict):
            rules = raw
    cleaned_lines, mode = clean_transcript(
        input_path=ocr_txt,
        lines_meta_path=lines_meta if lines_meta.exists() else None,
        keep_page_noise=False,
        rules=rules,
        noise_level=ctx.noise_level,
    )
    cleaned_txt = clean_dir / f"{stem}.cleaned.txt"
    cleaned_txt.write_text("\n".join(cleaned_lines) + "\n", encoding="utf-8")

    review_queue = review_dir / f"{stem}.review_queue.json"
    review_count = 0
    if ctx.manual_mode in ("queue", "both"):
        review_count = write_review_queue(lines_meta, cleaned_txt, review_queue)

    final_txt = final_dir / f"{stem}.final.txt"
    manual_required = copy_if_missing(cleaned_txt, final_txt)
    exam_obj = build_exam_obj(final_txt=final_txt, source_file=pdf_path.name, run_id=ctx.run_id, engine=ctx.engine)
    validate = validate_exam_json(exam_obj)
    if not validate.ok:
        raise ValueError(f"exam json invalid for {pdf_path.name}: {validate.errors[:3]}")
    exam_json = json_dir / f"{stem}.exam.json"
    exam_json.write_text(json.dumps(exam_obj, ensure_ascii=False, indent=2), encoding="utf-8")

    run_learning(ctx, cleaned_txt, final_txt, lines_meta)
    metrics_json = metrics_dir / f"{stem}.metrics.json"
    run_metrics(ctx, ocr_txt, cleaned_txt, final_txt, exam_json, metrics_json)

    return {
        "pdf": str(pdf_path),
        "mode": mode,
        "ocr_txt": str(ocr_txt),
        "lines_meta": str(lines_meta) if lines_meta.exists() else "",
        "cleaned_txt": str(cleaned_txt),
        "review_queue": str(review_queue) if review_queue.exists() else "",
        "review_items": review_count,
        "final_txt": str(final_txt),
        "exam_json": str(exam_json),
        "metrics_json": str(metrics_json),
        "manual_required": manual_required and not ctx.use_cleaned_as_final,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default="input", help="PDF input directory")
    parser.add_argument("--run-id", default="", help="Optional run id")
    parser.add_argument("--engine", default="go-tesseract", choices=["go-tesseract", "python-tesseract"], help="OCR engine")
    parser.add_argument("--dpi", type=int, default=220, help="OCR DPI")
    parser.add_argument("--lang", default="chi_sim+eng", help="OCR language")
    parser.add_argument("--psm", type=int, default=6, help="Tesseract PSM for go-tesseract")
    parser.add_argument("--noise-level", default="normal", choices=["low", "normal", "aggressive"])
    parser.add_argument("--manual-mode", default="both", choices=["queue", "edit", "both"])
    parser.add_argument("--use-cleaned-as-final", action="store_true", help="Use cleaned text as final immediately")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parent.parent
    input_dir = (project_root / args.input_dir).resolve()
    if not input_dir.exists():
        raise FileNotFoundError(f"input dir not found: {input_dir}")
    pdfs = sorted(input_dir.glob("*.pdf"))
    if not pdfs:
        raise FileNotFoundError(f"no pdf found in {input_dir}")

    run_id = args.run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    run_root = project_root / "result" / "runs" / run_id
    run_root.mkdir(parents=True, exist_ok=True)
    ctx = PipelineContext(
        project_root=project_root,
        run_id=run_id,
        run_root=run_root,
        engine=args.engine,
        dpi=args.dpi,
        lang=args.lang,
        psm=args.psm,
        noise_level=args.noise_level,
        manual_mode=args.manual_mode,
        use_cleaned_as_final=args.use_cleaned_as_final,
    )

    results = [process_one_pdf(ctx, pdf) for pdf in pdfs]
    manifest = {
        "run_id": run_id,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "engine": args.engine,
        "input_dir": str(input_dir),
        "result_count": len(results),
        "results": results,
    }
    manifest_path = run_root / "run_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"run_id: {run_id}")
    print(f"manifest: {manifest_path}")
    print(f"pdfs: {len(results)}")
    pending = sum(1 for r in results if r.get("manual_required"))
    print(f"manual_required: {pending}")


if __name__ == "__main__":
    main()
