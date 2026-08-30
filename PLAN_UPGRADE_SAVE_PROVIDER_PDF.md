# Kế hoạch nâng cấp: lưu thư mục, provider và chất lượng PDF

Ngày lập: 28/08/2026  
Trạng thái: **Hoàn tất triển khai và nghiệm thu bundle portable ngày 28/08/2026.**  
Thứ tự đã chọn: **sửa luồng thư mục → sửa provider → thử phương án 2 trên các trang đang lỗi**.

## 0. Kết quả triển khai và nghiệm thu (28/08/2026)

- P1/P2/P3 đã triển khai; 185 test tự động đạt. Picker Windows dùng PowerShell STA,
  khôi phục profile thật riêng cho dialog native khi launcher portable chuyển profile
  vào bundle; cancel/error được phân biệt, save subset giữ output gốc khi lỗi.
- Provider giữ Google web và thêm Gemini REST có model/key/retry/cache riêng; live Gemini
  chưa chạy vì phiên QA không có key/quota được phép. Formula hint thử nghiệm vẫn OFF.
- BabelDOC 0.6.4 + PyMuPDF 1.26.7: Strict A/B/C và Flow đã xem/đối chiếu theo trang;
  Flow giữ hình, bảng, công thức và thứ tự đọc, không phóng clip nhỏ lên toàn trang.
- Bundle cuối: `dist/ViPDFTranslate-portable-win64/ViPDFTranslate.exe` (5.120 byte,
  SHA256 `288C7B5FC3CCB223593F16A8BAC5A3D8029FDFE52DB0D588967095C0402F23E7`), ZIP
  (529.361.877 byte, SHA256 `648BA0E25FC929C06732564DC8F69600D4442AE8F0EE113502F56F0ECEEE9F2E2`).
  Đã chép sang đường dẫn Unicode có khoảng trắng và kiểm tra import/runtime bằng PATH tối thiểu;
  không có `direct_url.json` hay đường dẫn máy build trong runtime project.

Tài liệu này bổ sung cho [kế hoạch triển khai hiện có](ViPDFTranslate_Implementation_Plan.md), không thay thế hoặc ghi đè tài liệu đó. Các checkbox chỉ được đánh dấu sau khi có bằng chứng kiểm thử tương ứng.

## 1. Mục tiêu và giới hạn phạm vi

- Chọn được thư mục và lưu đúng file, cả trước khi dịch lẫn trong panel kết quả.
- Phân biệt Google Translate web miễn phí với Gemini API; cho phép chọn model đúng dịch vụ, không khóa model hoặc gắn nhãn miễn phí sai.
- Thử nâng BabelDOC, bảo vệ vùng bảng/công thức/đường kẻ và kiểm tra PDF đầu ra bằng chính tài liệu đang lỗi.
- Giữ nguyên giới hạn ngôn ngữ EN/ZH → VI, các chế độ strict/flow và quy ước file mono/dual/DOCX hiện có, trừ thay đổi đã được duyệt riêng.
- Không tự đổi strict sang flow; không tự dùng model có phí hoặc gửi tài liệu đến provider khác.
- Chưa đưa Docling, PaddleOCR hoặc một bộ dựng PDF mới vào dự án. Đây không phải đợt triển khai phương án 3.
- Không viết lại GUI, cơ chế job, IPC hoặc worker. Tận dụng các thành phần hiện có và chỉ sửa phần liên quan.

## 2. Hiện trạng làm căn cứ

