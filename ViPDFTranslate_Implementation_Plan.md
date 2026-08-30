# ViPDFTranslate – Detailed Implementation Plan

**Version:** 1.4
**Date:** 2026-08-28
**Base:** PDFMathTranslate-next + BabelDOC
**Goal:** Create a specialized open-source tool that translates PDF documents from English → Vietnamese and Chinese → Vietnamese while preserving readability and a professional appearance. Two rendering strategies are supported: **Strict Mode** (exact positional layout fidelity, for documents with heavy tables/figures/multi-column) and **Flow Mode** (a single consistent font size throughout, text reflows and pages extend as needed — for text-heavy documents such as contracts and manuals where font consistency matters more than pixel-exact positioning). Flow Mode can also emit a Vietnamese `.docx` for editing in Word.

> **Changelog v1.4:** implemented the save/provider/PDF upgrade. Windows native
> picker outcomes are now selected/cancelled/typed errors; Save supports explicit
> output subsets and validates Windows filenames. Google Translate web remains a
> separate compatibility provider, while Gemini uses direct REST with an explicit
> model, dynamic model listing and a bounded probe. The PDF pair is pinned to
> BabelDOC 0.6.4 / PyMuPDF 1.26.7. Flow now maps filtered IL pages back to the
> correct source page, discovers raster figures from PyMuPDF, keeps safe ASCII
> formula text inline, clips complex maths, merges word fragments split by the
> parser, and orders narrow table fallback lines by visual row. Windows release
> output is a relocatable `ViPDFTranslate.exe` bundle with embedded Python/assets.
>
> **Changelog v1.3:** Flow renderer is PyMuPDF (not WeasyPrint) for portable Windows. Added Vietnamese text cleanup (`textnorm.clean_vi_text`: NFC + control-char stripping), justified body + hanging lists in Flow, and **DOCX export** from the same Flow IR (`--export-docx`, WebUI Word chip, `GET /download?variant=docx`). WebUI recommends Flow for text-heavy files; Word requires Flow. Default layout mode remains `strict` (never auto-switched).
>
> **Changelog v1.2:** added **Flow Mode** as a first-class rendering path (section 2.5) to solve font-size inconsistency and text overlap for text-heavy documents — replaces the earlier reliance on tuning BabelDOC's per-paragraph scale-to-fit alone. Added `--layout-mode` flag, flow-mode risks (2.6), updated architecture diagram, test cases, and success criteria accordingly. Added section 9.7 flagging that BabelDOC's "global/two-stage scale" behavior could not be confirmed from public docs and must be verified in source before Phase 2 planning depends on it.
>
> **Changelog v1.1:** added UI/UX Design System (4.2a) and a static HTML reference mockup (`design/vipdftranslate_ui_mockup.html`); added section 9 covering error handling, API key management, cost estimation, dependency pinning, batch UX, and test sample sourcing — gaps identified during review of v1.0.

> This document is written so that **any AI model** can read it and fully implement the project without needing additional conversation context.

---

## 1. Project Overview

### 1.1 Project Name
**ViPDFTranslate**

### 1.2 Core Objectives
- Translate **text-based PDFs** (PDFs that already have a text layer).
- Supported language pairs **only**:
  - English → Vietnamese (`en` → `vi`)
  - Chinese → Vietnamese (`zh` / `zh-CN` / `zh-TW` → `vi`)
- Preserve original layout at the highest possible quality (tables, multi-column, headers, footers, font styles, spacing) in **Strict Mode**.
- Offer **Flow Mode** for text-heavy documents: one consistent body font size for the whole document, natural text reflow, and extra pages if needed — trading exact positional fidelity for readability and visual consistency. See section 2.5.
- Prioritize **terminology consistency** (critical for contracts and technical documents).
- Output files:
  - `*-mono.pdf` → Vietnamese only
  - `*-dual.pdf` → Bilingual (original + translation)
  - `*.vi.docx` → Vietnamese Word (Flow Mode + `--export-docx` only)
