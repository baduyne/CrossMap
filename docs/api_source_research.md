# Nghiên Cứu Nguồn Dữ Liệu & API Giao Thông TP.HCM

> **Mục đích tài liệu:** Tài liệu này ghi lại toàn bộ quá trình khảo sát cổng thông tin giao thông TP.HCM (`https://giaothong.hochiminhcity.gov.vn/`), giải thích cách hệ thống gốc vận hành, các endpoint API lấy danh sách camera, tọa độ địa lý, ảnh chụp tức thời (snapshot) và bản đồ nền. Tài liệu này là cơ sở kỹ thuật để xây dựng module thu thập dữ liệu (ingestion) cho dự án **CrossMap POC**.

---

## 1. Tổng Quan Kiến Trúc Hệ Thống Nguồn

Cổng thông tin `https://giaothong.hochiminhcity.gov.vn/` được xây dựng trên nền tảng **ASP.NET WebForms + AjaxPro + VDMS (Vietbando Data Management System)**.

Khi phân tích mã nguồn HTML và các tệp JavaScript chính (`/Information/app/home.js`, `/public/controller/MapPanel.js`, `/public/controller/CameraTracking.js`, `/ajaxpro/VDMS.Web.Library.AJAX.FolderAjax,VDMS.Web.Library.ashx`), luồng dữ liệu hoạt động như sau:

1. Trình duyệt truy cập trang chủ `/` để nhận các cookie phiên làm việc và cookie bảo vệ WAF.
2. Frontend gọi **AjaxPro RPC** (`POST`) để truy vấn lớp dữ liệu `CAMERA` trong cây thư mục VDMS.
3. Mỗi camera trả về mã định danh `CamId`, tên đường/giao lộ (`DisplayName`), quận (`Disctrict`), tọa độ WKT (`POINT(lng lat)`), đường dẫn ảnh snapshot và luồng video HLS.
4. Ảnh tức thời được tải trực tiếp từ máy chủ snapshot chuyên biệt (`camera.thongtingiaothong.vn`) hoặc handler render của cổng thông tin.

---

## 2. Cơ Chế Bảo Vệ Kết Nối (WAF & Session Cookies)

Khi thử gọi trực tiếp bằng HTTP client thông thường không có `User-Agent` của trình duyệt, kết nối đến `giaothong.hochiminhcity.gov.vn` bị treo (`ReadTimeout`). Nguyên nhân là lớp tường lửa ứng dụng (F5 BIG-IP ASM / WAF) kiểm tra header và cấp phát bộ cookie sau:

| Cookie | Vai trò |
| :--- | :--- |
| `ASP.NET_SessionId` | Định danh phiên ASP.NET trên máy chủ |
| `.VDMS` | Token phiên nội bộ của hệ thống VDMS |
| `_frontend` | Cookie định tuyến cân bằng tải |
| `TS01e7700a` | Cookie xác thực của F5 BIG-IP WAF |

### Giải pháp truy cập ổn định
- **Cách 1 (HTTP Client nhẹ - mặc định cho POC):** Khởi tạo `httpx.Client` với `User-Agent` giống trình duyệt Chrome, gửi `GET https://giaothong.hochiminhcity.gov.vn/` trước để tự động lưu toàn bộ cookie phiên, sau đó dùng chính session đó gọi các API `POST`.
- **Cách 2 (Playwright - dự phòng & khảo sát):** Mở trang bằng Chromium headless qua `playwright` để vượt qua các thử thách JavaScript nếu WAF siết chặt kiểm tra trong tương lai, đồng thời bắt gói tin XHR/Fetch khi cần khảo sát thêm endpoint mới.

---

## 3. API Lấy Danh Sách Camera & Tọa Độ

### Endpoint
```http
POST https://giaothong.hochiminhcity.gov.vn/ajaxpro/VDMS.Web.Library.AJAX.FolderAjax,VDMS.Web.Library.ashx
```

### Headers Bắt Buộc
```http
Content-Type: application/json; charset=utf-8
X-AjaxPro-Method: SearchQuery
Referer: https://giaothong.hochiminhcity.gov.vn/
User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36
```

### Request Body (JSON)
```json
{
  "path": "/root/vdms/tangthu/data/layerdata/camera",
  "isInTree": false,
  "searchKey": "",
  "layer": ["CAMERA"],
  "detail": true,
  "page": 1,
  "limit": 50,
  "filterQuery": ["Publish:true AND CamStatus:UP"],
  "sortby": {
    "SortInfo": [{ "Field": "ModifiedDate", "Direction": 1 }]
  },
  "returnFields": [
    "Title",
    "DisplayName",
    "CamId",
    "Code",
    "Location",
    "SnapshotUrl",
    "CamType",
    "Disctrict",
    "Publish",
    "ManagementUnit",
    "CamStatus",
    "PTZ",
    "Angle",
    "VideoUrl",
    "VideoStreaming",
    "Shape"
  ]
}
```

