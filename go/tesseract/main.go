package main

import (
	"bytes"
	"encoding/csv"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
)

type Summary struct {
	Engine         string `json:"engine"`
	Pages          int    `json:"pages"`
	TextLength     int    `json:"text_length"`
	Preview        string `json:"preview"`
	OutputTextFile string `json:"output_text_file"`
}

type OCRToken struct {
	Block  int
	Par    int
	Line   int
	Text   string
	Conf   float64
	Left   float64
	Top    float64
	Width  float64
	Height float64
}

type OCRLine struct {
	Text     string
	YTop     float64
	YBottom  float64
	AvgConf  float64
	NearTop  bool
	NearTail bool
}

type LineMeta struct {
	Page      int     `json:"page"`
	LineIndex int     `json:"line_index"`
	Text      string  `json:"text"`
	YTop      float64 `json:"y_top"`
	YBottom   float64 `json:"y_bottom"`
	AvgConf   float64 `json:"avg_conf"`
	NearTop   bool    `json:"near_top"`
	NearTail  bool    `json:"near_tail"`
}

func main() {
	pdfPath := flag.String("pdf", "", "Input PDF file path")
	outPath := flag.String("out", "", "Output text file path")
	lang := flag.String("lang", "eng", "Tesseract language(s), e.g. chi_sim+eng")
	dpi := flag.Int("dpi", 220, "Render DPI for pdftoppm")
	psm := flag.Int("psm", 6, "Tesseract page segmentation mode")
	pageMarkers := flag.Bool("page-markers", true, "Insert explicit page markers like [[PAGE_BREAK:1]]")
	writeLineMeta := flag.Bool("line-meta", true, "Write line metadata JSON")
	metaOut := flag.String("meta-out", "", "Optional line metadata output path")
	flag.Parse()

	if *pdfPath == "" || *outPath == "" {
		fail("Usage: go run ./tesseract --pdf <path> --out <path>")
	}
	if err := ensureCmd("pdftoppm"); err != nil {
		fail("pdftoppm not found in PATH. Install poppler first.")
	}
	if err := ensureCmd("tesseract"); err != nil {
		fail("tesseract not found in PATH. Install Tesseract OCR first.")
	}
	if err := os.MkdirAll(filepath.Dir(*outPath), 0o755); err != nil {
		failf("failed to create output dir: %v", err)
	}

	tmpDir, err := os.MkdirTemp("", "go-tesseract-ocr-*")
	if err != nil {
		failf("failed to create temp dir: %v", err)
	}
	defer os.RemoveAll(tmpDir)

	prefix := filepath.Join(tmpDir, "page")
	if err := renderPDFToImages(*pdfPath, prefix, *dpi); err != nil {
		failf("failed to render PDF pages: %v", err)
	}
	images, err := filepath.Glob(prefix + "-*.png")
	if err != nil {
		failf("failed to list rendered images: %v", err)
	}
	sort.Strings(images)
	if len(images) == 0 {
		fail("no rendered images found")
	}

	pages := make([]string, 0, len(images))
	allMeta := make([]LineMeta, 0, 4096)
	for i, img := range images {
		lines, err := ocrImageTSV(img, *lang, *psm)
		if err != nil {
			failf("tesseract failed on %s: %v", filepath.Base(img), err)
		}
		textLines := make([]string, 0, len(lines))
		for lineIdx, line := range lines {
			textLines = append(textLines, line.Text)
			if *writeLineMeta {
				allMeta = append(allMeta, LineMeta{
					Page:      i + 1,
					LineIndex: lineIdx + 1,
					Text:      line.Text,
					YTop:      round2(line.YTop),
					YBottom:   round2(line.YBottom),
					AvgConf:   round2(line.AvgConf),
					NearTop:   line.NearTop,
					NearTail:  line.NearTail,
				})
			}
		}
		pageText := strings.TrimRight(strings.Join(textLines, "\n"), "\r\n")
		if *pageMarkers {
			pageText = fmt.Sprintf("[[PAGE_BREAK:%d]]\n%s", i+1, pageText)
		}
		pages = append(pages, pageText)
	}

	text := strings.Join(pages, "\n\n")
	if err := os.WriteFile(*outPath, []byte(text), 0o644); err != nil {
		failf("failed to write output file: %v", err)
	}
	if *writeLineMeta {
		target := *metaOut
		if target == "" {
			base := strings.TrimSuffix(*outPath, filepath.Ext(*outPath))
			target = base + ".lines.json"
		}
		if err := os.MkdirAll(filepath.Dir(target), 0o755); err != nil {
			failf("failed to create metadata dir: %v", err)
		}
		data, err := json.MarshalIndent(allMeta, "", "  ")
		if err != nil {
			failf("failed to encode line metadata json: %v", err)
		}
		if err := os.WriteFile(target, data, 0o644); err != nil {
			failf("failed to write line metadata json: %v", err)
		}
	}

	preview := text
	if len(preview) > 1000 {
		preview = preview[:1000]
	}
	summary := Summary{Engine: "go-tesseract-cli", Pages: len(images), TextLength: len(text), Preview: preview, OutputTextFile: *outPath}
	encoded, err := json.Marshal(summary)
	if err != nil {
		failf("failed to encode summary json: %v", err)
	}
	fmt.Println(string(encoded))
}

func ensureCmd(name string) error {
	_, err := exec.LookPath(name)
	return err
}