- Provide three interfaces:
  - Command Line Interface (CLI)
  - FastAPI WebUI (`vipdftranslate/web/index.html`)
  - Docker image / Windows portable folder

### 1.3 Out of Scope (Do Not Implement in First Version)
- Scanned PDF / OCR support
- Support for any other language pairs
- Multi-user system / authentication / database
- Advanced enterprise features

### 1.4 License
Keep **AGPL-3.0** (same as the base projects).

---

## 2. Recommended Base Repository

**Primary Base:**  
https://github.com/PDFMathTranslate/PDFMathTranslate-next

**Why this base?**
- It is the official reference implementation of BabelDOC.
- BabelDOC provides superior layout fidelity, visual aesthetics, and terminology consistency compared to the original PDFMathTranslate 1.x.
- Already includes CLI, Gradio WebUI, Docker support, and many translation backends.
- Best foundation for a high-quality specialized tool.

**Related repositories:**
- BabelDOC (engine): https://github.com/funstory-ai/BabelDOC
- BabelDOC Assets (fonts & models): https://github.com/funstory-ai/BabelDOC-Assets

---

## 3. High-Level Architecture

```
┌─────────────────────────────────────────────────────┐
│                  User Interfaces                     │
│         CLI  |  Gradio WebUI  |  Docker              │
└──────────────────────┬──────────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────────┐
│              ViPDFTranslate Layer                    │
│  - Language restriction (EN/ZH → VI only)            │
│  - Glossary management                               │
│  - Translation service factory                       │
│  - Configuration & validation                        │
│  - --layout-mode selector (strict | flow)            │
└──────────────────────┬──────────────────────────────┘
                       │
┌──────────────────────▼──────────────────────────────┐
│         BabelDOC Engine (reused unchanged)           │
│  - PDF Parsing → Intermediate Representation (IR)    │
│  - Layout Analysis (DocLayout-YOLO)                  │
│  - Translation (glossary-constrained)                │
└──────────────────────┬──────────────────────────────┘
                       │
              ┌────────┴─────────┐
              ▼                  ▼
┌──────────────────────┐  ┌──────────────────────────┐
│   Strict Renderer     │  │     Flow Renderer         │
│   (BabelDOC default)  │  │  (ViPDFTranslate-built)   │
│  - Adaptive scale-to- │  │  - WeasyPrint / ReportLab │
│    fit typesetting    │  │  - One fixed body font    │
│  - Exact positioning  │  │    size for whole doc     │
│  - Best for tables /  │  │  - Natural reflow, extra  │
│    figures / columns  │  │    pages as needed        │
│                        │  │  - Best for text-heavy    │
│                        │  │    contracts/manuals      │
└──────────────────────┘  └──────────────────────────┘
              │                  │
              └────────┬─────────┘
                       ▼
              PDF Output (mono / dual)
```

---

## 4. Implementation Phases

### Phase 0 – Project Setup (1 day)

**Tasks:**

1. Fork the repository:
   ```bash
   git clone https://github.com/PDFMathTranslate/PDFMathTranslate-next.git ViPDFTranslate
   cd ViPDFTranslate
   ```

2. Rename the project:
   - Change package name from `pdf2zh_next` / `pdf2zh` to `vipdftranslate`.
   - Update all references in:
     - `pyproject.toml`
     - `setup.cfg` / `setup.py` (if exists)
     - Entry points
     - Import statements
     - README.md
     - Documentation

3. Create this file as `PROJECT_SPEC.md` inside the repository root.

4. Update `LICENSE` if needed (keep AGPL-3.0).

5. Create a clean git history starting point (optional but recommended).

**Success Criteria:**
- Project can be installed with `pip install -e .`
- Command `vipdftranslate --help` works (even if functionality is still the same as original).

---

