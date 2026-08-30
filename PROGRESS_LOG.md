# ViPDFTranslate — Tiến trình triển khai

> Bản nháp ghi chú (working log). Cập nhật: 2026-08-28.

## Nâng cấp Save / Provider / PDF (XONG code + QA 2026-08-28)

Triển khai theo `PLAN_UPGRADE_SAVE_PROVIDER_PDF.md`, giữ nguyên mọi thay đổi có
sẵn trong worktree và không dùng reset/clean Git.

### Native picker và Save

- Windows picker vẫn dùng PowerShell `-NoProfile -STA`, nhưng kết quả đã được
  phân loại thành selected/cancelled/unavailable/process failure/invalid
  response/timeout. Cancel hoặc lỗi trên Windows không mở Tk lần hai.
- Dialog có owner/topmost/focus, JSON UTF-8; API giữ tương thích `path` và
  `cancelled` nhưng trả mã lỗi có cấu trúc thay vì giả lỗi thành cancel.
- Hai vị trí picker và Save trên WebUI có busy/disabled, chống bấm lặp,
  `aria-live`/`aria-busy`, giữ lựa chọn cũ sau cancel.
- Save phân biệt request không gửi map tên file với map/subset tường minh;
  kiểm tra đuôi `.pdf`/`.docx`, ký tự cấm, tên thiết bị Windows, collision và
  quyền ghi. Copy lỗi không xóa output gốc trong job.

### Provider

- Giữ `google` là Google Translate web không key/model. Adapter đã bỏ cắt ngầm
  ở 5.000 ký tự: chia đoạn an toàn, ghép đủ và kiểm tra placeholder; probe phải
  parse được nội dung, không chỉ nhận HTTP 200.
- Thêm `gemini` riêng qua REST `generateContent`, model do người dùng chọn và
  API key trong header. `/api/models` xử lý phân trang/lọc capability;
  connection probe gửi request nhỏ, retry hữu hạn và phân loại 401/403/404/429,
  quota, timeout. Cache có provider/model/temperature/prompt.
- UI không lưu API key vào `localStorage`; CLI hỗ trợ `--service gemini` cùng
  model/key/timeout. Test Gemini là mock vì phiên QA không có key/quota được
  phép; không tuyên bố đã smoke test API live.

### PDF engine, Strict và Flow

- Chốt `babeldoc==0.6.4`, `pymupdf>=1.26.7,<1.27.0`; chuyển tiếp các tùy chọn
  graphics/path, form/curve, đường kẻ bảng, formula offset/hint và font chính từ
  WebUI/API/PDFSettings xuống BabelDOC. Các boolean mặc định true dùng
  `BooleanOptionalAction`, nên flag dương không còn vô tình đảo thành false.
- Strict A/B/C trên trang nguồn 24 và 26 giữ đủ hàng/icon/vector/đường bảng.
  Lỗi mất separator ghi ở khảo sát cũ không tái hiện ngay cả trên baseline nên
  không gán sai công lao cho engine mới. Candidate C cố định: 314.896 byte,
  SHA256 `4E38F670286627998D75BFA6B3D584E2EED0A82F304740F13BC86527629FB26C`,
  31,08 giây, RAM đỉnh 1.998,91 MB.
- Flow dùng `il_page.page_number` để map đúng trang nguồn sau lọc trang; lấy
  raster figure từ `get_image_info()` khi IR 0.6 không có `pdf_figure`; không
  phóng clip nhỏ lên toàn trang; bỏ OCR noise/tiny fragments; giữ ASCII formula
  inline và clip toán Unicode phức tạp. Thứ tự đọc dùng provenance cho nhiều
  cột thật, visual row cho một cột, ghép fragment bị parser cắt trong một từ và
  sắp narrow `fallback_line` table cells trái→phải.
- QA Flow nguồn trang 19–24: 6 trang, hình theo trang 2/2/2/1/2/0, không dán
  khối tiếng Anh nguồn, thứ tự đọc/hình đúng; SHA256
  `011CDFC8DBFC6AA5664646E560D21AD46771DF2FE5F900592E5783DE2EBD885F`.