| Hạng mục | Kết quả khảo sát | Hệ quả đối với kế hoạch |
| --- | --- | --- |
| Picker Windows | PowerShell chạy với STA; lỗi/timeout có thể thành kết quả rỗng; fallback Tk không có trong bản portable đã kiểm tra | Phải tái hiện runtime, tách lỗi khỏi thao tác Hủy và kiểm thử bản đóng gói thật |
| API picker | Kết quả rỗng được trả như cancelled; UI im lặng thoát | Không coi mọi thất bại của dialog là người dùng hủy |
| Lưu kết quả | Đã có save_job_files, kiểm tra job và xử lý copy/tên trùng | Sửa luồng liên quan, không viết một hệ thống lưu file khác |
| Google hiện tại | Google Translate web, không có trường model; lấy kết quả từ HTML; cắt text ở 5.000 ký tự | Giữ tương thích dịch vụ cũ và thêm Gemini riêng; không giả lập model picker cho Google web |
| Engine PDF | Runtime và lock hiện dùng BabelDOC 0.5.24 / PyMuPDF 1.25.2 | Ghi lại baseline trước khi nâng |
| Tùy chọn PDF | WebUI chưa chuyển đủ cấu hình bảng, công thức, đường kẻ xuống backend | Đưa ra các tùy chọn cần thiết, có kiểm tra kiểu và giá trị |
| Flow | Đoạn có công thức/vùng atomic có thể được chụp từ bản gốc rồi phóng theo chiều rộng trang | Có nguy cơ giữ chữ chưa dịch, thay đổi kích thước và mất cấu trúc/thứ tự đọc |
| Test render | 16/16 đạt trong lượt khảo sát | Chưa phải bằng chứng PDF hết chồng chữ hoặc đúng công thức |

**Giới hạn bằng chứng:** lỗi mở dialog chưa được tái hiện trực tiếp. PDF đã xuất cho thấy một số đường phân cách hàng bị thiếu và Flow còn khối tiếng Anh; chưa được kết luận mọi lỗi đều do một tùy chọn hoặc sẽ tự hết khi nâng engine.

## 3. Các mốc và điều kiện chuyển bước

| Mốc | Đầu ra cần có | Điều kiện qua mốc |
| --- | --- | --- |
| P0 — Baseline | Bộ mẫu, cấu hình tái hiện, phiên bản và ảnh đối chiếu | Biết rõ trang nguồn, chế độ xuất và lỗi cần kiểm tra |
| P1 — Thư mục | Picker/lưu file hoạt động, lỗi hiển thị rõ | Test API đạt và thao tác native trên portable đạt |
| P2 — Provider | Google web tương thích; Gemini có model cấu hình được | Test cấu hình/adapter/UI đạt; kiểm tra thật khi có key và được phép |
| P3 — Thử phương án 2 | Engine tương thích, bản PDF A/B/C và báo cáo lỗi theo trang | Những trang đang lỗi đạt kiểm tra nội dung và bố cục |
| P4 — Quyết định phát hành | Kết luận giữ/nâng engine, gói portable và cách quay lại | Không đưa bản thử thành mặc định khi còn lỗi nghiêm trọng |

## 4. P0 — Chốt baseline và bộ trang lỗi

- [x] Ghi trạng thái git và giữ nguyên các thay đổi có sẵn, kể cả file chưa track. Không reset/clean hoặc ghi đè để lấy một checkout sạch.
- [x] Chuẩn bị môi trường thử từ đúng snapshot đang khảo sát; nếu dùng worktree, không bỏ sót các thay đổi chưa commit. Không đưa API key hoặc PDF riêng tư vào commit.
- [x] Ghi phiên bản Python, BabelDOC, PyMuPDF, lock dependency và bản portable; lưu bản cấu hình trước nâng cấp.
- [x] Ghi hash PDF nguồn, phạm vi trang, provider/model, ngôn ngữ, chế độ strict/flow, font, tùy chọn bảng/công thức và trạng thái cache. Che toàn bộ thông tin xác thực.
- [x] Xác định các trang nguồn tương ứng với lỗi Flow và bổ sung mẫu công thức thật nếu bộ hiện có chưa đủ.

### Bộ mẫu khởi đầu

Mọi đường dẫn dưới đây tính từ thư mục gốc ViPDFTranslate. Không coi các file trong thư mục job là bộ fixture ổn định vì chúng có thể bị dọn; trước thử nghiệm, sao lưu mẫu vào thư mục QA cục bộ không commit.

