# ViPDFTranslate — Project Specification

**Version:** 0.1.0
**Date:** 2026-08-28
**License:** AGPL-3.0

A specialized open-source tool that translates **text-based PDFs** from
**English → Vietnamese** and **Chinese → Vietnamese** while preserving the
original layout as much as possible. Optimized for technical documents and
contracts.

This file is the authoritative project specification. It complements the
`ViPDFTranslate_Implementation_Plan.md` (detailed implementation plan) and the
`design/vipdftranslate_ui_mockup.html` (UI/UX reference mockup).

---

## 1. Origin

- **Forked from:** `PDFMathTranslate/PDFMathTranslate-next`
- **Base commit:** `3538a8195d8379fe3fb4a0117c88d15c5b7b5e89` (2026-04-08)
- **Engine:** BabelDOC `0.6.4` and PyMuPDF `>=1.26.7,<1.27.0`, pinned in
  `pyproject.toml`.
- **Rationale:** BabelDOC provides superior layout fidelity, visual aesthetics,
  and terminology consistency. We treat BabelDOC as a black-box engine and only
  modify the frontend layer (`vipdftranslate` package).

## 2. Core Constraints (must never be relaxed)

1. **Language pairs are strictly limited to:**
   - `en → vi`
   - `zh` / `zh-CN` / `zh-TW` → `vi`
   - Any other source or target language is rejected with a clear error.
2. Target language `vi` is the default and cannot be changed.
3. Layout fidelity and terminology consistency are always prioritized over
   translation speed.
4. Glossary support is a core feature, not optional.
5. Scanned PDFs (no text layer) are **not** supported in v1; detect and fail
   early with a clear message.
6. Never hardcode or log API keys. Read from environment variables or `.env`.
7. PDF graphics/paths, table rules, forms, curves and formula regions must be
   preserved by default; opt-out switches are explicit and forwarded to
   BabelDOC 0.6.4. Formula placeholder hints are experimental and OFF by
   default.
8. The Windows portable distribution must resolve all runtime, config, job,
   cache, model and font paths relative to its own bundle directory. It must
   not depend on the build machine's absolute paths or a system Python install.

## 3. Outputs

- `*-mono.pdf` → Vietnamese-only
- `*-dual.pdf` → Bilingual (original + translation)
- `*.vi.docx` → Vietnamese Word document (Flow Mode only, `--export-docx`).
  Flowing document for editing in Word; not a pixel copy of the PDF.

## 3a. Rendering Modes (`--layout-mode`, plan v1.2 §2.5)

- **strict** (default): BabelDOC typesetting, exact positional fidelity — for
  documents with heavy tables / multi-column / figures.
- **flow**: ViPDFTranslate flow renderer (`vipdftranslate/render/flow_renderer.py`)
  reuses BabelDOC parsing → IR → translation unchanged, then re-lays out text
  blocks with one fixed body font size (Noto Sans), justified body, hanging
  lists, natural reflow and recomputed page numbers. Raster figures and complex
  formulas are inserted as atomic image clips; text-bearing table regions are
  reflowed/linearized rather than pasted as source-language pixels, and simple
  ASCII formulas can remain inline text using the authoritative paragraph text. Source-page
  mapping is page-local, figures are discovered from PyMuPDF image metadata,
  and blocks are emitted in stable geometric reading order. Dual output
  appends the flowed translation after the original pages. WebUI recommends
  Flow for text-heavy documents. Never auto-switched silently.

## 3b. Vietnamese text cleanup

Translated strings are NFC-normalized and control characters (e.g. U+0003
injected by some MT backends / Strict CID mapping) are replaced with spaces
(`vipdftranslate/textnorm.py`), applied after every engine call and again in
the Flow renderer / DOCX exporter.

## 3c. PDF preservation options

The integration forwards the relevant BabelDOC 0.6.4 settings instead of
silently dropping them. The safe defaults are graphic/path processing enabled,
table-rule removal disabled, form and curve rendering enabled, and formula
offset calculation enabled. The WebUI exposes these as **preserve graphics**,
**preserve table lines**, optional **primary font family**, and an experimental
**formula placeholder hint** toggle. The formula hint remains OFF by default;
it is not part of the safe rendering contract.

## 4. Interfaces

- CLI (`vipdftranslate`)
- WebUI (`vipdftranslate --gui`) — custom FastAPI frontend following the
  UI/UX Design System (section 4.2a of the implementation plan)
- Docker image

On Windows, the WebUI path controls use the native PowerShell
`-NoProfile -STA` dialog. `/api/pick-path` distinguishes a selected path from
user cancellation and reports structured error states such as unavailable,
picker failure, invalid response and timeout. Cancellation is not an error;
there is no Tk fallback on Windows. `/api/jobs/{id}/save` accepts a destination
directory plus an optional source/variant name map, so users can save all
outputs or an explicit subset. It validates the destination, PDF/DOCX suffixes,
Windows-invalid and reserved names, and handles collisions without changing
the finished job outputs.

## 5. Translation Services (v1)

Kept: **Google Translate web** (default), **DeepL**, **Bing**, **Gemini API**,
**OpenAI**, **OpenAI-compatible**, and **Ollama** (local). Other upstream
engines remain outside the supported v1 service aliases.

Gemini is a separate provider from Google Translate web. Its adapter calls the
REST `generateContent` endpoint directly, requires an explicit model, sends the
key in the `x-goog-api-key` header, and retries only transient failures a
bounded number of times. `POST /api/models` lists pages and filters to models
that advertise `generateContent`; `POST /api/test-connection` performs a small
real probe for the selected model. Live use requires the user's own key and
quota; provider tests may use deterministic mock responses.

## 6. Configuration

- CLI flags and env vars (prefix `VIPDFTRANSLATE_`) are auto-generated from the
  pydantic settings model (`vipdftranslate/config/model.py`).
- In a normal source install, user defaults are stored at
  `~/.config/vipdftranslate/`. Portable launchers override config, cache, jobs
  and user-profile locations to `<bundle>\data\`, so a copied bundle does
  not read or write machine-specific absolute paths.
- Glossary CSV format: `source,target[,tgt_lng]` (see BabelDOC `Glossary.from_csv`).

## 7. Security & Secrets

- API keys are read from env vars or `.env` (excluded via `.gitignore`).
- WebUI sensitive inputs are masked and never persisted to disk in plaintext;
  provider keys, including `gemini_api_key`, are not stored in browser
  `localStorage` and are sent only for the current request.
- Sample PDFs in `tests/sample_pdfs/` must be license-clean; never commit real
  client/contract data.

## 8. Upstream Tracking

- `babeldoc` is pinned to `0.6.4`; PyMuPDF is pinned to
  `>=1.26.7,<1.27.0` for the current rendering integration.
- Upstream (PDFMathTranslate-next) is under active development; review changes
  manually before adopting, since breaking changes are likely.

## 9. Current implementation notes

The upgrade is implemented in the `vipdftranslate` frontend/integration layer.
Strict remains the default for positional fidelity; Flow adds page-local source
mapping, image-metadata figure discovery, stable reading order and explicit
formula text/image handling. The portable Windows bundle contains a root
`ViPDFTranslate.exe`, embedded Python and warmed assets; its launchers resolve
paths from the bundle directory and are intended to work after copy/unzip on a
Windows x64 machine without installing Python or project dependencies.

The BabelDOC formula placeholder hint is intentionally experimental and stays
OFF by default. A synthetic fixture currently exposes a blank-page regression
when that hint is enabled, so it is not part of the safe/default acceptance
path; complex formulas should use the normal image-preservation path.

---

*End of project specification.*