func renderPDFToImages(pdfPath, prefix string, dpi int) error {
	cmd := exec.Command("pdftoppm", "-png", "-r", strconv.Itoa(dpi), pdfPath, prefix)
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	if err := cmd.Run(); err != nil {
		if stderr.Len() > 0 {
			return errors.New(strings.TrimSpace(stderr.String()))
		}
		return err
	}
	return nil
}

func ocrImageTSV(imagePath, lang string, psm int) ([]OCRLine, error) {
	cmd := exec.Command("tesseract", imagePath, "stdout", "-l", lang, "--oem", "1", "--psm", strconv.Itoa(psm), "tsv")
	var stderr bytes.Buffer
	cmd.Stderr = &stderr
	out, err := cmd.Output()
	if err != nil {
		if stderr.Len() > 0 {
			return nil, errors.New(strings.TrimSpace(stderr.String()))
		}
		return nil, err
	}
	tokens, err := parseTSV(out)
	if err != nil {
		return nil, err
	}
	return groupTokensToLines(tokens), nil
}

func parseTSV(raw []byte) ([]OCRToken, error) {
	r := csv.NewReader(bytes.NewReader(raw))
	r.Comma = '\t'
	r.FieldsPerRecord = -1
	_, err := r.Read()
	if err != nil {
		return nil, err
	}
	out := make([]OCRToken, 0, 1024)
	for {
		row, err := r.Read()
		if errors.Is(err, io.EOF) {
			break
		}
		if err != nil {
			return nil, err
		}
		if len(row) < 12 {
			continue
		}
		level, _ := strconv.Atoi(row[0])
		if level != 5 {
			continue
		}
		text := strings.TrimSpace(row[11])
		if text == "" {
			continue
		}
		conf, _ := strconv.ParseFloat(row[10], 64)
		if conf >= 0 && conf < 20 {
			continue
		}
		block, _ := strconv.Atoi(row[2])
		par, _ := strconv.Atoi(row[3])
		line, _ := strconv.Atoi(row[4])
		left, _ := strconv.ParseFloat(row[6], 64)
		top, _ := strconv.ParseFloat(row[7], 64)
		width, _ := strconv.ParseFloat(row[8], 64)
		height, _ := strconv.ParseFloat(row[9], 64)
		out = append(out, OCRToken{Block: block, Par: par, Line: line, Text: text, Conf: conf, Left: left, Top: top, Width: width, Height: height})
	}
	return out, nil
}

func groupTokensToLines(tokens []OCRToken) []OCRLine {
	if len(tokens) == 0 {
		return nil
	}
	type key struct{ block, par, line int }
	linesMap := map[key][]OCRToken{}
	for _, t := range tokens {
		k := key{block: t.Block, par: t.Par, line: t.Line}
		linesMap[k] = append(linesMap[k], t)
	}
	keys := make([]key, 0, len(linesMap))
	for k := range linesMap {
		keys = append(keys, k)
	}
	sort.Slice(keys, func(i, j int) bool {
		if keys[i].block != keys[j].block {
			return keys[i].block < keys[j].block
		}
		if keys[i].par != keys[j].par {
			return keys[i].par < keys[j].par
		}
		return keys[i].line < keys[j].line
	})
	out := make([]OCRLine, 0, len(keys))
	pageBottom := 0.0
	for _, t := range tokens {
		b := t.Top + maxF(t.Height, 1.0)
		if b > pageBottom {
			pageBottom = b
		}
	}
	for _, k := range keys {
		words := linesMap[k]
		sort.Slice(words, func(i, j int) bool { return words[i].Left < words[j].Left })
		avgCharW := 6.0
		charW := make([]float64, 0, len(words))
		for _, w := range words {
			r := float64(len([]rune(w.Text)))
			if r <= 0 {
				continue
			}
			charW = append(charW, maxF(1.0, w.Width/r))
		}
		if len(charW) > 0 {
			sort.Float64s(charW)
			avgCharW = charW[len(charW)/2]
		}
		var sb strings.Builder
		prevX1 := -1.0
		yTop := math.MaxFloat64
		yBottom := -1.0
		confSum := 0.0
		confCount := 0.0
		for _, w := range words {
			if prevX1 < 0 {
				sb.WriteString(w.Text)
			} else {
				gap := maxF(0, w.Left-prevX1)
				spaces := int(math.Round(gap / maxF(avgCharW, 1.0)))
				if spaces < 1 {
					spaces = 1
				}
				sb.WriteString(strings.Repeat(" ", spaces))
				sb.WriteString(w.Text)
			}
			prevX1 = w.Left + w.Width
			if w.Top < yTop {
				yTop = w.Top
			}
			bottom := w.Top + maxF(1.0, w.Height)
			if bottom > yBottom {
				yBottom = bottom
			}
			if w.Conf >= 0 {
				confSum += w.Conf
				confCount++
			}
		}
		avgConf := -1.0
		if confCount > 0 {
			avgConf = confSum / confCount
		}
		out = append(out, OCRLine{Text: strings.TrimRight(sb.String(), " "), YTop: yTop, YBottom: yBottom, AvgConf: avgConf, NearTop: yTop <= 70.0, NearTail: pageBottom > 0 && yBottom >= pageBottom-70.0})
	}
	return out
}

func maxF(a, b float64) float64 {
	if a > b {
		return a
	}
	return b
}

func round2(v float64) float64 {
	return math.Round(v*100) / 100
}

func fail(msg string) {
	fmt.Fprintln(os.Stderr, msg)
	os.Exit(1)
}

func failf(format string, args ...any) {
	fmt.Fprintf(os.Stderr, format+"\n", args...)
	os.Exit(1)
}