### Phase 1 – Language Restriction & Core Slim-down (3–5 days)

**Goal:** Force the tool to only accept English/Chinese → Vietnamese.

**Detailed Tasks:**

1. **Create language whitelist**
   ```python
   ALLOWED_SOURCE_LANGS = {"en", "zh", "zh-cn", "zh-tw", "zh-CN", "zh-TW"}
   ALLOWED_TARGET_LANGS = {"vi"}
   ```

2. **Locate and modify language handling code**
   - Search for all places that handle `lang_in`, `lang_out`, `source_lang`, `target_lang`.
   - Typical locations:
     - CLI argument parser
     - Config / Settings model
     - `high_level.py`
     - Translator factory
   - Add strict validation. Raise clear error if invalid language is provided.

3. **Set sensible defaults**
   - Default `lang_in = "en"`
   - Default `lang_out = "vi"`

4. **Update CLI interface**
   Recommended commands after change:
   ```bash
   vipdftranslate document.pdf                     # EN → VI (default)
   vipdftranslate document.pdf --from zh           # ZH → VI
   vipdftranslate document.pdf --from en --to vi   # explicit
   vipdftranslate document.pdf --layout-mode flow --export-docx  # flow PDF + Word, see 2.5
   ```

5. **Remove multi-language UI options**
   - In Gradio WebUI: only show source language as English / Chinese.
   - Target language should be fixed as Vietnamese (or hidden).

**Success Criteria:**
- Tool rejects any language pair other than EN/ZH → VI with a clear error message.
- Default behavior is English → Vietnamese.

---

### Phase 2 – Vietnamese & Domain Optimization (4–6 days)

**Goal:** Optimize for Vietnamese text and for technical documents + contracts.

#### 2.1 Font Support
- Ensure good Vietnamese fonts are available and embedded.
- Recommended fonts: Noto Sans / Noto Serif, Source Han Sans/Serif, Lxgw WenKai.
- Check BabelDOC-Assets and make sure Vietnamese characters render correctly.
- Add fallback font logic if needed.

#### 2.2 Text Expansion Handling
Vietnamese text is typically 20–40% longer than English, which causes BabelDOC's default per-paragraph scale-to-fit to shrink font sizes unevenly and, in the worst case, overlap text. Two strategies are available depending on `--layout-mode`:

