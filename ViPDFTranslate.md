# ViPDFTranslate

**Open-source PDF Translation Tool specialized for English → Vietnamese & Chinese → Vietnamese**

> Giữ nguyên layout gốc gần như 100% (chế độ Strict) — hoặc ưu tiên font chữ đồng nhất, không đè chữ cho tài liệu nhiều văn bản (chế độ Flow). Xem mục 4a.

---

## 1. Giới thiệu

**ViPDFTranslate** là công cụ dịch tài liệu PDF dạng text (có text layer) từ **English** và **Chinese** sang **Vietnamese**, với mục tiêu bảo toàn tối đa cấu trúc và giao diện gốc của tài liệu.

Khác với các công cụ đa ngôn ngữ chung, ViPDFTranslate chỉ tập trung vào **2 cặp ngôn ngữ** chính:
- EN → VI
- ZH → VI

Nhờ đó tool nhẹ hơn, dễ bảo trì, và được tối ưu riêng cho đặc thù tiếng Việt (dấu, độ dài câu, font).

### Mục tiêu chính
- Giữ nguyên vị trí text, bảng, công thức toán, hình ảnh, cột, header/footer (chế độ **Strict**)
- Với tài liệu chủ yếu là văn bản (hợp đồng, tài liệu kỹ thuật dạng chữ): tuỳ chọn chế độ **Flow** — cỡ chữ đồng nhất toàn tài liệu, không đè chữ, chấp nhận file dài hơn bản gốc
- Hỗ trợ xuất file **mono** (chỉ tiếng Việt), **dual** (song ngữ) và **Word (.docx)** ở chế độ Flow
- Chạy được offline (với model local) hoặc online (Google / DeepL / LLM)
- Hỗ trợ Gemini API riêng với model bắt buộc, liệt kê model và probe kết nối từ WebUI
- Dễ dùng: CLI + WebUI + Docker

---

## 2. Tính năng chính

| Tính năng                    | Mô tả                                                                 | Trạng thái dự kiến |
|-----------------------------|-----------------------------------------------------------------------|--------------------|
| Giữ layout                  | Sử dụng DocLayout-YOLO + PyMuPDF                                     | Core               |
| Dịch EN → VI                | Hỗ trợ tốt                                                            | Core               |
| Dịch ZH → VI                | Hỗ trợ tốt                                                            | Core               |
| Xuất Mono PDF               | Chỉ chứa dung tiếng Việt                                               | Core               |
| Xuất Dual PDF               | Song ngữ (gốc + dịch)                                                 | Core               |
| Giữ công thức toán          | Không dịch công thức                                                  | Core               |
| Giữ bảng & hình ảnh         | Giữ nguyên vị trí và nội dung                                         | Core               |
| Glossary                    | Từ điển thuật ngữ CSV (Gemini / OpenAI-compatible / Ollama)            | Core               |
| Translation Cache           | Cache kết quả dịch để tránh dịch lại                                  | Core               |
| Text Expansion Handling    | Strict: scale-to-fit BabelDOC. Flow: cỡ chữ cố định + justify         | Core               |
| **Flow Mode**                | PyMuPDF flow renderer — Noto Sans, justify, list hanging, số trang tính lại | Core               |
| **Xuất Word (.docx)**        | Từ IR Flow (`--export-docx` / chip Word trên WebUI). Cần `--layout-mode flow` | Core               |
| Chuẩn hoá chữ Việt          | NFC + bỏ ký tự điều khiển (`textnorm.clean_vi_text`)                 | Core               |
| Tùy chọn bảo toàn PDF        | Graphics/path + đường kẻ bảng bật mặc định; form/curve và formula offset giữ nguyên | Core               |
| Native picker & Save         | Windows PowerShell STA; lưu toàn bộ hoặc subset, kiểm tra tên/đuôi file | Core               |
| WebUI                       | FastAPI + HTML/JS theo Design System ở mục 4                         | Core               |
| Docker                      | Image `vipdftranslate --gui`                                          | Core               |
| Windows Portable            | Root `ViPDFTranslate.exe` + embedded Python/assets; copy/unzip là chạy | Core               |
| Batch Translation           | Dịch nhiều file cùng lúc                                              | Phase 3            |
| Partial Page Translation    | Dịch theo trang (`-p 1-5`)                                            | Core               |
| Ước tính chi phí trước khi dịch | Hiện số trang/ký tự và chi phí ước tính với backend trả phí       | Phase 3            |

