# ViPDFTranslate

Fork Việt hóa của **PDFMathTranslate-next + BabelDOC** — dịch tài liệu PDF
(tiếng Anh, Trung Quốc...) sang **tiếng Việt**, giữ nguyên bố cục, công thức,
biểu đồ và watermark gốc.

## Tính năng

- Dịch PDF layout nguyên vẹn (4 bước: OCR → chia khối → dịch → ghép lại PDF)
- Hai chế độ trình bày: **Strict** (giữ đúng vị trí PDF gốc) và **Flow**
  (chữ Việt cùng cỡ, không đè, khuyến nghị cho hợp đồng / tài liệu chữ)
- Đầu ra: **mono** PDF (chỉ tiếng Việt), **dual** PDF (song ngữ),
  và **Word (.docx)** bản Việt khi chạy Flow (`--export-docx`)
- Giữ watermark bản quyền gốc trên bản dịch
- WebUI chạy tại chỗ (FastAPI + SSE), không cần mở port công cộng
- Các backend dịch: `google`, `bing`, `deepl`, `gemini`, `openai` (OpenAI-compatible)
  và `ollama`; trích xuất thuật ngữ qua các backend LLM tương ứng
- Glossary: bảng thuật ngữ CSV để ghim cách dịch cố định
- Hạn chế ngôn ngữ: để ngăn tài liệu ngoại ngữ khác lọt vào (đầu vào chỉ
  `en`/`zh***`, đầu ra chỉ `vi`)

## Cài đặt

```bash
pip install -e .
```