- Fixture tự tạo `formula-layout.pdf` (SHA256
  `0B2A2DEF43DF7737182F21FCFFDD678CFD6866218AF55E26CF520AF73B2086B8`):
  Strict safe giữ công thức/bảng; Flow cuối tuyến tính hóa đúng công thức ASCII,
  hàng bảng và câu dài trên một trang, SHA256
  `5B5DEAD89C75BEDE73914511CD64EB9CA0BD9D084A42E5EE922B0FA393078F65`.
  Google live bị chặn mạng trong lượt fixture nên chữ nguồn được giữ sau retry;
  đây là QA renderer, không phải bằng chứng chất lượng dịch live.
- `--add-formula-placehold-hint` là thử nghiệm và OFF mặc định: bật cờ trên
  fixture tổng hợp từng tạo trang Strict trắng, nên không thuộc profile an toàn.

### Verification

- `pytest tests/config tests/render tests/test_cache.py -q`: **185 passed**, một
  deprecation warning từ argparse group cũ.
- Ruff có mục tiêu (`E4,E7,E9,F,I`), `compileall`, cú pháp JavaScript thực trong
  `web/index.html` và cú pháp PowerShell build script đều đạt.

### Portable release cuối

- Clean build bằng `scripts/build_portable.ps1 -Force` sau khi sửa picker profile;
  bundle dùng Python 3.11.9, vipdftranslate 0.1.0, BabelDOC 0.6.4 và PyMuPDF 1.26.7.
- `dist/ViPDFTranslate-portable-win64/ViPDFTranslate.exe`: 5.120 byte,
  SHA256 `288C7B5FC3CCB223593F16A8BAC5A3D8029FDFE52DB0D588967095C0402F23E7`.
  `dist/ViPDFTranslate-portable-win64.zip`: 529.361.877 byte,
  SHA256 `648BA0E25FC929C06732564DC8F69600D4442AE8F0EE113502F56F0ECEEE9F2E2`.
- Đã chép bundle sang `tmp/relocation/Máy thử độc lập/ViPDFTranslate` và kiểm tra
  launcher/import bằng PATH tối thiểu, không cần system Python/Tk; cache/config/jobs
  nằm dưới `data/`, metadata `direct_url.json` bị loại khỏi artifact.
- Picker native đã được kiểm tra hồi quy với profile portable: child PowerShell nhận
  `USERPROFILE` thật để FolderBrowserDialog resolve Desktop/This PC; unit/API vẫn đạt
  cancel, selected, timeout và failure mapping. Live Gemini không chạy vì không có key/quota.

## Phase 0 + 1 + 2 — chữ Việt sạch + xuất Word (XONG 2026-08-23)

Theo báo cáo phương án (Flow cho chữ đều, engine/glossary cho chính tả, DOCX từ IR Flow):

### Phase 0 — vận hành (không đổi default Strict)
- WebUI: chip Flow gắn nhãn **khuyến nghị cho tài liệu chữ**; ghi chú Flow nhắc xuất Word chỉ có ở mode này.
- Inspect nhiều chữ (`pages>=8` và `chars/pages>=50`) → gợi chọn Flow trên cost-note.
- DeepL mô tả «chất lượng câu gần bản giao khách»; OpenAI «hỗ trợ glossary».
- Không tự chuyển `layout_mode` ngầm.

### Phase 1 — chuẩn hoá + polish Flow
- `vipdftranslate/textnorm.py`: `clean_vi_text` (NFC, Cc/Cf → space, gom khoảng trắng); `split_list_marker`.
- Gọi sau `BaseTranslator.translate` / `llm_translate` và trong Google translator + Flow renderer.
- Flow PDF: body 11pt **justify** (trừ dòng cuối), title 16pt đậm, caption 9.5pt; list `1.` / `-` hanging indent.
- Test: `tests/render/test_textnorm.py`. E2E `1.Windows OS.pdf` Flow: copy ra `Hướng dẫn sử dụng` (không còn U+0003).

### Phase 2 — xuất DOCX
- `vipdftranslate/render/docx_exporter.py` (`python-docx`): heading / body / caption / ảnh PNG từ cùng IR Flow.
- Config: `PDFSettings.export_docx` → CLI `--export-docx`. Bắt buộc `layout_mode=flow`; chỉ PDF tắt hết vẫn OK nếu bật Word.
- WebUI chip **Word (.docx)** (disabled khi Strict); `GET /api/jobs/{id}/download?variant=docx`; zip gồm PDF + docx.
- E2E trang 1–3 Flow+Google: download mono/dual/docx 200; file Word có tiêu đề + đoạn đánh số.