---

## 3. Kiến trúc kỹ thuật

```
PDF Input
   │
   ▼
┌─────────────────────────────┐
│  1. Layout Detection        │  ← DocLayout-YOLO (ONNX)
│     (text / formula / table │
│      / figure / caption...) │
└─────────────────────────────┘
   │
   ▼
┌─────────────────────────────┐
│  2. Text Extraction         │  ← PyMuPDF + pdfminer.six
│     + Bounding Boxes        │
└─────────────────────────────┘
   │
   ▼
┌─────────────────────────────┐
│  3. Translation Engine      │
│     - Google (default)      │
│     - DeepL                 │
│     - Gemini REST API       │
│     - OpenAI-compatible     │
│     - Ollama (local)        │
└─────────────────────────────┘
   │
   ▼
┌─────────────────────────────┐
│  4. Typesetting/Render      │  ← rẽ nhánh theo --layout-mode
│     (Strict hoặc Flow)      │     xem mục 4a
└─────────────────────────────┘
   │
   ▼
PDF Output (mono / dual)
   +  optional .docx (Flow only)
```

Bước 4 rẽ thành hai đường:
- **Strict** (BabelDOC gốc): Adaptive Typesetting + Font Embedding, giữ đúng vị trí, có thể giảm cỡ chữ khi tiếng Việt dài ra.
- **Flow** (renderer riêng của ViPDFTranslate, PyMuPDF): dùng lại IR đã dịch từ BabelDOC, dàn trang lại — cỡ chữ cố định, căn đều, danh sách treo, tự xuống dòng/sang trang. Có thể xuất thêm `.docx`. Xem mục 4a.

### Công nghệ chính đề xuất

- **Layout Analysis**: DocLayout-YOLO (ONNX)
- **PDF Processing**: PyMuPDF `>=1.26.7,<1.27.0`, pdfminer.six
- **PDF engine**: BabelDOC `0.6.4`; graphic/path, table-line, form/curve and
  formula-preservation settings are forwarded explicitly.
- **Translation Backends**: Google Translate web, DeepL, Bing, Gemini REST,
  OpenAI-compatible, Ollama
- **Gemini adapter**: REST `generateContent`, explicit model, API key in
  `x-goog-api-key` header; `/api/models` filters models by that capability and
  `/api/test-connection` sends a small probe.
- **Flow Renderer** (chế độ Flow): PyMuPDF (`vipdftranslate/render/flow_renderer.py`) — Noto Sans từ cache BabelDOC, A4, body 11pt justify, title 16pt, caption 9.5pt. WeasyPrint không dùng (tránh phụ thuộc Pango/Cairo trên portable Windows).
- **DOCX**: `python-docx` từ cùng IR với Flow (`vipdftranslate/render/docx_exporter.py`)
- **Frontend (WebUI)**: FastAPI + HTML/JS (`vipdftranslate/web/index.html`) theo Design System ở mục 4
- **Packaging**: Docker + Windows portable
- **Base reference**: PDFMathTranslate + BabelDOC (IR approach)

---

## 4a. Chế độ trình bày: Strict vs Flow

Đây là lựa chọn cốt lõi cho vấn đề "cỡ chữ + đè chữ" khi tiếng Việt dài hơn bản gốc 20–40%.

### Strict Mode (mặc định, giữ hành vi gốc của BabelDOC)
- Giữ đúng vị trí text/bảng/hình như bản gốc.
- Khi bản dịch dài hơn, BabelDOC tự giảm cỡ chữ + line-spacing theo từng đoạn — có thể dẫn tới chữ to nhỏ không đều giữa các đoạn, hoặc đè chữ ở trường hợp xấu.
- Phù hợp nhất cho tài liệu nhiều bảng biểu, nhiều cột, hình ảnh dày đặc — nơi giữ đúng vị trí quan trọng hơn cỡ chữ đồng nhất.

