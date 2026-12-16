# Phân Tích Edge Cases & Báo Cáo Kiểm Toán Mã Nguồn (Code Audit)

> **Mục đích tài liệu:** Tài liệu này tổng hợp các tình huống biên (edge cases) và lỗi tiềm ẩn có thể xảy ra khi vận hành hệ thống **CrossMap POC** trong thực tế, đồng thời báo cáo kết quả kiểm toán (audit) toàn bộ cấu trúc thư mục, chất lượng mã nguồn, tính tách bạch kiến trúc và các kết quả kiểm thử thực tế sau khi hoàn thiện code.

---

## Phần 1: Các Trường Hợp Biên (Edge Cases) Có Thể Xảy Ra

### 1. Tầng Thu Thập Danh Mục Camera (`src/services/camera_ingestor/fetcher.py`)

| STT | Tình huống / Edge Case | Nguyên nhân & Ảnh hưởng | Trạng thái xử lý hiện tại & Hướng mở rộng |
| :--- | :--- | :--- | :--- |
| 1 | **WAF F5 BIG-IP treo hoặc chặn request HTTP thuần** | Cổng `giaothong.hochiminhcity.gov.vn` thả timeout (`ReadTimeout`) nếu thiếu `User-Agent` giống trình duyệt hoặc thiếu cookie phiên (`TS01e7700a`, `ASP.NET_SessionId`, `.VDMS`). | `_build_portal_client` gửi `GET /` với header trình duyệt chuẩn trước khi `POST`; nếu thất bại hoặc bị `401/403`, tự động gọi fallback `fetch_cookies_with_playwright`. |
| 2 | **Phản hồi AjaxPro không phải JSON hợp lệ** | Server trả về biểu thức JS `new Ajax.Web.DataTable(columns, rows)`, `new Date(...)` và `\/Date(ms)\/`, kèm cột dạng mảng `["Title", "System.Object"]`. Gọi `json.loads()` trực tiếp sẽ lỗi. | Hàm `parse_ajaxpro_payload` chuyển `DataTable` thành cấu trúc dict theo từng hàng và quy đổi ngày sang ISO-8601 (`+07:00`). |
| 3 | **Sai lệch hoặc thiếu trường metadata từ server nguồn** | Trường quận trên hệ thống gốc viết sai chính tả thành `Disctrict`; nhiều camera có `SnapshotUrl = null`, `Disctrict = null`, hoặc `VideoStreaming = 1` (kiểu số nguyên thay vì URL). | Chuẩn hóa `Disctrict` sang `district`; chỉ nhận `VideoUrl` khi bắt đầu bằng `http://`/`https://`; tự dựng URL snapshot dự phòng theo `CamId`. Lưu ý: nếu lọc `--district` qua truy vấn server, camera bị `Disctrict = null` sẽ không xuất hiện. |
| 4 | **Sự cố chứng chỉ SSL trên hạ tầng cổng giao thông** | Một số môi trường mạng hoặc proxy doanh nghiệp có thể gặp lỗi xác thực SSL với tên miền `.gov.vn`. | Hỗ trợ biến môi trường `CROSSMAP_SSL_VERIFY=false` trong `_build_portal_client` khi cần thiết mà không phải sửa code. |

### 2. Tầng Tải Ảnh Snapshot & Lưu Trữ `raw/`

| STT | Tình huống / Edge Case | Nguyên nhân & Ảnh hưởng | Trạng thái xử lý hiện tại & Hướng mở rộng |
| :--- | :--- | :--- | :--- |
| 5 | **Endpoint `:8007` trả ảnh giả `"IMAGE NOT AVAILABLE"` hoặc rỗng** | Thực tế cho thấy `http://...:8007` ngắt kết nối (`Empty reply`), còn `https://...:8007` hay trả ảnh PNG `12,842 bytes` báo lỗi dù header ghi `image/jpeg`. | Ưu tiên tuyệt đối `https://camera.thongtingiaothong.vn/api/snapshot/{cam_id}`, loại trừ `CameraHandler.ashx`, đồng thời dùng `validate_jpeg_bytes` kiểm tra magic bytes `\xff\xd8\xff`, `Image.verify()`, dung lượng `>= 5000 bytes`, độ phân giải `>= 160x120`. |
| 6 | **Một số camera offline tạm thời hoặc trả HTML lỗi HTTP 200** | Nếu tải thẳng và lưu đĩa không kiểm tra, ảnh lỗi sẽ làm hỏng bước YOLO hoặc tạo dữ liệu rác. | `validate_jpeg_bytes` chặn payload bắt đầu bằng `<`, `{`, `[`. `capture_cameras_batch` thử tối đa `max(limit * 2, limit)` camera để đủ số lượng yêu cầu và ghi lỗi chi tiết vào `failures` thay vì dừng cả batch. |
| 7 | **Chạy nhiều batch trong cùng 1 giây** | Tên thư mục batch dùng định dạng `YYYY-MM-DD_HH-MM-SS`. Nếu 2 luồng chạy đồng thời trong cùng giây sẽ dùng chung thư mục batch. | Chấp nhận được ở mức POC tuần tự; khi nâng cấp đa luồng cần thêm hậu tố millisecond hoặc short UUID vào `batch_id`. |