### Portable rebuild (2026-08-23)
- `scripts/build_portable.ps1 -Force`: runtime Python mới, `python-docx` + `textnorm` + `docx_exporter` trong bundle; self-check `docx-chip` / `clean_vi_text('A\\x03B')=='A B'`.
- Xoá bản thừa `scripts/dist/`. Zip bằng `tar.exe` (tránh Compress-Archive -Optimal treo).
- Chạy: `dist\ViPDFTranslate-portable-win64\run-webui.cmd` hoặc `vipdftranslate.cmd file.pdf --layout-mode flow --export-docx`.

## Flow Mode — `--layout-mode flow` (XONG code + test, 2026-08-21)

Theo plan v1.2 §2.5 (nội dung mới của `ViPDFTranslate_Implementation_Plan.md` v1.2 + `ViPDFTranslate.md` v1.1 mục 4a):

- **Config**: `TranslationSettings.layout_mode` (`strict`|`flow`, default `strict`) trong `config/model.py`; validate nghiêm ngặt (không tự chuyển mode ngầm). CLI flag `--layout-mode` sinh tự động từ model.
- **Renderer mới**: `vipdftranslate/render/flow_renderer.py`
  - `_parse_translated_il()`: chạy lại pipeline BabelDOC nguyên trạng tới ILTranslator (parse → scanned detect → layout → table → paragraph → styles/formulas → term extract → translate), KHÔNG chạy Typesetting/PDFCreater.
  - Sau dịch: `paragraph.unicode` = bản dịch, `layout_label` = vai trò khối (DocLayout-YOLO).
  - Phân loại: title/caption/text → flowable cỡ chữ cố định (title 16pt đậm, caption 9.5pt, body 11pt, leading 1.5); figure/table/formula (+mọi paragraph có composition dạng formula) → clip ảnh gốc 2x chèn atomic theo thứ tự đọc; header/footer/page_number/abandon → bỏ (số trang được tính lại bằng footer renderer).
  - Fallback chống mất nội dung: nếu TOÀN BỘ paragraph bị nhãn `abandon` (misclassify như sample_test.pdf) → promote thành text thay vì xuất file rỗng.
  - Font: Noto Sans Regular/Bold từ cache BabelDOC (`babeldoc/const.CACHE_FOLDER/fonts`, cache-first không cần mạng) → fallback font hệ thống (SegoeUI/Arial/DejaVu) → cuối cùng Helvetica.
  - Output mono `{stem}.vi.mono.pdf` A4, dual = trang gốc + bản dịch flowed nối sau (spec cho phép "interleaved or appended"). Watermark bỏ qua ở flow v1. Split strategy (max_pages_per_part) chưa hỗ trợ → warn và chạy 1 phần.
  - `do_translate_flow()` giữ nguyên giao thức event của babeldoc (`pm.translate_done/translate_error/on_finish`, cleanup_temp_files) nên CLI/WebUI/SSE dùng lại không đổi; `async_translate_flow()` mirror `async_translate`.
- **Route**: `high_level.py` chọn `async_translate_flow` khi `layout_mode=="flow"` (cả subprocess path lẫn debug path).
- **WebUI**: `/api/translate` nhận form `layout_mode`; `/api/meta` trả `layout_modes[]`; `web/index.html` thêm chip "Chế độ trình bày" (Strict/Flow) + ghi chú đánh đổi khi chọn Flow (file dài hơn, tham chiếu số trang có thể sai), hiển thị "· Flow" ở màn processing.
- **Verify**:
  - pytest: 95 passed (thêm `test_layout_mode_validation`, `tests/render/test_flow_renderer.py` — wrap text, phân loại khối, skip running elements; thêm assert layout_modes ở meta + reject mode lạ trên API).
  - CLI thật: `sample_test.pdf --service bing --layout-mode flow` → mono+dual; body đồng nhất 11pt NotoSans-Regular, footer số trang 9pt; strict mode regression OK; `--layout-mode compact` reject đúng.
  - WebUI E2E thật (TestClient): POST layout_mode=flow → job done, download mono 200, body uniform 11pt. Lưu ý script E2E phải có guard `if __name__ == "__main__"` (spawn re-import).
  - ruff sạch với các file mới/sửa (S607/B008 cũ trong http_api là pre-existing).