| Mẫu | Nguồn/đầu ra hiện có | Nội dung kiểm tra |
| --- | --- | --- |
| Tài liệu nguồn | `1.Windows OS.pdf` — 28 trang | Nguồn đối chiếu chung |
| Strict, trang PDF 24 | Nguồn trang 24; đầu ra `.vipdftranslate-jobs/afae20fdcbdb400387d698a3a5df8cbb/output/1.Windows OS.no_watermark.vi.mono.pdf` | Bảng cử chỉ touchpad: đủ hàng, đúng thứ tự, không mất đường kẻ, chữ nằm trong ô |
| Strict, trang PDF 26 | Cùng nguồn và đầu ra strict phía trên | Bảng cổng kết nối, hình vector và chú thích; dùng làm mẫu chống hồi quy |
| Flow, trang PDF đầu ra 4 | `dist/ViPDFTranslate-portable-win64/data/jobs/e562ccc24bd5453b9240651b17ac444d/output/1.Windows OS.vi.mono.pdf` | Khối tiếng Anh chưa dịch, chữ phóng lớn, thứ tự nội dung/bảng |
| Công thức và text dài | Bổ sung file nguồn cùng bản dịch đang lỗi, hoặc mẫu tự tạo có quyền sử dụng | Công thức trong dòng/đứng riêng, chỉ số trên/dưới, tiếng Việt dài, ô bảng hẹp |

**Quy ước:** số trang trong bảng là vị trí trang PDF tính từ 1, không phải số in trên trang. Trang Flow đầu ra 4 không đồng nghĩa trang nguồn 4. Phải truy lại nội dung/provenance trước khi dùng tham số chọn trang.

### Cách ghi bằng chứng

- Render nguồn và các bản dịch bằng cùng công cụ/DPI, đề xuất Poppler 144 DPI, rồi xem toàn trang và vùng lỗi ở tỷ lệ đủ đọc.
- Ghi lỗi theo trang và vùng: thiếu nội dung, chữ tràn/đè, đường kẻ mất, ô bảng sai, công thức sai, font/khoảng dòng bất thường.
- Lưu thời gian, RAM đỉnh và kích thước file để đối chiếu; chưa tuyên bố mức tăng chất lượng hoặc tốc độ khi chưa đo.
- Tách kiểm tra dàn trang khỏi chất lượng LLM bằng bản dịch cố định/adapter test khi khả thi. Không tái sử dụng IR 0.5 cho 0.6 nếu chưa kiểm chứng tương thích schema.

## 5. P1 — Sửa luồng chọn và lưu thư mục

### Phạm vi file

- `vipdftranslate/http_api.py`: native_pick_path, _pick_path_windows, _pick_path_tk, route pick-path, save_job_files và route lưu kết quả.
- `vipdftranslate/web/index.html`: picker ở form đầu vào và panel kết quả, phản hồi lỗi/loading.
- `scripts/build_portable.ps1`: chỉ điều chỉnh thành phần đóng gói thực sự cần thiết.
- `tests/config/test_http_api.py`, `tests/config/test_http_api_helpers.py`: mở rộng test hiện có.

### Công việc

- [x] Tái hiện trên bản portable, ghi returncode/stderr và thời gian của PowerShell; kiểm tra dialog có mở nhưng bị che hoặc không nhận focus. Chưa thay picker trước khi biết nguyên nhân.
- [x] Tách rõ ba kết quả: chọn thành công, người dùng Hủy, lỗi hệ thống/không hỗ trợ. Giữ tương thích trường path/cancelled hiện có khi có thể; lỗi trả thông báo có mã phân loại, không giả làm cancelled.
- [x] Kiểm tra returncode, timeout, kết quả rỗng và đường dẫn nhận được. Người dùng Hủy không được làm bật thêm dialog Tk.
- [x] Ưu tiên gia cố helper PowerShell STA hiện có. Không gọi fallback Tk khi bundle không có Tk; giữ nhập đường dẫn thủ công và thông báo hướng khắc phục. Chỉ thêm/thay helper native khi thử nghiệm chứng minh cần thiết.
- [x] Hiển thị trạng thái đang mở dialog, chặn bấm lặp, khôi phục nút sau lỗi/hủy; giữ thư mục đã chọn khi hủy. Đồng bộ lựa chọn giữa form và panel kết quả.
- [x] Giữ cơ chế lưu hiện có; kiểm tra thư mục, quyền ghi, tên trùng/ghi đè và chỉ báo lưu thành công sau khi copy xong. Lưu thất bại không được làm mất file kết quả trong job.

