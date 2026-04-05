# exam-pipeline

独立的“PDF -> OCR -> 去噪 -> 人工复核 -> 结构化试卷 JSON -> 学习迭代”项目。

## 目录

- `input/` 放待处理 PDF
- `result/` 运行产物
- `python/` 核心脚本
- `go/tesseract/` Go + Tesseract OCR
- `schemas/` JSON schema
- `templates/` 解析模板
- `rules/` 可学习规则库

## 依赖

### Python

```powershell
python -m pip install -r .\requirements.txt
```

### 系统命令

- `tesseract`（必需）
- `pdftoppm`（推荐，Go OCR 需要）
- `go`（如果用 `go-tesseract` 引擎）

## 一键跑流程

```powershell
python .\python\run_exam_pipeline.py --input-dir input --engine go-tesseract --lang "chi_sim+eng" --noise-level normal
```

快速模式（不等待人工）：

```powershell
python .\python\run_exam_pipeline.py --input-dir input --use-cleaned-as-final
```

## 常用命令

```powershell
python .\python\clean_transcript_parts.py --input .\outputs\go-tesseract.txt
python .\python\validate_exam_json.py --input .\result\runs\<run_id>\<paper>\json\<paper>.exam.json
python .\python\learn_from_revision.py --cleaned <cleaned.txt> --final <final.txt> --rules-file .\rules\learned_rules.json --lines-meta <lines.json>
```