### Flow Mode (khuyến nghị cho tài liệu chủ yếu là văn bản)
- Dùng lại phần Phân tích bố cục + Dịch (IR) của BabelDOC, nhưng **thay tầng dàn trang** bằng renderer PyMuPDF riêng.
- Toàn bộ nội dung dạng văn bản (đoạn văn, tiêu đề, danh sách) dùng **một cỡ chữ cố định** cho cả tài liệu (body 11pt Noto Sans, căn đều; title 16pt đậm; caption 9.5pt) — đoạn dài tự tràn xuống dòng, hết trang tự sang trang mới. Không scale, không đè chữ.
- Danh sách `1.` / `-` được treo indent. Chuỗi dịch được NFC-normalize, ký tự điều khiển thành khoảng trắng.
- Mapping block dùng số trang cục bộ của input; figure raster được phát hiện từ
  `get_image_info()` của PyMuPDF để không mất hình khi parser IR không cung cấp
  figure list. Bảng/hình và công thức phức tạp được chèn dạng ảnh cắt atomic;
  công thức ASCII đơn giản có thể giữ inline dưới dạng text từ paragraph gốc.
  Thứ tự đọc giữ layout provenance cho nhiều cột thật; trang một cột dùng
  visual row, ghép fragment bị parser cắt trong một từ và tuyến tính hoá ô bảng
  hẹp trái→phải (không giữ toàn bộ toạ độ x/y gốc).
- **Xuất Word:** `--export-docx` hoặc chip Word trên WebUI (chỉ khi Flow). File `.vi.docx` là bản chảy, dễ sửa — không giữ toạ độ PDF gốc.
- **Đánh đổi:** file PDF có thể dài hơn bản gốc — đây là đánh đổi được chấp nhận cho tài liệu chủ yếu là text.
- Bản dual ở Flow Mode nối các trang gốc rồi bản dịch flowed (không phải 2 cột trên cùng 1 trang như Strict), vì kích thước trang không còn cố định.

`--add-formula-placehold-hint` là cờ BabelDOC thử nghiệm, mặc định **OFF**.
QA với fixture tổng hợp hiện cho thấy bật cờ này có thể tạo trang trắng, vì vậy
không dùng nó trong đường chạy an toàn; chỉ bật khi người dùng chấp nhận thử
nghiệm trên tài liệu của mình.

### Rủi ro cần lưu ý (đặc biệt với hợp đồng)
- Câu tham chiếu số trang nội bộ ("xem điều khoản tại trang 5") có thể **sai** sau khi file dài ra — nên khuyến khích dùng số điều khoản/mục thay vì số trang.
- Mục lục và số trang ở header/footer phải được **tính lại**, không copy từ bản gốc.
- Link/bookmark nội bộ trong PDF gốc (nếu có) cần trỏ lại đúng trang mới.

### Cách chọn
- CLI: `--layout-mode strict` (mặc định) hoặc `--layout-mode flow`. Thêm `--export-docx` khi muốn Word (bắt buộc Flow).
- WebUI: chip Flow được gắn nhãn khuyến nghị cho tài liệu chữ; Word tắt khi đang Strict.
- Không tự động chuyển chế độ ngầm — luôn để người dùng chọn rõ ràng qua flag hoặc toggle trên WebUI, để hành vi dễ đoán.

---

## 4b. Chọn đường dẫn và lưu kết quả trên Windows

- Nút chọn file/thư mục gọi `/api/pick-path`. Trên Windows, backend mở hộp
  thoại native bằng PowerShell `-NoProfile -STA`; kết quả phân biệt rõ
  **selected**, **cancelled**, và các lỗi có mã như unavailable, picker failure,
  invalid response hoặc timeout. Bấm Cancel là một kết quả hợp lệ, không phải
  lỗi; không dùng Tk fallback trên Windows.
- `/api/jobs/{id}/save` nhận thư mục đích và map tùy chọn theo source/variant.
  Không gửi map thì lưu các output có sẵn; gửi map tường minh thì chỉ lưu
  subset được chọn. Backend kiểm tra thư mục tồn tại, đuôi `.pdf`/`.docx`, ký tự
  cấm và tên dành riêng của Windows. Tên trùng tự đổi tên nếu không chọn
  `overwrite`; file kết quả trong job vẫn được giữ nguyên.
- Các nút picker/save có trạng thái busy, chống gửi lặp và thông báo lỗi có thể
  đọc bằng trình đọc màn hình. Đường dẫn đã chọn chỉ được nhớ cho tiện dụng;
  API key vẫn là trường mật khẩu và không được lưu trong `localStorage`.