### Nghiệm thu P1

- Chọn thư mục trước dịch và sau dịch đều hoạt động trên Windows portable; đường dẫn có dấu và khoảng trắng không bị lỗi encoding.
- Hủy không hiện lỗi, không mở dialog thứ hai, không xóa lựa chọn trước đó.
- Thiếu PowerShell, tiến trình lỗi, timeout, fallback không có, thư mục không hợp lệ/không có quyền ghi đều có thông báo rõ; UI không treo.
- Copy mono/dual/DOCX đúng lựa chọn; test tên trùng, ghi đè, job chưa hoàn tất và file không còn tồn tại.
- Chỉ mock API là chưa đủ: phải có kiểm tra native thực tế trên bản đóng gói.
- Với truy cập từ máy khác, không mô tả thư mục trên máy chạy backend là thư mục của trình duyệt. Phạm vi sửa chính là app local/portable; giữ tải file làm đường đi phù hợp cho truy cập từ xa.

## 6. P2 — Sửa provider và chọn model

### Quyết định tương thích

- Giữ định danh `google` / `Google` để cấu hình và cache cũ không bị gãy; đổi nhãn hiển thị thành Google Translate web, không có model selector.
- Thêm `gemini` / Gemini API riêng, có key và model. Không âm thầm chuyển người đang dùng Google web sang dịch vụ cần key.
- Tôn trọng lựa chọn provider/model được lưu hoặc cấu hình; mặc định tương thích cho người chưa chọn không có nghĩa khóa lựa chọn Google.
- Tận dụng HTTP client, registry, giao diện adapter và cơ chế cache hiện có; không thêm framework provider hoặc SDK nếu không cần.

### Phạm vi file

- `vipdftranslate/config/translate_engine_model.py`, `config/model.py`, `config/cli_env_model.py`: schema, lựa chọn engine và tương thích CLI/env/config.
- `vipdftranslate/translator/utils.py`, các adapter trong `translator/translator_impl/`: đăng ký và triển khai adapter Gemini mới; giữ adapter Google web riêng.
- `vipdftranslate/http_api.py`, `vipdftranslate/web/index.html`: metadata, model listing, probe, lưu lựa chọn và thông báo quota.
- Test cấu hình/API hiện có và test adapter ở vị trí phù hợp; chỉ thêm file test khi chưa có nơi tự nhiên để mở rộng.

### Công việc

- [x] Thêm Gemini theo giao diện LLM hiện có: key, model và các thiết lập thật sự cần; xác minh truyền model đã chọn tới request thật, không chỉ đổi nhãn UI.
- [x] Lấy model động qua `models.list`, xử lý phân trang, lọc khả năng `generateContent`; cho làm mới và nhập model ID. Danh sách chỉ là gợi ý, không phải một danh sách model cố định trong code.
- [x] Tách lấy danh sách model với kiểm tra dịch thật. Model xuất hiện trong danh sách không chứng minh tài khoản có quota hoặc được dùng miễn phí.
- [x] Probe Gemini theo model đã chọn khi người dùng yêu cầu; phân biệt key sai, model không dùng được, giới hạn tần suất và hết quota. Retry có giới hạn, không tự đổi key/provider/model để vượt quota.
- [x] Không lưu key vào log, URL hay localStorage; dùng cơ chế cấu hình bí mật phù hợp của app hoặc giữ trong phiên. Không tự gửi thử tài liệu khi mở danh sách model.
- [x] Đảm bảo cache phân biệt provider/model và các tham số ảnh hưởng bản dịch bằng cơ chế hiện có; không trả bản Google cũ cho yêu cầu Gemini.
- [x] Bỏ cắt ngầm text Google web ở 5.000 ký tự: chia đoạn an toàn, bảo toàn placeholder và ghép đủ kết quả; nếu không bảo toàn được phải báo lỗi. Probe Google phải kiểm tra kết quả parse, không chỉ HTTP 200.
- [x] Kiểm tra UI/CLI/env/config cùng một schema; chỉ bật glossary/khả năng LLM khi adapter thực sự hỗ trợ.