## Mục tiêu
Fork PDFMathTranslate-next + BabelDOC thành **ViPDFTranslate**: dịch PDF EN/ZH → VI, giữ layout, thêm glossary, CLI + WebUI + Docker.

## Thứ tự ưu tiên (theo plan §6)
Phase 0 + 1 → Phase 2 (glossary + tối ưu VI) → Testing → Phase 4 (WebUI + Docker) → Phase 3 (cleanup).

## Trạng thái

### Phase 0 — Rename fork (XONG)
- Clone `PDFMathTranslate/PDFMathTranslate-next` @ commit `3538a8195d8379fe3fb4a0117c88d15c5b7b5e89` (2026-04-08) tại `D:\Project\Translate PDF\ViPDFTranslate`.
- Đổi package `pdf2zh_next` → `vipdftranslate`; bulk replace `pdf2zh_next`→`vipdftranslate`, `PDF2ZH`→`VIPDFTRANSLATE`.
- `pyproject.toml`: name `vipdftranslate`, version `0.1.0`, scripts `vipdftranslate = "vipdftranslate.main:cli"`.
- `const.py`: `__version__="0.1.0"`, config dir `~/.config/vipdftranslate`.
- Tạo `PROJECT_SPEC.md`.

### Phase 1 — Giới hạn ngôn ngữ (XONG, đã test CLI)
- `config/model.py`: `ALLOWED_SOURCE_LANGS={en,zh,zh-cn,zh-tw,...}`, `ALLOWED_TARGET_LANGS={"vi"}`, `normalize_source_lang()`, `SOURCE_LANG_DISPLAY`, `TARGET_LANG_DISPLAY`, `_VIETNAMESE_PROMPT`.
- `lang_out` mặc định `"vi"`; validate nghiêm ngặt (chỉ en/zh → vi). Lỗi in sạch (SystemExit 1) trong `main.py`.
- `config/main.py`: alias CLI `--from`(lang_in), `--to`(lang_out), `--glossary`(glossaries), `-o`(output), `--service`; `SERVICE_ALIASES` = google/deepl/bing/openai/openai-compatible/ollama.
- `config/translate_engine_model.py`: `_DEFAULT_TRANSLATION_ENGINE = GoogleSettings` (assert `<=3` fields, đã sửa từ `==3`).
- `cli_env_model.py`: log fallback "using Google".
- **Đã test**: `--version`, `--from fr` (reject), `--to fr` (reject), `--service deepl` (chọn DeepLSettings → require key), `--from zh --service google --glossary t.csv -o ./out` (lang_in=en/zh, lang_out=vi, engine=Google, glossary đúng).
- **CẦN**: Phase 3 sẽ trim engine không dùng (bing/ollama giữ; xoá cái khác).

### Phase 2 — Glossary + prompt tiếng Việt (XONG, đã test)
- `translator/base_translator.py`: `prompt()` dùng `_VIETNAMESE_PROMPT` khi `lang_out=="vi"` (cho engine LLM chunk: openai/ollama...).
- Glossary: babeldoc `Glossary.from_csv` (format CSV **có header** `source,target,tgt_lng`, tgt_lng lọc theo lang_out). **Đã test**: 2 terms, entry `en` bị lọc đúng, `get_active_entries_for_text` trả đúng.
- Font tiếng Việt: babeldoc tự xử lý.

### Phase 4.2 — WebUI FastAPI (XONG code, đang test E2E)
- **Quyết định**: thay Gradio bằng FastAPI custom frontend (porting mockup `design/vipdftranslate_ui_mockup.html`). Gradle/i18n đã gỡ khỏi deps, xoá `gui.py`.
- `vipdftranslate/http_api.py`: FastAPI app
  - `GET /` → `web/index.html`
  - `GET /api/meta` → engines, version
  - `POST /api/translate` (multipart: files[], lang_in, service, pages, no_mono, no_dual, glossary, + creds) → tạo job, chạy `do_translate_async_stream` trong asyncio task, trả `{job_id, files}`
  - `GET /api/jobs/{id}/events` → SSE (sse-starlette)
  - `POST /api/jobs/{id}/cancel`
  - `GET /api/jobs/{id}/download?variant=mono|dual` → pdf / zip