### 3. Tầng Nhận Diện AI YOLO (`src/services/yolo_detector/detector.py`)

| STT | Tình huống / Edge Case | Nguyên nhân & Ảnh hưởng | Trạng thái xử lý hiện tại & Hướng mở rộng |
| :--- | :--- | :--- | :--- |
| 8 | **Camera đặt cao, ảnh nén `512x288`, ban đêm / chói đèn xe** | Người đi xe máy ban đêm có thể bị YOLO nhận thành `motorcycle` mà bỏ sót nhãn `person` (hoặc ngược lại), dẫn đến `person_count` thấp hơn thực tế. | POC đếm cả `person_count` lẫn `traffic_participant_count` (người + xe máy/ô tô/xe buýt/xe tải/xe đạp) với ngưỡng `conf=0.25`. Giai đoạn sau có thể fine-tune model trên tập ảnh camera TP.HCM hoặc dùng model lớn hơn (`yolo11s.pt`). |
| 9 | **Chưa có file trọng số `yolo11n.pt` khi chạy offline hoặc mới khởi tạo container** | Lần chạy đầu `ultralytics` tự tải `yolo11n.pt` (5.4MB) vào thư mục hiện hành. Nếu môi trường không có Internet sẽ lỗi tải model. | Khi đóng gói production nên COPY sẵn file `.pt` vào Docker image hoặc chỉ định đường dẫn qua `CROSSMAP_YOLO_MODEL`. |
| 10 | **Nhiều request gọi suy luận YOLO đồng thời** | Tải model nhiều lần gây tốn RAM/VRAM hoặc race condition. | Dùng `_MODEL_LOCK = threading.Lock()` kết hợp `_MODEL_CACHE` theo tên model. Khi chuyển sang realtime cần hàng đợi inference chuyên biệt hoặc tách GPU worker. |

### 4. Tầng Điều Phối, Biến Đổi Tọa Độ & Giao Diện Bản Đồ (`src/orchestration/`, `src/app/`)

| STT | Tình huống / Edge Case | Nguyên nhân & Ảnh hưởng | Trạng thái xử lý hiện tại & Hướng mở rộng |
| :--- | :--- | :--- | :--- |
| 11 | **Tọa độ sai lệch `(0, 0)` hoặc ngoài TP.HCM** | Dữ liệu WKT lỗi từ nguồn có thể đẩy marker ra ngoài bản đồ hoặc ra biển. | `validate_hcmc_coordinates` kiểm tra biên TP.HCM (`lat: 10.30..11.20`, `lng: 106.30..107.10`) trước khi đưa lên bản đồ. |
| 12 | **Biến đổi từ tọa độ pixel ảnh sang tọa độ địa lý mặt đường** | POC quy vị trí các `person` về tọa độ lắp đặt camera (`camera_centroid`). Với camera `PTZ=true` có thể xoay góc, một ma trận homography cố định sẽ bị sai lệch nếu camera đổi hướng. | `CameraPerspectiveTransform` đã thiết kế sẵn giao diện nhận `homography_registry` `3x3` cho từng `camera_id`, tách biệt khỏi code thu thập và hiển thị để nâng cấp dần từng camera cố định. |
| 13 | **Chạy chế độ container tách rời nhưng khác đường dẫn `raw/`** | Trong `mode="container"`, `camera-ingestor` trả về `image_path` theo filesystem của container đó; nếu `yolo-detector` và `web-app` không mount chung volume `/app/raw` sẽ gặp lỗi `FileNotFoundError`. | `src/services/docker-compose.yml` đã mount đồng bộ `../../raw:/app/raw` và đặt `CROSSMAP_RAW_DIR=/app/raw` cho cả 3 service. |
| 14 | **Chưa có dữ liệu trong `raw/` khi mở web lần đầu** | Người dùng mở FastAPI trước khi chạy CLI pipeline. | `/api/batches` và `/api/map-data` trả về trạng thái rỗng hợp lệ (HTTP `200`), giao diện nhắc người dùng bấm nút **Run POC Capture & YOLO**. |
| 15 | **Chạy `POST /api/pipeline/run` với `limit` lớn** | Tải nhiều ảnh + suy luận CPU có thể mất 20–60 giây, dễ gặp timeout HTTP nếu tăng quá lớn. | UI giới hạn `limit` từ `1..30` và endpoint chạy sync trên threadpool của FastAPI không làm nghẽn `/api/health` hay `/api/map-data`. Giai đoạn realtime sẽ chuyển sang job nền + WebSocket/SSE. |
| 16 | **Môi trường nội bộ không có Internet tải Leaflet / Map Tiles** | `index.html` tải Leaflet CSS/JS từ `unpkg.com` và tiles từ CartoDB/OpenStreetMap. | Cần kết nối Internet khi mở trình duyệt; nếu chạy offline hoàn toàn cần tải sẵn Leaflet vào `src/app/static/` và nối tile server nội bộ. |