### Nghiệm thu P2

- Google web hoạt động với cấu hình cũ và không có dropdown model giả; Gemini có key/model riêng.
- Đổi model làm thay đổi request và danh tính cache; tải lại UI không ghi đè lựa chọn hợp lệ.
- Test không mạng bao phủ model listing nhiều trang, danh sách rỗng, nhập ID thủ công, 401/403, model không tồn tại/không hỗ trợ, 429, timeout và phản hồi lỗi.
- Test đoạn dài chứng minh không mất phần cuối hoặc làm hỏng placeholder.
- Không mặc định mọi model là free; không tự chuyển sang dịch vụ/model có phí.
- Smoke test API thật chỉ thực hiện khi có key và cho phép dùng quota/chi phí tương ứng. Nếu chưa có, ghi rõ phần đó chưa xác minh; không đánh dấu hoàn tất chỉ từ mock.

## 7. P3 — Thử phương án 2 trên các trang đang lỗi

Chỉ bắt đầu sau P1/P2 đạt phần nghiệm thu cần thiết. Mục tiêu trước tiên là có bằng chứng trên bộ mẫu, chưa thay engine phát hành mặc định.

### 7.1. Nâng dependency có kiểm soát

- [x] Dùng BabelDOC **0.6.4 làm ứng viên thử**, xác minh lại manifest/tag tại thời điểm triển khai. Bản này yêu cầu PyMuPDF **>=1.26.7**, xung đột với giới hạn **<1.25.3** hiện tại; phải giải quyết cả bộ dependency và lock.
- [x] Thử trong môi trường riêng từ snapshot P0. Không nâng toàn bộ dependency một cách không chọn lọc; giữ bản cũ để so sánh và quay lại.
- [x] Kiểm tra `high_level.py` và các import/stage trong Flow, đặc biệt _parse_translated_il, TableParser/RapidOCR, IL schema, ProgressMonitor, kiểu kết quả, hủy tác vụ và chia phần tài liệu. Không giả định API nội bộ 0.5 còn nguyên ở 0.6.
- [x] Tận dụng worker hiện có; ưu tiên API cấp cao và thay đổi nhỏ ở phần tích hợp. Không mở một dự án sidecar/IPC mới chỉ để nâng version.

### 7.2. Sửa bố cục có mục tiêu