- `vipdftranslate/web/index.html`: port design mockup (seam motif, stamp, tokens) + logic SSE/event → 4 bước pipeline, progress bar, result, glossary ledger.
- `main.py --gui` → `serve()` (uvicorn trong thread riêng, vì main là async).
- `config/model.py GUISettings`: thêm `server_host` (default 127.0.0.1).
- **Đã test**: WebUI lên port 7870, `/api/meta` OK, POST `/api/translate` tạo job `2b5e9b0e116e`, SSE stream chạy tới `overall_progress=100%` (Save PDF). Output sinh ra: `sample_test.vi.mono.pdf` (36525B), `sample_test.vi.dual.pdf` (37635B).

## Phase 4.2 — E2E WebUI ĐÃ QUA (2026-08-20)
**Root cause của bug "job kẹt"**: KHÔNG phải `_translate_in_subprocess` treo — pipeline chạy đủ 48 events (test trực tiếp `do_translate_async_stream` xác nhận `finish` về 0.3s sau Save PDF). Bug thật là **SSE `json.dumps` crash** trên `TranslateResult` (object không JSON-serializable) → stream chết âm thầm sau `progress_end` Save PDF. Tuy job vẫn chạy xong, `job.done=True` nhưng `job.results` rỗng vì `collect_results()` đoán sai tên file → download trả 409.
### Đã fix trong `http_api.py`
1. `_finish_event_safe()`: chuyển `translate_result` → dict JSON-safe (paths, total_seconds, peak_memory, character/token counts). `run_job` dùng hàm này trước khi put vào queue.
2. `run_job`: capture `mono`/`dual` path trực tiếp từ finish event (không đoán tên file) → `job.results[file.name]`.
3. `collect_results()` (fallback): sửa pattern đúng `{stem}.vi.mono.pdf` / `{stem}.vi.dual.pdf`.
### Kết quả E2E (job `a84c13b28580`)
- SSE đủ chuỗi: stage events → `finish` (JSON-safe) → `file_done` → `done`.
- `/download` (all) → zip 53127B chứa `sample_test-mono.pdf` (36525B) + `sample_test-dual.pdf` (37635B).
- `/download?variant=mono|dual` → 200, đúng size.
- Dịch ~24s (sau khi warm cache; lần đầu ~162s dùng để load model).
### Khác
- Venv `E:\...\ViPDFTranslate\.venv` bị hỏng: `pyvenv.cfg` trỏ `C:\Users\devio\...` (không tồn tại, user cũ) → sửa `home` → `C:\Users\Admin\AppData\Local\Programs\Python\Python311` (3.11.8). Venv `D:\Project\...` không còn tồn tại.
- `--gui --server-port 7870` mới đúng tên flag (không phải `--port`).

## BUG ĐANG XỬ LÝ (quan trọng)
~~**Job kẹt vĩnh viễn sau bước "Save PDF" (100%) — `job.done` không bao giờ True.**~~ → **ĐÃ FIX & TEST XONG, xem "Phase 4.2 — E2E WebUI ĐÃ QUA" phía trên.**
- Nguyên nhân thật: SSE `json.dumps` crash trên `TranslateResult` (finish event) + `collect_results()` đoán sai tên file. Không phải lỗi `_translate_in_subprocess` (pipeline vẫn chạy hết 48 events).

## Các lỗi đã fix
1. `main.py` IndentationError (dòng 88) do edit `__version__` — đã sửa.
2. `pyproject.toml` BOM + ký tự `→` hỏng → rewrite sạch, bỏ BOM.
3. BOM dính ở mọi file `.py` do bulk-replace PowerShell (UTF8 BOM) → strip BOM toàn bộ.
4. Thiếu dep `tomlkit` → thêm vào pyproject.
5. assert `==3` fields → `<=3` (GoogleSettings có 1 field).
6. Thiếu dep `python-multipart` (Form upload) → thêm vào pyproject.
7. event loop conflict: `uvicorn.run` không chạy được trong `asyncio.run(main())` → chạy uvicorn trong thread riêng.
8. SSE crash `Object of type TranslateResult is not JSON serializable` → `_finish_event_safe()` + capture results từ finish event.
9. `collect_results()` pattern sai `{stem}-mono.pdf` → `{stem}.vi.mono.pdf` / `.vi.dual.pdf`.
10. Venv `.venv` hỏng (pyvenv.cfg trỏ path user cũ `devio`) → sửa về `C:\Users\Admin\AppData\Local\Programs\Python\Python311`.
11. **Root cause thật của "job kẹt"**: `done` event gửi `job.results` chứa `WindowsPath` → `json.dumps` crash trong `event_gen` → frontend không bao giờ nhận `done` (job vẫn thành công, download vẫn OK). Thêm `_results_safe()` chuyển Path→str. Ngoài ra `_finish_event_safe()` bổ sung `auto_extracted_glossary_path` (Path, chỉ trigger khi glossary được extract).