---

## Phần 2: Báo Cáo Kiểm Toán Cấu Trúc & Tiêu Chuẩn Mã Nguồn

### 1. Kiểm Tra Cấu Trúc Thư Mục & Phân Tách Trách Nhiệm

- **`docs/`**: Đầy đủ 3 tài liệu `.md` viết mạch lạc cho con người đọc (`api_source_research.md`, `plan.md`, `edge_cases_and_audit.md`).
- **`src/services/`**: Chứa trọn vẹn code dịch vụ chạy độc lập & container (`camera_ingestor/`, `yolo_detector/`, `container_client.py`, `docker-compose.yml`). Không phụ thuộc ngược vào `orchestration/` hay `app/`.
- **`src/orchestration/`**: Đóng vai trò lớp điều phối trung gian (`client.py` chuyển đổi `local` / `container`, `transformation.py` chuẩn hóa tọa độ & homography, `pipeline.py` điều phối vòng lặp POC). Không chứa logic HTML/FastAPI route.
- **`src/app/`**: Chỉ làm tầng API FastAPI (`main.py`, `schemas.py`), cấu hình container web (`Dockerfile`) và giao diện bản đồ (`static/index.html`, `static/styles.css`, `static/app.js`). Không tự gọi trực tiếp sang URL cổng giao thông hay model YOLO.
- **`raw/`**: Lưu trữ đúng chuẩn `raw/<YYYY-MM-DD_HH-MM-SS>/<cam_id>_<camera_location>/` gồm đầy đủ `raw.jpg`, `annotated.jpg`, `metadata.json`.
- **Đánh giá tính sạch sẽ (Anti-spaghetti):** Không phát hiện code chắp nối, không có import vòng, không hardcode đường dẫn tuyệt đối của máy cá nhân.

### 2. Kiểm Tra Quy Tắc Không Comment Trong Code

Đã chạy script kiểm tra tự động bằng Python `tokenize` + `ast` trên toàn bộ **16 file `.py`** trong `src/` và kiểm tra chuỗi comment trên toàn bộ file `.js`, `.css`, `.html`, `Dockerfile`, `.yml`, `pyproject.toml`:
- Số lượng comment `#`, `//`, `/* */`, `<!-- -->`: **0**.
- Số lượng docstring Python: **0**.

### 3. Các Lỗi Thực Tế Đã Phát Hiện & Khắc Phục Trong Quá Trình Kiểm Toán

Trong lần kiểm thử tích hợp end-to-end đầu tiên với dữ liệu thật từ cổng TP.HCM, quá trình audit đã phát hiện và xử lý dứt điểm 3 lỗi sau (tránh để code chỉ chạy được với mock):
1. **`httpx.Client` mở 2 lần (`RuntimeError: Cannot open a client instance more than once`):** Xảy ra trong `_build_portal_client` vì client đã gọi `client.get()` trước khi được đưa vào khối `with`. Đã chuyển sang `@contextmanager` bọc `with httpx.Client(...) as client:` và `yield client`.
2. **Parser `Ajax.Web.DataTable` không khớp cấu trúc cột thực tế:** Server trả về cột dạng `[col_name, col_type]` và danh sách hàng nằm ở `value[1][1]` thay vì `value` phẳng. Đã bổ sung `_extract_column_name`, cập nhật `_is_datatable_columns` và `_extract_items_from_payload` theo đúng dữ liệu thật, đồng thời sửa kiểm tra `VideoUrl` để không lấy nhầm giá trị số `VideoStreaming=1`.
3. **Cảnh báo `runpy` khi chạy CLI:** `src/orchestration/__init__.py` import sẵn `pipeline` gây `RuntimeWarning` khi chạy `python -m src.orchestration.pipeline`. Đã loại bỏ import `pipeline` ở `__init__.py`.

### 4. Kết Quả Kiểm Thử Thực Tế Sau Chỉnh Sửa Cuối

- **Chạy pipeline thật (`uv run python -m src.orchestration.pipeline --limit 5`):**
  - Batch tạo thành công: `2026-12-16_20-11-39`
  - Số camera xử lý thành công: `5/5` (`failed_count: 0`)
  - Tổng số người (`person`) phát hiện: `6`
  - Tổng số đối tượng tham gia giao thông: `27`
  - Kiểm tra trực quan `annotated.jpg` và `metadata.json` tại `raw/2026-12-16_20-11-39/5822adbbedeb6c0012a2d65f_vo_van_kiet_cau_chu_y_1/` cho thấy khung bounding box, tọa độ `(10.751944, 106.683673)`, quận (`Quận 5`), và timestamp khớp chính xác.
- **Kiểm thử FastAPI routes qua `TestClient(app)`:**
  - `GET /` -> `200 OK`
  - `GET /api/health` -> `200 OK`
  - `GET /api/batches` -> `200 OK`
  - `GET /api/map-data` -> `200 OK` (trả đầy đủ 5 camera, 6 người, 27 đối tượng)
  - `GET /raw/2026-12-16_20-11-39/.../annotated.jpg` -> `200 OK`