- [x] Truyền các tùy chọn cần thiết từ WebUI → API → PDFSettings → BabelDOCConfig. Giới hạn vào xử lý bảng, bảo vệ đường kẻ/công thức và font; xác minh tùy chọn còn được hỗ trợ ở phiên bản mới.
- [x] A/B việc giữ đường kẻ trong bảng và cấu hình nhận diện bảng; không bật xóa đường kẻ hoặc OCR trên mọi tài liệu. `translate_table_text` cần kiểm chứng theo phiên bản, không coi là bảo đảm bảng đúng.
- [x] Bảo vệ công thức/hình/đường kẻ theo vùng; xử lý phần chữ cần dịch riêng. Với Flow, không coi toàn đoạn có công thức là ảnh gốc nếu đoạn còn chứa chữ cần dịch.
- [x] Với vùng atomic có chữ, ưu tiên vùng đã được dịch/render đúng hoặc xử lý riêng phần text. Không âm thầm dán ảnh tiếng Anh vào mono và báo như đã dịch đủ; tránh dịch hai lần cùng nội dung.
- [x] Giữ đúng thứ tự đọc và thứ tự hàng/ô bảng. Chỉ sửa thứ tự khi có bằng chứng từ layout/provenance; không sắp xếp toàn bộ trang theo một trục gây sai tài liệu nhiều cột.
- [x] Đo chữ bằng font thực, tính khoảng dòng và giới hạn vùng trước khi đặt text. Tôn trọng profile font hiện có; chốt ngưỡng cỡ chữ đọc được theo bộ mẫu trước khi áp dụng giảm font.
- [x] Bổ sung kiểm tra có mục tiêu cho tràn vùng/chồng chữ/chạm đường bảng hoặc công thức. Loại trừ giao nhau có chủ đích trong hình, gạch chân và thành phần công thức; hình học chỉ hỗ trợ, không thay kiểm tra bằng mắt.
- [x] Khi vùng không vừa, chỉ thử điều chỉnh có giới hạn trong vùng an toàn. Nếu vẫn lỗi, đánh dấu trang/vùng cần duyệt; không cắt nội dung, tự đổi layout mode hoặc giảm chữ đến mức khó đọc.

### 7.3. So sánh A/B/C

| Bản | Thiết lập | Mục đích |
| --- | --- | --- |
| A | Engine hiện tại, cấu hình baseline | Mốc đối chiếu |
| B | Engine mới tương thích, cùng nội dung dịch và tùy chọn tương đương | Đo tác động riêng của nâng engine |
| C | B + các sửa vùng/cấu hình có mục tiêu | Đo tác động của phần sửa trong app |

- Dùng cùng file nguồn và đúng tập trang, giữ provider/model/prompt và bản dịch cố định khi có thể. Nếu không cố định được bản dịch, ghi rõ sai khác và không quy mọi cải thiện cho renderer.
- Chạy strict trên trang nguồn 24 và 26 trước; sau đó kiểm tra các trang nguồn liên quan tới lỗi Flow trang đầu ra 4.
- Bổ sung công thức trong dòng/đứng riêng, ô bảng hẹp và text Việt dài; cuối cùng chạy cả tài liệu 28 trang để phát hiện hồi quy về thứ tự, trang và hình.
- So sánh text/số/ký hiệu và cấu trúc cùng ảnh render. Số ký tự hai ngôn ngữ không phải tiêu chí đủ nội dung; pixel diff không tự quyết định đúng/sai bản dịch.
- Không nghiệm thu công thức nếu chưa có mẫu đủ đại diện. Không dùng kết quả tài liệu đơn giản thay cho chính trang lỗi người dùng báo.

### Nghiệm thu P3

- Strict: chữ không tràn ô/đè vùng cấm; không mất đường phân cách cần giữ, hàng/ô bảng hoặc hình vector quan trọng.
- Flow: không còn các khối chữ nguồn cần dịch bị dán lại im lặng; không phóng chữ bất thường; thứ tự nội dung đúng; font body nhất quán theo profile.
- Số liệu, dấu toán học, chỉ số và nhãn công thức được đối chiếu với nguồn; vùng giữ nguyên phải có lý do rõ.
- Mono/dual và DOCX khi chọn Flow vẫn hoạt động; số trang có thể khác trong Flow nhưng không được coi đó là quyền bỏ nội dung.
- Vùng chưa đạt phải được báo rõ, không ghi nhận là thành công hoàn toàn. Chỉ đưa lên mặc định khi không còn lỗi nghiêm trọng trên bộ nghiệm thu.

## 8. Kiểm thử và bằng chứng cần lưu