### Kết Quả Kiểm Thử Thực Tế
- Tổng số camera đang hoạt động (`Publish:true AND CamStatus:UP`) ghi nhận tại thời điểm khảo sát: **680 camera**.
- **Lưu ý đặc biệt về định dạng phản hồi (AjaxPro Quirk):**
  Phản hồi không phải JSON thuần túy mà chứa các biểu thức khởi tạo JavaScript `new Ajax.Web.DataTable(columns, rows)` lồng nhau (và trường `CreatedDate`/`ModifiedDate` dạng `\/Date(epoch_ms)\/`). Nếu gọi `json.loads()` trực tiếp sẽ gặp lỗi `JSONDecodeError`.
  - **Cách xử lý:** Viết bộ parser chuyển `new Ajax.Web.DataTable(` thành mảng JSON `[` (và dấu `)` tương ứng thành `]`), sau đó ánh xạ `columns` với từng `row` thành dictionary chuẩn.
- **Lưu ý tên trường:** Trường quận/huyện trên hệ thống nguồn bị viết sai chính tả thành `Disctrict` (thay vì `District`). Client cần đọc `Disctrict` và chuẩn hóa lại thành `district`.
- **Định dạng tọa độ:** Nằm trong bảng con `Location` -> cột `Shape`, có dạng chuẩn WKT WGS84:
  ```text
  POINT(106.683232784271 10.8020392090947)
  ```
  Trong đó giá trị đầu là **kinh độ (`lng`)**, giá trị sau là **vĩ độ (`lat`)**.

---

## 4. API Tải Ảnh Tức Thời (Camera Snapshot)

Qua kiểm thử thực tế trên nhiều camera (cả camera có và không có `SnapshotUrl` trong metadata), có 2 nguồn ảnh được ghi nhận trong mã nguồn web:

### Nguồn A: Snapshot API Trực Tiếp (Khuyên dùng - Ổn định nhất)
```http
GET https://camera.thongtingiaothong.vn/api/snapshot/{CamId}
```
- **Kết quả kiểm thử:** Trả về HTTP `200 OK`, `Content-Type: image/jpeg`, dữ liệu JPEG thực tế (~30KB - 60KB), ảnh nét, có timestamp trực tiếp trên góc ảnh.
- **Ưu điểm:** Hoạt động **ngay cả khi trường `SnapshotUrl` trong metadata bị `null`** (đã kiểm chứng với camera `63ae763bbfd3d90017e8f0c4` tại Lý Thái Tổ - Nguyễn Đình Chiểu). Có header `Access-Control-Allow-Origin: *`.

### Nguồn B: CameraHandler của Cổng Giao Thông (Hạn chế)
```http
GET https://giaothong.hochiminhcity.gov.vn:8007/Render/CameraHandler.ashx?id={CamId}&bg=black&w=640&h=480
```
- **Vấn đề phát hiện khi test thực tế:**
  1. Nếu gọi bằng `http://...:8007` (như code `home.js` gốc) sẽ bị lỗi `Empty reply from server` vì cổng `8007` chỉ nhận `https://`.
  2. Khi gọi bằng `https://...:8007`, server thường trả về ảnh PNG `12,842 bytes` hiển thị thông báo **"IMAGE NOT AVAILABLE"** dù header ghi `Content-Type: image/jpeg`.
- **Kết luận triển khai:** Luôn ưu tiên tải từ `SnapshotUrl` (nâng cấp `http://` -> `https://` nếu cần) hoặc `https://camera.thongtingiaothong.vn/api/snapshot/{CamId}`, và kiểm tra magic bytes JPEG (`\xff\xd8\xff`) + kích thước tối thiểu để lọc ảnh lỗi / ảnh placeholder.

### Nguồn Stream Video (Phục vụ giai đoạn Realtime sau POC)
Một số camera trả về trường `VideoUrl` dạng HLS:
```text
http://camera.thongtingiaothong.vn/s/{CamId}/index.m3u8
```
Trong POC hiện tại chỉ chụp ảnh tĩnh tại một thời điểm để chạy YOLO; trường `VideoUrl` được lưu lại vào metadata để sẵn sàng nâng cấp lên luồng realtime ở giai đoạn tiếp theo.

---

## 5. Nguồn Bản Đồ Nền (Map Tiles)

Trong `VDMS_DATA.MapURL` của trang gốc có cấu hình:
- Vietbando / GIS TP.HCM: `https://gisapi.tphcm.gov.vn/developers/VBDImagesService.ashx?Type=LoadMapImage&Level={z}&X={x}&Y={y}&key=...`
- Vietmap Traffic Overlay: `https://maps.vietmap.vn/api/tf/{z}/{x}/{y}.png?apikey=...`

Tuy nhiên, để ứng dụng POC hiển thị trên trình duyệt qua FastAPI hoạt động độc lập, không phụ thuộc API key của bên thứ ba có thể hết hạn hoặc chặn domain `localhost`, giao diện bản đồ POC sử dụng **Leaflet.js** kết hợp nguồn tile mở chuẩn WGS84 (`EPSG:4326` / Web Mercator):
- **OpenStreetMap Standard** (`https://tile.openstreetmap.org/{z}/{x}/{y}.png`)
- **CartoDB Positron / Dark Matter** (hiển thị nổi bật các điểm mật độ người tham gia giao thông).

Cả tọa độ camera từ cổng giao thông (`POINT(lng lat)`) và Leaflet đều dùng hệ tọa độ **WGS84**, nên có thể ánh xạ trực tiếp lên bản đồ TP.HCM với tâm mặc định `(10.7769, 106.7009)`.