---

## 4. Thiết kế giao diện (UI/UX)

### 4.1 Ý tưởng thiết kế

Giao diện xoay quanh một hình ảnh xuyên suốt: **"đường nối" (seam)** — đường phân cách dọc mô phỏng nếp gấp giữa hai cột của một file PDF song ngữ (dual). Motif này lặp lại ở:
- Màn **Tải lên**: ô thả file chia đôi trái (ngôn ngữ gốc) / phải (Tiếng Việt)
- Màn **Kết quả**: bản gốc và bản dịch đặt cạnh nhau để so sánh
- Màn **Thuật ngữ**: bảng hai cột nguồn | đích kiểu sổ cái

Điểm nhấn màu sắc duy nhất là **con dấu đỏ "ĐÃ DỊCH"** xuất hiện khi dịch xong — gợi liên tưởng đến con dấu mộc trên văn bản hành chính/hợp đồng Việt Nam, rất phù hợp với người dùng mục tiêu (luật sư, kỹ sư, biên dịch viên). Vì chỉ dùng màu đỏ ở đúng một chỗ, phần còn lại của giao diện giữ được sự điềm tĩnh, dễ đọc — quan trọng với công cụ phục vụ tài liệu pháp lý/kỹ thuật.

Một bản mockup HTML/CSS/JS tĩnh (4 màn hình, bấm chuyển được) đi kèm dự án tại `design/vipdftranslate_ui_mockup.html` — dùng làm tài liệu tham chiếu khi dựng giao diện thật.

### 4.2 Bảng màu (design tokens)

| Token | Mã màu | Dùng cho |
|---|---|---|
| `--ink` | `#1A2440` | Chữ chính, tiêu đề, nút chính |
| `--ink-soft` | `#5B6472` | Chữ phụ |
| `--paper` | `#EEF1EF` | Nền trang |
| `--paper-raised` | `#FFFFFF` | Thẻ, panel |
| `--line` | `#D9DED9` | Đường kẻ mảnh |
| `--jade` | `#2B6459` | Trạng thái thành công, tiến trình, chip đang chọn |
| `--seal` | `#B33A2E` | **Chỉ** dùng cho con dấu "ĐÃ DỊCH" |

### 4.3 Typography

- Tiêu đề: **Space Grotesk** (600–700)
- Nội dung/giao diện: **Be Vietnam Pro** (400–700) — font thiết kế riêng cho tiếng Việt, hiển thị dấu rất sạch
- Số liệu/tên file: **IBM Plex Mono**

### 4.4 Các màn hình chính

1. **Tải lên** — ô thả file chia đôi, chip chọn ngôn ngữ nguồn (English/Chinese), chip chọn dịch vụ dịch, tải glossary tuỳ chọn, chọn định dạng xuất (mono/dual), tùy chọn Strict/Flow và bảo toàn graphics/đường kẻ bảng, ước tính số trang + thời gian trước khi chạy.
2. **Đang xử lý** — danh sách 4 bước (Phân tích bố cục → Trích xuất văn bản → Dịch → Dựng lại PDF), mỗi bước có trạng thái xong/đang chạy/chờ, thanh tiến trình tổng, số liệu trực tiếp (trang đã xử lý, thuật ngữ đã áp dụng), nút huỷ.
3. **Kết quả** — so sánh bản gốc/bản dịch cạnh nhau kèm con dấu khi hoàn tất, các thẻ tải file (mono/dual/Word) hiện rõ dung lượng, lưu toàn bộ hoặc subset vào thư mục đã chọn, ghi chú số thuật ngữ đã áp dụng.
4. **Thuật ngữ** — bảng dạng sổ cái (nguồn | đích | ghi chú | nhãn), tìm kiếm, thêm thuật ngữ, nhập CSV.

### 4.5 Yêu cầu tối thiểu về trải nghiệm