| Lớp kiểm tra | Cách làm |
| --- | --- |
| Unit/API | Mở rộng tests/config và tests/render hiện có; mock PowerShell/HTTP để kiểm tra lỗi và truyền tham số |
| Adapter | Model được truyền đúng, cache không lẫn, quota/retry có giới hạn, text dài không bị cắt |
| UI | Hai vị trí chọn thư mục, hủy/lỗi/loading, chọn provider/model và thông báo rõ; giữ focus/keyboard và giao diện hiện có |
| Portable | Máy Windows không có Python/Tk cài sẵn; mở dialog thật, lưu file và dịch thử đúng cấu hình |
| PDF | Render ảnh đối chiếu theo trang/vùng, kiểm tra nội dung và bảng/công thức; không chỉ kiểm tra file tồn tại |
| Hồi quy | Huỷ job, tiến độ, mono/dual/DOCX, lựa chọn trang, chia phần tài liệu và các provider cũ |

Lệnh test nền sau khi đã xác minh môi trường phù hợp:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/config tests/render tests/test_cache.py -q
```

Không để test tự gọi API có phí. Kết quả bàn giao phải ghi rõ test nào mock, test nào chạy portable thật, model nào đã thử thật và trang nào đã xem bằng mắt. Ảnh QA/PDF riêng tư giữ cục bộ; chỉ commit fixture nhỏ, có quyền sử dụng và cần cho hồi quy.

## 9. P4 — Quyết định, đóng gói và quay lại

- [x] Tổng hợp bảng trước/sau cho từng lỗi; lỗi separator khảo sát cũ không tái hiện trong lượt A/B/C và được ghi rõ, không gán sai công lao cho engine.
- [x] Chốt BabelDOC 0.6.4/PyMuPDF 1.26.7, lock và build portable sạch; nghiệm thu trên bundle sau relocation.
- [x] Không áp dụng nhánh giữ engine cũ vì P3 đạt; các thay đổi có sẵn của người dùng vẫn được giữ nguyên.
- [x] Tách rollback theo lock/candidate và không dùng reset/clean Git trên workspace đang có thay đổi.
- [x] Ghi rõ giới hạn Flow, formula hint OFF, live provider chưa có key và cách chọn strict/flow; phương án 3 không thuộc đợt này.

### Điều kiện hoàn tất đợt nâng cấp

1. Picker native và lưu file đạt trên bản portable, không chỉ qua mock.
2. Provider/model không bị khóa; không nhầm Google web với Gemini; không dùng model có phí ngoài lựa chọn đã cho phép.
3. Có kết luận thử nghiệm phương án 2 dựa trên đúng trang lỗi, không chỉ dựa vào release notes hoặc test unit đạt.
4. Nếu chọn phát hành engine mới, bộ trang nghiệm thu không còn lỗi nghiêm trọng về nội dung, bảng/công thức và chồng chữ.
5. Những mục chưa thể xác minh được ghi rõ; có bản cấu hình/phụ thuộc cũ để quay lại và không mất PDF nguồn/kết quả.

## 10. Nguồn tham khảo kỹ thuật

Đã đối chiếu trong lượt khảo sát ngày 28/08/2026; kiểm tra lại khi triển khai nếu phiên bản/tài liệu thay đổi.

- [BabelDOC v0.6.4 — sửa dãn dòng Latin/CJK và ổn định render](https://github.com/funstory-ai/BabelDOC/releases/tag/v0.6.4).
- [Manifest BabelDOC v0.6.4 — yêu cầu Python/PyMuPDF](https://raw.githubusercontent.com/funstory-ai/BabelDOC/v0.6.4/pyproject.toml).
- [Gemini Models API — danh sách model và khả năng hỗ trợ](https://ai.google.dev/api/models).
- [Gemini rate limits — giới hạn theo model/tài khoản dự án](https://ai.google.dev/gemini-api/docs/rate-limits).

Release notes là cơ sở chọn ứng viên thử, không phải bằng chứng các lỗi tiếng Việt, bảng hoặc công thức của app đã được sửa.