## Môi trường
- Windows, Python 3.11.8 (hệ thống) tại `C:\Users\Admin\AppData\Local\Programs\Python\Python311`. Git 2.55.0 tại `C:\Program Files\Git\bin` (set `$env:Path` mỗi phiên bash).
- venv: `E:\Tuan Anh\Translate PDF\ViPDFTranslate\.venv` (đã `pip install -e .`, babeldoc 0.5.24) — đã sửa pyvenv.cfg.
- Chạy WebUI detached qua WMI (`Invoke-CimMethod Win32_Process Create`) để không bị tool kill cây process khi command timeout. Flag đúng: `python -m vipdftranslate.main --gui --server-port 7870`.

## Phase 3 — Cleanup engines (XONG 2026-08-20)
- **Giữ 6 engine**: OpenAI, Bing, Google, DeepL, Ollama, OpenAICompatible. **Xoá 18 engine**: SiliconFlow(Free), AliyunDashScope, DeepSeek, Xinference, AzureOpenAI, ModelScope, Zhipu, Tencent, Gemini, Azure, AnythingLLM, Dify, Grok, Groq, QwenMt, ClaudeCode, CLITranslator.
- `translate_engine_model.py`: xoá class settings + thu hẹp `TRANSLATION_ENGINE_SETTING_TYPE` (union). `model.py`: xoá block qps SiliconFlowFree.
- Xoá 11 file `translator/translator_impl/*.py` (giữ bing/deepl/google/ollama/openai) + `gui_translation.yaml` (Gradio i18n thừa).
- Regen exports `config/__init__.py` + `__init__.py` (bỏ 18 settings cũ).
- Cập nhật tests (`tests/config/test_model.py`: bỏ TestCLISettings, lang mặc định; `test_main.py`: term_deepseek → term_openaicompatible).
- **Verify**: `pytest tests` → 47 passed. CLI `--service deepseek` reject đúng, danh sách còn lại. `--service bing` dịch thật OK (ra mono+dual). WebUI sau trim: POST → download 200 (job `47251abe1683`).
- `.gitignore`: thêm `.doctemp/`, `data/`, `webui_server.log`, `.vipdftranslate-jobs/`. Xoá `.doctemp` rác runtime.
- Lưu ý: `OpenAICompatibleSettings` hoạt động qua `transform()` → OpenAISettings (model.py:337); term extraction chỉ còn OpenAI/Ollama/OpenAICompatible.

12. Path cứng trong app: `const.py` dùng `~/.config/vipdftranslate` (expanduser) và `cache.py` dùng `Path.home()/.cache` — không phải absolute-theo-máy nhưng không portable/chuẩn OS. Đã sửa: ưu tiên env `VIPDF_CONFIG_DIR` / `VIPDF_CACHE_DIR`, Windows fallback `%APPDATA%` / `%LOCALAPPDATA%`, POSIX fallback XDG. Launcher bundle set env → data tự chứa trong `.\data\`.
13. Trình duyệt HTTPS-First (Edge/Chrome) tự nâng `http://` → `https://` → server HTTP chết, màn hình trống. Ra mắt `--use-https` (cert tự sinh, `_ensure_self_signed_cert` với SAN 127.0.0.1/::1/localhost vào `VIPDF_CONFIG_DIR/certs`, cryptography dep). Sau đó **đảo mặc định**: WebUI luôn HTTPS (GUISettings.disable_https default False; flag `--disable-https` để quay lại HTTP). Bundle clean rebuild đã test HTTPS đầy đủ.