- Responsive xuống một cột trên di động (dưới ~760px).
- Trạng thái focus bàn phím rõ ràng trên mọi phần tử tương tác.
- Chuyển động tối giản (chỉ fade/slide nhẹ), tôn trọng `prefers-reduced-motion`.
- Thông báo lỗi/trạng thái rỗng viết bằng giọng của giao diện (nói rõ chuyện gì xảy ra và cách khắc phục), ưu tiên tiếng Việt, có thể kèm tiếng Anh.
- Picker và Save phải hiện trạng thái đang xử lý, chống gửi lặp, và phân biệt
  cancel với lỗi. API key/provider secret dùng input mật khẩu và không được
  lưu trong `localStorage`.

---

## 5. Lộ trình phát triển (Roadmap)

### Phase 0 – Chuẩn bị (1–2 ngày)
- [ ] Fork PDFMathTranslate hoặc bắt đầu từ BabelDOC
- [ ] Đặt tên project: **ViPDFTranslate**
- [ ] Quyết định license (AGPL-3.0 hoặc MIT/Apache)
- [ ] Tạo repo GitHub + README cơ bản

### Phase 1 – Core MVP (7–12 ngày)
- [ ] Loại bỏ hỗ trợ tất cả ngôn ngữ khác ngoài EN/ZH → VI
- [ ] Hardcode target language = `vi`
- [ ] Giữ pipeline DocLayout-YOLO + PyMuPDF
- [ ] Hỗ trợ Google Translate làm backend mặc định
- [ ] Xuất được file mono + dual
- [ ] Xử lý các trường hợp lỗi cơ bản: PDF có mật khẩu, PDF scan không có text layer, file quá lớn (xem mục 8)
- [ ] Test với 10–15 file PDF thực tế (paper khoa học + tài liệu kỹ thuật)

### Phase 2 – Tối ưu tiếng Việt (7–10 ngày, do bổ sung Flow Mode)
- [ ] Tune tham số scale/line-spacing cho chế độ Strict (dự phòng, xem mục 4a)
- [x] Xây Flow Mode renderer (PyMuPDF — portable Windows, không WeasyPrint)
- [x] Số trang header/footer Flow tính lại; UI cảnh báo tham chiếu trang có thể sai
- [x] Font tiếng Việt Noto Sans Regular/Bold (cache BabelDOC) cho Flow
- [x] Glossary CSV (Gemini / OpenAI-compatible / Ollama)
- [x] Translation Cache
- [x] Prompt tiếng Việt khi dùng LLM (`_VIETNAMESE_PROMPT`)
- [x] Pin BabelDOC `0.6.4` và PyMuPDF `>=1.26.7,<1.27.0` trong `pyproject.toml`
- [x] Không phụ thuộc global/two-stage scale của BabelDOC — Flow thay typesetting
- [x] NFC + lọc control char; Flow justify + hanging list
- [x] Xuất Word `.docx` từ IR Flow (`--export-docx`)
- [x] Flow mapping theo trang cục bộ, figure từ `get_image_info()`, reading order ổn định và xử lý formula text/image
- [x] Tùy chọn bảo toàn graphics/path, đường kẻ bảng, form/curve và formula offset được chuyển tiếp tới BabelDOC
- [x] Formula placeholder hint thử nghiệm mặc định OFF; fixture tổng hợp đã ghi nhận giới hạn khi bật

### Phase 3 – UX & Deployment (3–5 ngày)
- [x] CLI: `vipdftranslate input.pdf`
- [x] WebUI FastAPI + HTML/JS theo Design System ở mục 4
- [x] Docker image (`Dockerfile` + `docker-compose.yml`)
- [x] Windows portable (`scripts/build_portable.ps1` → root `ViPDFTranslate.exe` + embedded Python/assets)
- [x] Native Windows picker PowerShell STA với selected/cancel/error/timeout
- [x] Save toàn bộ hoặc subset output, kiểm tra tên file/đuôi file và collision
- [x] Gemini direct REST adapter, model listing và connection probe; key không lưu localStorage
- [ ] Batch mode thư mục (partial pages `-p` đã có)
- [x] API key qua env / `.env`, không log plaintext
- [ ] Hiện ước tính chi phí trước khi chạy với backend trả phí (DeepL, OpenAI-compatible)

### Phase 4 – Polish & Release
- [ ] Test edge cases (multi-column, phức tạp bảng, footnote…)
- [ ] Chuẩn bị bộ file PDF mẫu thật cho `tests/sample_pdfs/` (hợp đồng, tài liệu kỹ thuật EN/ZH — không dùng dữ liệu khách hàng thật)
- [ ] Viết tài liệu tiếng Việt + tiếng Anh
- [ ] Publish lên GitHub + (tùy chọn) PyPI
- [ ] (Tùy chọn) Zotero plugin