Yêu cầu: Python 3.10+ (đã test trên 3.11), [BabelDOC](https://github.com/babeldoc/babeldoc).

Bộ engine PDF được kiểm soát trong `pyproject.toml`: BabelDOC `0.6.4` và
PyMuPDF `>=1.26.7,<1.27.0`. Khi cài từ source, dùng đúng khoảng phiên bản này
để Strict và Flow có cùng hành vi.

## Chạy portable không cần Docker / không cần Python

Build 1 lần trên máy có internet (`scripts/build_portable.ps1`), lấy thư mục
`dist\ViPDFTranslate-portable-win64\` (hoặc file `dist\ViPDFTranslate-portable-win64.zip`)
**chép nguyên sang bất kỳ máy Windows x64 nào là chạy**, không cần cài Python hay Docker:

```
ViPDFTranslate.exe                 # double-click: mở WebUI; truyền flag CLI nếu cần
run-webui.cmd                       # double-click: chạy WebUI HTTPS rồi TỰ MỞ trình duyệt
run-cli.cmd input.pdf --service google
vipdftranslate.cmd file.pdf --layout-mode flow --export-docx
vipdftranslate.cmd --help
```

Bundle tự chứa: `ViPDFTranslate.exe`, trình thông dịch Python embedded,
dependencies, model và font cần cho việc dựng PDF. Cấu hình, jobs và cache luôn
nằm trong `.\data\` của bundle (env `VIPDF_CONFIG_DIR` /
`VIPDF_CACHE_DIR`); các launcher lấy thư mục của chính nó qua `%~dp0`, không
hard-code đường dẫn máy build và không ghi vào thư mục user. Chép nguyên thư
mục hoặc giải nén file ZIP sang máy Windows x64 khác rồi chạy là đủ; không cần
cài Python, thư viện, Docker hay runtime ứng dụng bổ sung.

Bản portable đã nghiệm thu ngày 28/08/2026: EXE SHA256
`288C7B5FC3CCB223593F16A8BAC5A3D8029FDFE52DB0D588967095C0402F23E7`, ZIP SHA256
`648BA0E25FC929C06732564DC8F69600D4442AE8F0EE113502F56F0ECEEE9F2E2`.

## Sử dụng CLI

```bash
# En→Vi mặc định (vipdftranslate --help xem đầy đủ)
vipdftranslate input.pdf --service google -o output_dir

# Flow — chữ Việt đều; xuất thêm Word
vipdftranslate input.pdf --layout-mode flow --export-docx --service google

# Dịch kèm glossary (OpenAI / Ollama)
vipdftranslate input.pdf --service openai --glossary terms.csv

# WebUI (local, HTTPS mặc định — cert tự sinh, lần đầu trình duyệt bấm "Tiếp tục")
vipdftranslate --gui --server-port 7870

# Chỉ dùng HTTP khi thật sự cần
vipdftranslate --gui --server-port 7870 --disable-https

# Gemini REST API (cần key và model do người dùng chọn; không ghi key vào localStorage)
$env:VIPDFTRANSLATE_GEMINI_API_KEY = "<your-key>"
vipdftranslate input.pdf --service gemini --gemini-model "<model-id>"
```

Output: `<tên>.vi.mono.pdf`, `<tên>.vi.dual.pdf`. Với `--layout-mode flow --export-docx` thêm `<tên>.vi.docx` (bản chảy, dễ sửa trong Word — không giữ toạ độ PDF gốc).

## WebUI API

| Endpoint | Mô tả |
|---|---|
| `POST /api/translate` | Tạo job dịch (multipart: files, lang_in, service, layout_mode, export_docx, glossary...) |
| `POST /api/models` | Liệt kê model Gemini theo trang, chỉ giữ model có `generateContent` |
| `POST /api/test-connection` | Probe kết nối provider; Gemini gửi một request `generateContent` nhỏ tới model đã chọn |
| `POST /api/pick-path` | Mở hộp thoại chọn file/thư mục native trên Windows |
| `GET /api/jobs/{id}/events` | SSE stream: `stage` → `progress_end` → `finish` (kèm `translate_result`) → `file_done` → `done` |
| `POST /api/jobs/{id}/cancel` | Hủy job |
| `GET /api/jobs/{id}/download?variant=mono\|dual\|docx` | Tải PDF hoặc Word (không có `variant` → zip tất cả) |
| `POST /api/jobs/{id}/save` | Chép toàn bộ hoặc subset output vào thư mục đích với tên tùy chọn |

Trên Windows, `/api/pick-path` chạy PowerShell `-NoProfile -STA` và trả rõ
`selected`, `cancelled` hoặc lỗi có mã (gồm `timeout`); người dùng bấm Cancel
không bị coi là lỗi. `/api/jobs/{id}/save` kiểm tra thư mục tồn tại, đuôi file,
tên file không hợp lệ/tên dành riêng của Windows; tên trùng được tự đổi tên nếu
không bật `overwrite`, còn `names` tường minh chỉ lưu các source/variant được
chọn. `google`/`deepl` không hỗ trợ glossary — API trả HTTP 400 sớm.

Gemini là backend riêng với Google Translate web: adapter gọi REST
`generateContent` trực tiếp, gửi API key trong header và yêu cầu model rõ ràng.
Ô API key là trường mật khẩu và chỉ dùng cho request hiện tại; không lưu key vào
`localStorage`.

Các tùy chọn bảo toàn PDF được giữ mặc định an toàn: xử lý graphics/path và
đường kẻ bảng bật; `--add-formula-placehold-hint` tắt mặc định vì còn thử
nghiệm; có thể chọn `--primary-font-family` cho bản dịch. Các cờ nâng cao khác
(`--skip-form-render`, `--skip-curve-render`, ngưỡng bảo vệ figure/table và
formula line) được chuyển tiếp tới BabelDOC 0.6.4.

Flow đã sửa mapping theo trang cục bộ của input, lấy figure raster từ
`get_image_info()`, giữ provenance cho nhiều cột thật, dùng visual row cho trang
một cột/ô bảng hẹp và ghép fragment bị parser cắt trong một từ. Công thức
ASCII/Unicode đi theo hai đường: công thức đơn giản
giữ dạng text, công thức phức tạp giữ clip ảnh nguồn. Cờ formula hint thử nghiệm
vẫn để **OFF**; fixture tổng hợp hiện ghi nhận lỗi trang trắng khi bật nên chưa
được xem là đường chạy an toàn.

## Phát triển

```bash
python -m pytest tests -q
```

Cấu trúc:

- `vipdftranslate/main.py` — entry CLI/`--gui`
- `vipdftranslate/http_api.py` — WebUI FastAPI + SSE
- `vipdftranslate/high_level.py` — pipeline `do_translate_async_stream`
- `vipdftranslate/render/flow_renderer.py` — Flow PDF (Noto Sans, justify, list)
- `vipdftranslate/render/docx_exporter.py` — xuất Word từ IR Flow
- `vipdftranslate/textnorm.py` — NFC + lọc ký tự điều khiển tiếng Việt
- `vipdftranslate/config/` — CLI parsing, alias engine, restriction ngôn ngữ
- `vipdftranslate/translator/translator_impl/` — 1 file mỗi engine
- `docs/`, `design/` — tài liệu upstream + mockup UI

## Docker

```bash
docker compose up --build   # http://localhost:7860
```

## Giấy phép

AGPL-3.0 (kế thừa từ [PDFMathTranslate](https://github.com/Byaidu/PDFMathTranslate)).