**Strict Mode (fallback / for tables & multi-column docs):**
- BabelDOC already has adaptive typesetting (reflow → reduce line-spacing → reduce scale → expand bounding box). See `docs.ImplementationDetails.Typesetting` in the BabelDOC repo for the exact algorithm.
- Tune the existing parameters for Vietnamese: allow scale down to ~0.75–0.8 as the acceptable floor (rather than letting it drop toward BabelDOC's technical minimum of 0.1, which is unreadable), reduce line-spacing before scale, and prefer expanding the bounding box into whitespace before shrinking font.
- **Do not assume** BabelDOC has a "global scale" or "two-stage" pass that keeps font sizes consistent across a whole document — this could not be confirmed in BabelDOC's public documentation (see 9.7). If Phase 2 work depends on it, verify against the current source first.
- This mode inherently **cannot fully guarantee** a single uniform font size across the document — it optimizes per-paragraph fit. Use it for documents where preserving exact positions (tables, multi-column, figures) matters more than perfect font uniformity.

**Flow Mode (recommended default for text-heavy documents — see 2.5):**
- Sidesteps the scale-to-fit problem entirely by not trying to fit translated text into the original bounding boxes. One fixed font size for the whole document body; pages extend as needed.
- This is the recommended path whenever the user prioritizes a clean, uniformly-typeset result and can accept the output being longer than the source (typical for contracts, manuals, reports that are mostly running text).

#### 2.5 Flow Mode Renderer (New — text-heavy document strategy)

**Goal:** produce output with a single consistent body font size and zero text overlap, for documents that are mostly running text (paragraphs, headings, lists) — at the cost of exact positional fidelity and, often, a longer page count.

**Architecture:**
- **Reuse unchanged:** BabelDOC's PDF Parsing → IR, Layout Analysis, and Translation stages. Do not modify these.
- **Replace:** the Typesetting + Rendering stage — but only for this mode, and only for text-role blocks (paragraph, heading, list item, running body text). Read the translated text and block role directly from BabelDOC's IR after the translation stage, discard the original absolute bounding box for these blocks, and hand them to a dedicated flow renderer.
- **Implemented renderer:** PyMuPDF (`vipdftranslate/render/flow_renderer.py`) — A4, Noto Sans Regular/Bold from the BabelDOC font cache, body 11pt justified, title 16pt bold, caption 9.5pt, hanging lists, recomputed page numbers. WeasyPrint was **not** chosen (Pango/Cairo is a poor fit for the Windows portable bundle).
- **DOCX:** `vipdftranslate/render/docx_exporter.py` writes `{stem}.vi.docx` from the same classified IR blocks (title / body / caption / atomic PNG). Requires `--export-docx` and `layout_mode=flow`.
- **Text cleanup:** `vipdftranslate/textnorm.clean_vi_text` (NFC, control chars → space) after every translator call and again in Flow/DOCX.
- **Non-text blocks:** meaningful source raster figures are discovered with
  PyMuPDF `get_image_info()` and inserted atomically without upscaling. Formula
  blocks use authoritative paragraph Unicode when every formula is safe ASCII;
  complex Unicode maths is clipped from the correct source page. Text-bearing
  table/atomic regions are reflowed instead of pasting source-language pixels.
- **Source mapping and reading order:** each filtered IL page uses its own
  `page_number` to find the original page. Proven layout order remains the guard
  for true multi-column pages; proven single-column pages use visual rows.
  Adjacent plain-text fragments split inside one word are merged, and narrow
  BabelDOC `fallback_line` table cells are linearized left-to-right per row.
- **Output:** for `mono`, this is a straightforward flowed document. For `dual` in Flow Mode, side-by-side single-page columns don't make sense once page geometry is no longer fixed — implement dual output as translated pages with the corresponding original pages interleaved or appended (reuse the "alternating pages" convention BabelDOC/pdf2zh already uses for dual output, rather than inventing a new format).
- **CLI:** `--layout-mode {strict,flow}`, default `strict` for v1 (safest default, matches original scope); document Flow Mode clearly as the recommended choice for text-heavy documents like contracts. Do not auto-switch modes silently — always require an explicit flag or a WebUI toggle, so behavior stays predictable.

**Scope check:** this is materially more engineering work than tuning existing parameters — closer to building a new rendering backend than a configuration change. Timebox a 2–3 day spike against 2–3 real contracts/manuals before committing the full Phase 2 estimate to it.

#### 2.6 Known Risks of Flow Mode
- **Internal page references break.** Phrases like "see clause X on page 5" will point to the wrong page once the document reflows and extends. Detect such phrases where feasible and flag them in a post-translation report; recommend users/authors reference clause or section numbers instead of page numbers where possible.
- **Table of contents and running page numbers must be recomputed**, not copied from the source — implement TOC/page-number generation as part of the flow renderer, not before it.
- **Internal PDF links and bookmarks** (if present in the source) need their target page re-mapped after reflow, or they will point to the wrong location.
- Communicate this trade-off clearly in the UI (see 4.2a) whenever Flow Mode is selected, so users pick it knowingly for documents where it's a fit. WebUI labels Flow as recommended for text-heavy files and only enables the Word (.docx) chip in Flow.

#### 2.3 Glossary Support (High Priority)
Implement proper glossary support because terminology consistency is critical for contracts and technical documents.

**Recommended glossary format (CSV):**
```csv
source,target,comment
"Force Majeure","Bất khả kháng",
"Liquidated Damages","Bồi thường thiệt hại ước tính trước",
"Intellectual Property","Sở hữu trí tuệ",
"Confidential Information","Thông tin bảo mật",
```

**Requirements:**
- User can pass a glossary file via CLI: `--glossary terms.csv`
- Glossary terms must take priority during translation.
- Support both exact match and case-insensitive matching.
- Log which terms from the glossary were applied.

#### 2.4 Better Prompts for LLM Backends
When using OpenAI-compatible / Ollama / DeepSeek etc., inject a strong system prompt:

```
You are a professional translator specializing in technical documents and legal contracts.
- Translate from {source} to Vietnamese.
- Maintain consistent terminology throughout the document.
- Do not translate proper nouns, numbers, units, or code.
- Prefer formal and precise language suitable for contracts and technical manuals.
- Use the provided glossary terms with highest priority.
```

---

### Phase 3 – Cleanup & Size Optimization (2–3 days)

1. Remove unnecessary translation services (keep only the most useful ones):
   - Keep: Google, DeepL, Bing, OpenAI-compatible, Ollama
   - Remove or disable rarely used services to reduce complexity.

2. Clean documentation:
   - Rewrite README.md completely (Vietnamese + short English section).
   - Remove multi-language documentation that is no longer relevant.

3. Update `pyproject.toml`:
   - Correct project name, description, keywords.
   - Keep only necessary dependencies.

4. Remove dead code related to other languages.

---

### Phase 4 – Interfaces & Packaging (3–4 days)

#### 4.1 CLI
Final expected CLI:
```bash
vipdftranslate input.pdf
vipdftranslate input.pdf --from zh
vipdftranslate input.pdf --service deepl
vipdftranslate input.pdf --glossary glossary.csv -o ./output
vipdftranslate input.pdf --layout-mode flow      # recommended for text-heavy contracts/manuals
vipdftranslate --gui
```

#### 4.2 WebUI (Gradio)
- Keep it simple and clean.
- Source language: dropdown (English / Chinese)
- Target language: fixed “Vietnamese”
- Upload PDF + optional glossary file
- Show progress
- Download mono + dual results
- Follow the UI/UX Design System in section 4.2a for visual styling (Gradio `Blocks` custom theme + `elem_classes`/custom CSS injection); if Gradio's theming system cannot achieve the target look with reasonable effort, fall back to a minimal custom frontend (e.g. FastAPI + static HTML/JS) calling the same backend functions — do not spend more than 1 extra day fighting Gradio's theme limits before making this call.

#### 4.2a UI/UX Design System

**Design concept:** the interface is built around a single recurring motif — the **"seam"**, a vertical divider that echoes the fold between the two columns of a bilingual (dual) PDF. It appears in the upload dropzone (left = source language, right = Vietnamese output), in the results view (original vs. translated side-by-side), and in the glossary table (source | target columns). The one deliberate accent color — a red "stamp" (`ĐÃ DỊCH` / "translated") — appears only once, on the completed-result card, referencing the red certification stamp (dấu đỏ) used on official Vietnamese documents. This keeps the interface calm and legible everywhere else, which matters for a tool aimed at legal/technical professionals.

A working static HTML/CSS/JS mockup of this design (4 screens: Upload, Processing, Result, Glossary) is included as `design/vipdftranslate_ui_mockup.html` — open it in any browser to preview and click between screens. Use it as the visual reference when building the Gradio (or fallback custom) frontend; exact pixel fidelity is not required, but the color tokens, typography, and layout structure below should carry over.

**Color tokens:**
| Token | Hex | Usage |
|---|---|---|
| `--ink` | `#1A2440` | Primary text, headers, primary buttons |
| `--ink-soft` | `#5B6472` | Secondary/muted text |
| `--paper` | `#EEF1EF` | Page background |
| `--paper-raised` | `#FFFFFF` | Cards, panels |
| `--line` | `#D9DED9` | Hairline borders/dividers |
| `--jade` | `#2B6459` | Success states, progress, links, selected chips |
| `--seal` | `#B33A2E` | Reserved exclusively for the "translated" stamp — do not use elsewhere |

**Typography:**
- Display/headings: **Space Grotesk** (600–700 weight)
- Body/UI text: **Be Vietnam Pro** (400–700 weight) — chosen specifically because it renders Vietnamese diacritics cleanly and is a Vietnamese-designed typeface
- Data/mono (file names, percentages, page counts, term codes): **IBM Plex Mono**

**Core screens (in priority order for implementation):**
1. **Upload** — split dropzone (source language left / "Tiếng Việt" locked right), source-language chips (English/Chinese), translation-service chips, optional glossary upload, output-format toggle (mono/dual), estimated page count + time before running.
2. **Processing** — 4-step pipeline list (Layout analysis → Text extraction → Translation → PDF rebuild), each step showing done/active/pending state, overall progress bar, live stats (pages processed, glossary terms applied, tables preserved), cancel button.
3. **Result** — before/after panel pair with the "stamp" on completion, two distinct download cards (mono / dual) with file size, a note on how many glossary terms were applied.
4. **Glossary** — ledger-style table (source | target | note | tag), search, add-term, CSV import.

**Interaction & accessibility floor (must hold regardless of final framework):**
- Responsive down to a single-column mobile layout (dropzone, config panel, and result panels stack vertically below ~760px).
- Visible keyboard focus states on all interactive elements.
- No motion beyond simple fades/slides between screens; respect `prefers-reduced-motion`.
- Error and empty states are written in the interface's own voice (state what happened and how to fix it), provided in Vietnamese with English as secondary where feasible, per the error-message guideline in section 7.

#### 4.3 Docker
Create a production-ready Dockerfile:
- Based on official Python image or the original project’s Docker setup
- Expose port 7860
- Support volume for input/output
- Environment variables for API keys

---

### Phase 5 – Testing & Quality Assurance (3–5 days)

**Mandatory Test Cases:**

| Document Type              | What to Check                                      | Priority |
|---------------------------|----------------------------------------------------|----------|
| English Contract          | Terminology consistency, tables, clauses           | Critical |
| Technical Manual (EN)     | Multi-column, tables, headers, terminology         | Critical |
| Chinese Technical Doc    | ZH → VI quality + layout                           | High     |
| Mixed layout documents    | Headers, footers, side notes                       | High     |
| Long documents            | Cross-page consistency                             | Medium   |
| Text-heavy contract (`--layout-mode flow`) | Single consistent font size, zero overlap, TOC/page numbers recomputed correctly | Critical |

**Acceptance Criteria (Must Pass):**
1. Only EN/ZH → VI is accepted.
2. Layout of technical documents and contracts remains highly readable and close to original in Strict Mode.
3. Same term is translated consistently when glossary is provided.
4. Both mono and dual PDFs are generated correctly, in both Strict and Flow modes.
5. CLI and WebUI work without crashing on normal documents.
6. Docker image starts and runs successfully.
7. In Flow Mode, output uses one consistent body font size throughout the document with no overlapping text; any TOC/running page numbers present are recomputed for the new page count, not copied from source.

---

## 5. Recommended Final Project Structure

```
ViPDFTranslate/
├── vipdftranslate/                 # Main Python package
│   ├── __init__.py
│   ├── cli.py
│   ├── gui.py
│   ├── high_level.py
│   ├── config/
│   ├── translator/
│   ├── textnorm.py                 # NFC + control-char cleanup
│   ├── render/
│   │   ├── flow_renderer.py        # PyMuPDF flow PDF (see 2.5)
│   │   └── docx_exporter.py        # Word export from Flow IR
│   └── web/
│       └── index.html              # FastAPI WebUI
│   └── ...
├── assets/                         # Fonts / models (if vendored)
├── design/
│   └── vipdftranslate_ui_mockup.html  # Static UI/UX reference mockup (see section 4.2a)
├── tests/
│   ├── test_language_restriction.py
│   ├── test_glossary.py
│   └── sample_pdfs/
├── docs/
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
├── README.md
├── PROJECT_SPEC.md                 # This file
├── LICENSE
└── .gitignore
```

---

## 6. Implementation Priority Order

1. **Phase 0 + Phase 1** → Get a working restricted version as fast as possible.
2. **Phase 2 (Glossary + Vietnamese optimization)** → This is the main value of the tool.
3. **Testing with real contracts and technical documents**.
4. **Phase 4 (WebUI + Docker)**.
5. **Phase 3 (Cleanup)** and final polish.

---

## 7. Important Guidelines for Any AI Implementing This

- **Do not rewrite BabelDOC**. Treat it as a black-box engine for Parsing, Layout Analysis, and Translation. Only modify the frontend layer (PDFMathTranslate-next). **Scoped exception:** in `--layout-mode=flow` (2.5), the typesetting/rendering stage for text-role blocks is replaced by a separate flow renderer built on top of BabelDOC's parsed IR — this does not require modifying BabelDOC itself, only consuming its IR output differently after translation.
- Always prefer **layout fidelity** and **terminology consistency** over translation speed.
- Make language restriction extremely strict.
- Glossary support is not optional — it is a core feature for the target use case (contracts & technical docs).
- Keep the tool simple. Resist the urge to add too many features in the first version.
- Write clear error messages in both Vietnamese and English when possible.
- Document every major change in the commit messages and in `PROJECT_SPEC.md`.

---

## 8. Success Definition

The project is considered successfully implemented when:

1. A user can run:
   ```bash
   vipdftranslate contract.pdf --glossary legal_terms.csv
   ```
2. The output PDF keeps almost the same layout as the original.
3. Legal/technical terms are translated consistently.
4. The tool only works for English/Chinese → Vietnamese.
5. Both CLI and a simple WebUI are available.
6. A Docker image can be built and run easily.
7. For text-heavy documents run with `--layout-mode flow`, output has one consistent body font size throughout with no text overlap, even where this makes the output longer than the source.

---

## 9. Additional Requirements (Gaps to Cover Before/During Implementation)

These were not fully specified in v1.0 of this plan. They do not block starting Phase 0–1, but must be designed before Phase 4–5 are considered complete.

### 9.1 Error Handling & Edge Cases
- Password-protected PDFs → detect and show a clear error asking the user to remove the password first (do not attempt to crack it).
- Scanned PDFs with no text layer → detect via text-extraction check and fail early with a message explaining OCR is out of scope for v1, rather than producing a garbled output.
- Oversized files (define a limit, e.g. 50MB / 300 pages) → reject with a clear message before starting the pipeline, not mid-run.
- Corrupted/malformed PDFs → catch parse failures and surface the underlying reason where possible.
- All error messages follow the Vietnamese/English guideline in section 7 and are written in the interface's voice (what happened, what to do next) per the UI/UX design system in 4.2a.

### 9.2 API Key & Credential Management
- Never hardcode or log API keys (Google/DeepL/OpenAI/etc.).
- CLI/Docker: read from environment variables (already partly covered in 4.3) or a local `.env` file excluded via `.gitignore`.
- WebUI: if keys are entered through the interface rather than pre-configured server-side, they must not be persisted to disk in plaintext by default, and the field should be a masked input.
- Document this explicitly in `PROJECT_SPEC.md` and `README.md` so no contributor accidentally commits a key.

### 9.3 Cost Estimation for Paid Services
- Before running translation with a paid backend (DeepL, OpenAI-compatible), show an estimated cost or at least estimated character/token count, based on extracted page/word count, so the user can decide before committing.
- Free/local backends (Google, Ollama) can skip this but should still show estimated time.

### 9.4 Dependency Version Pinning
- Pin exact versions (or tight ranges) of `PDFMathTranslate-next` and `BabelDOC` in `pyproject.toml` rather than tracking `main`/`latest`.
- Document the upstream commit/tag ViPDFTranslate is forked from, and re-evaluate upstream updates deliberately (manual review) rather than auto-pulling, since upstream is under active development and breaking changes are likely.
- Current validated PDF pair: `babeldoc==0.6.4` and
  `pymupdf>=1.26.7,<1.27.0`. Roll back both together to the recorded baseline
  (`babeldoc==0.5.24`, PyMuPDF 1.25.2) rather than mixing incompatible APIs.

### 9.5 Batch Translation UX
- Referenced in the roadmap but not detailed in Phase 1–4 above. Minimum spec: CLI accepts multiple file paths or a directory (`vipdftranslate ./contracts/ --glossary terms.csv`); WebUI accepts multi-file upload and processes sequentially, showing per-file status in a list (reuse the pipeline step UI from 4.2a, one row per file).

### 9.6 Test Sample PDFs
- `tests/sample_pdfs/` referenced in section 5 needs to be populated with real (or realistic, license-clean) examples: at least one English contract, one English technical manual, one Chinese technical document, one long/multi-column mixed-layout document, and one text-heavy document for Flow Mode testing, per the test matrix in Phase 5. Source these from public-domain or self-authored sample documents — never commit real client/contract data.

### 9.7 Verify BabelDOC Capabilities Before Planning Around Them
- BabelDOC's public documentation (Implementation Details → Typesetting) describes a 3-step per-paragraph algorithm (reflow → reduce line-spacing → reduce scale → expand bounding box) and explicitly lists **"No global page information consideration, inconsistent text sizes"** as a current limitation. A "two-stage typesetting" or "global scale" feature that would keep font sizes consistent across a whole document could **not** be confirmed from public docs at the time of writing.
- Before allocating Phase 2 effort to any such feature, check the current BabelDOC source directly (`babeldoc/format/pdf/document_il/midend/typesetting*.py` or equivalent in the installed version) or ask in BabelDOC's GitHub Issues. If it doesn't exist, don't build Strict Mode work around it — Flow Mode (2.5) is the recommended path for documents where font consistency matters, precisely because it doesn't depend on this unverified capability.

### 9.8 Provider, Native Save, and Portable Release Contract

- Keep `google` as credential-free Google Translate web; never show it a fake
  model selector. `gemini` is a separate REST adapter requiring an API key and
  explicit model. Model listing is paginated and filtered for
  `generateContent`; a probe sends only a tiny request when the user asks.
- Credentials stay in masked/session fields and request headers, never URL,
  logs, or `localStorage`. Translation-cache identity includes provider, model,
  temperature and prompt-affecting settings.
- Windows picker uses PowerShell `-NoProfile -STA` and reports selected,
  cancelled, unavailable, invalid-response, process-failure, or timeout. It
  does not open Tk after a Windows cancel/failure. Save copies only the outputs
  requested by the user and never removes the job's source result after error.
- `scripts/build_portable.ps1 -Force` must remove the previous bundle, install
  the current checkout with the validated PDF pair, warm offline layout/font
  assets, remove PEP 610 `direct_url.json`, and write only bundle-relative
  launchers. The root `ViPDFTranslate.exe` resolves its own directory and runs
  the embedded Python; no Python/package installation or machine-specific PATH
  is required on another Windows 10/11 x64 PC.
- `--add-formula-placehold-hint` remains experimental and OFF by default. The
  synthetic formula/table fixture produced a blank Strict page when it was
  enabled, so it is not part of the safe release profile.

---

**End of Implementation Plan**

This document should be sufficient for any competent AI coding agent to implement ViPDFTranslate completely.