---

## 6. Ước tính kích thước

| Thành phần                     | Kích thước ước tính      |
|--------------------------------|--------------------------|
| Full PDFMathTranslate hiện tại | 1.8 – 2.5 GB             |
| **ViPDFTranslate (slim)**      | **700 – 1100 MB**        |
| Model DocLayout-YOLO           | ~100–150 MB              |
| Font tiếng Việt                | ~50–120 MB               |

---

## 7. Cách sử dụng

### CLI
```bash
# Dịch cơ bản
vipdftranslate document.pdf

# Chỉ định trang
vipdftranslate document.pdf -p 1-10

# Dùng DeepL
vipdftranslate document.pdf -s deepl

# Gemini REST (điền key qua env và chọn model hợp lệ)
$env:VIPDFTRANSLATE_GEMINI_API_KEY = "<your-key>"
vipdftranslate document.pdf --service gemini --gemini-model "<model-id>"

# Chế độ Flow — font đồng nhất + Word
vipdftranslate document.pdf --layout-mode flow --export-docx

# Dịch cả thư mục (batch)
vipdftranslate ./contracts/ --glossary terms.csv

# Xuất thư mục riêng
vipdftranslate document.pdf -o ./output
```

### WebUI
```bash
vipdftranslate --gui --server-port 7870
# HTTPS mặc định; cert tự sinh. Portable: double-click ViPDFTranslate.exe
# hoặc chạy run-webui.cmd trong thư mục bundle
```

### Windows portable

Build bằng `scripts/build_portable.ps1`, sau đó copy nguyên thư mục
`dist/ViPDFTranslate-portable-win64` hoặc giải nén ZIP sang máy Windows x64.
Chạy `ViPDFTranslate.exe` để mở WebUI; các launcher đặt config/cache/jobs và
đường dẫn runtime tương đối theo thư mục bundle, nên không cần cài Python hay
thư viện ngoài.

### Docker
```bash
docker run -p 7860:7860 vipdftranslate
```

---

## 8. Ưu tiên phát triển

1. **Chất lượng layout** > tốc độ dịch (chọn Strict hay Flow tuỳ loại tài liệu — xem mục 4a)
2. **Font đồng nhất, không đè chữ** cho tài liệu dạng text — chấp nhận file dài hơn nếu cần
3. **Trải nghiệm tiếng Việt** tốt (font + expansion)
4. **Đơn giản & nhẹ** (chỉ 2 cặp ngôn ngữ)
5. **Dễ triển khai** (CLI + Docker + Portable)
6. **An toàn dữ liệu**: không log/lưu plaintext API key; không commit file PDF thật của khách hàng vào repo

---

## 9. Ghi chú

- Dự án này bắt đầu từ kinh nghiệm của **PDFMathTranslate** và **BabelDOC**;
  engine hiện tại là BabelDOC `0.6.4` cùng PyMuPDF `>=1.26.7,<1.27.0`.
- Ưu tiên fork và slim-down thay vì viết lại từ đầu để tiết kiệm thời gian.
- Sẽ tập trung mạnh vào tài liệu khoa học, kỹ thuật và báo cáo.
- Các trường hợp lỗi cần xử lý rõ trước khi release: PDF có mật khẩu, PDF scan không có text layer, file quá dung lượng cho phép, PDF hỏng/không đọc được.
- Formula placeholder hint là tính năng thử nghiệm và tắt mặc định; fixture
  tổng hợp cho thấy có thể tạo trang trắng khi bật, nên cần đánh giá riêng
  trước khi dùng trên tài liệu thật.

---

**Tác giả / Maintainer**: [Tên của anh]  
**License**: AGPL-3.0
**Trạng thái**: Đã triển khai core upgrade; tiếp tục pilot edge cases trước release

---

*File này là tài liệu gốc cho dự án ViPDFTranslate (Flow PyMuPDF, xuất Word,
chuẩn hoá chữ Việt, Gemini REST và Windows portable). Xem thêm
`ViPDFTranslate_Implementation_Plan.md` và `design/vipdftranslate_ui_mockup.html`.*