## Phân phối không Docker (XONG 2026-08-20)
- **`scripts/build_portable.ps1`** — build bundle Windows portable: embedded Python 3.11.9 (python.org, cache trong %TEMP%) + `._pth` bật site-packages + get-pip + `pip install --no-build-isolation .` (do embedded Python không hỗ trợ build isolation → cài hatchling trước). Idempotent: skip nếu package đã cài. Launchers: `run-webui.cmd`, `run-cli.cmd`, `vipdftranslate.cmd` (set `VIPDF_CONFIG_DIR`/`VIPDF_CACHE_DIR` = `%~dp0data\...`). Zip ra `dist\ViPDFTranslate-portable-win64.zip` (~530MB sau rebuild 2026-08-23).
- **Verify thật**: bundle chạy từ thư mục tạm ngoài repo (không phụ thuộc venv/repo): `--version` OK, dịch bing ra mono+dual (36639/37750B), WebUI port 7871: POST google → SSE đủ (stage_summary→progress_start→progress_update→progress_end→finish) → download 200/53125B.
- `.gitignore`: thêm `dist/`.

## File quan trọng
- `design/vipdftranslate_ui_mockup.html` — design system (tokens, stamp, seam).
- `ViPDFTranslate_Implementation_Plan.md`, `ViPDFTranslate.md` — spec/plan.
- `PROJECT_SPEC.md` — spec fork.
- `vipdftranslate/main.py` — entry CLI/--gui.
- `vipdftranslate/http_api.py` — WebUI FastAPI + SSE.
- `vipdftranslate/web/index.html` — frontend.
- `vipdftranslate/high_level.py` — pipeline (`do_translate_async_stream`, `_translate_in_subprocess`).
- `vipdftranslate/render/flow_renderer.py` — Flow PDF.
- `vipdftranslate/render/docx_exporter.py` — Word từ IR Flow.
- `vipdftranslate/textnorm.py` — NFC + control chars.
- `vipdftranslate/config/model.py` — language restriction + prompt.
- `vipdftranslate/config/main.py` — CLI alias.
- `vipdftranslate/config/translate_engine_model.py` — engine metadata.
- `vipdftranslate/utils/asynchronize/__init__.py` — vendored async callback.

## Còn lại (todo)
- [x] Flow Mode polish chữ Việt (NFC, justify, list) + xuất DOCX — 2026-08-23.
- [ ] Flow Mode: pilot thêm 2–3 tài liệu thật (hợp đồng/manual nhiều trang, có bảng) trước khi khuyến nghị mặc định cho text-heavy — theo plan §2.5 scope check.
- [ ] Flow Mode: xử lý TOC/link nội bộ (re-map sau reflow) + cảnh báo tham chiếu số trang trong report (plan §2.6).
- [ ] Cost estimation trước khi dịch với backend trả phí (DeepL/OpenAI-compatible) — plan §9.3.
- [ ] Batch CLI nhận thư mục (`vipdftranslate ./contracts/`) — plan §9.5.
- [ ] `tests/sample_pdfs/` chưa có bộ file mẫu thật (contract EN, manual EN, technical ZH, long multi-column, text-heavy cho flow) — plan §9.6.
- [x] Fix bug job kẹt sau Save PDF (Phase 4.2 E2E) — root cause: SSE json.dumps crash trên TranslateResult (`_finish_event_safe`) VÀ trên `done.results` chứa WindowsPath (`_results_safe`). Đã fix + test qua.
- [x] Sửa `collect_results()` nhận đúng tên output `*.vi.mono.pdf` / `*.vi.dual.pdf`.
- [x] Test dịch thật end-to-end WebUI (google service, SSE, finish, download mono/dual/zip) — job `a84c13b28580` OK.
- [x] Cancel API thật (POST /cancel) OK + glossary không hợp lệ (google) → HTTP 400 sớm.
- [x] Phase 4.3 Docker: `Dockerfile` (CMD `vipdftranslate --gui --server-host 0.0.0.0`, `RUN --version`), `docker-compose.yml` (7860:7860, volume ./data/output). Chưa build được — máy không có Docker.
- [x] Phase 3 cleanup phần engine: xoá 18 engine, giữ 6, tests 47 passed.
- [x] Frontend: nhận `done` → `renderResults`, hiện stamp, thêm chips stats (thời gian/ký tự/token/bộ nhớ) từ `finish.translate_result`; `lastFinish` reset khi dịch tài liệu mới. JS đã kiểm tra syntax (node --check).
- [x] Phase 5 tests: `tests/config/test_http_api_helpers.py` (5 test cho `_finish_event_safe` + `_results_safe`); E2E script `e2e_full.ps1` 15/15 PASS (meta, POST, SSE chain đủ file_start→event→finish→file_done→done, finish có translate_result JSON-safe, done.results, download zip/mono/dual, glossary 400, service lạ 400).
