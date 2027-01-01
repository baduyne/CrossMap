from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Iterator

import httpx
from PIL import Image, UnidentifiedImageError

HCMC_TZ = timezone(timedelta(hours=7))
PORTAL_BASE_URL = "https://giaothong.hochiminhcity.gov.vn"
AJAXPRO_SEARCH_URL = (
    f"{PORTAL_BASE_URL}/ajaxpro/VDMS.Web.Library.AJAX.FolderAjax,VDMS.Web.Library.ashx"
)
SNAPSHOT_API_TEMPLATE = "https://camera.thongtingiaothong.vn/api/snapshot/{cam_id}"
HLS_STREAM_TEMPLATE = "http://camera.thongtingiaothong.vn/s/{cam_id}/index.m3u8"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
RETURN_FIELDS = [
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
    "Shape",
]
DATATABLE_PREFIX = "new Ajax.Web.DataTable("
NEW_DATE_PATTERN = re.compile(r"new\s+Date\(\s*(-?\d+)\s*\)")
AJAX_DATE_PATTERN = re.compile(r"^/Date\((-?\d+)([+-]\d{4})?\)/$")
WKT_POINT_PATTERN = re.compile(
    r"POINT\s*\(\s*([-+]?\d+(?:\.\d+)?)\s+([-+]?\d+(?:\.\d+)?)\s*\)",
    re.IGNORECASE,
)


@dataclass(slots=True)
class CameraRecord:
    cam_id: str
    title: str
    display_name: str
    code: str
    district: str
    cam_type: str
    cam_status: str
    management_unit: str
    lat: float
    lng: float
    snapshot_url: str
    video_url: str
    ptz: bool
    angle: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class CameraCaptureResult:
    camera: CameraRecord
    captured_at: str
    image_path: str
    image_width: int
    image_height: int
    byte_size: int
    source_url: str
    folder_name: str

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["camera"] = self.camera.to_dict()
        return payload


def slugify_location(value: str, max_length: int = 60) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    ascii_text = "".join(
        ch for ch in normalized if not unicodedata.combining(ch)
    )
    ascii_text = ascii_text.replace("đ", "d").replace("Đ", "D").lower()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")
    if not slug:
        return "camera"
    return slug[:max_length].strip("_") or "camera"


def parse_wkt_point(shape: str | None) -> tuple[float, float] | None:
    if not shape or not isinstance(shape, str):
        return None
    match = WKT_POINT_PATTERN.search(shape)
    if not match:
        return None
    lng = float(match.group(1))
    lat = float(match.group(2))
    return lng, lat


def _convert_ajaxpro_dates(value: Any) -> Any:
    if isinstance(value, str):
        match = AJAX_DATE_PATTERN.match(value.strip())
        if match:
            epoch_ms = int(match.group(1))
            dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=HCMC_TZ)
            return dt.isoformat()
        return value
    if isinstance(value, list):
        return [_convert_ajaxpro_dates(item) for item in value]
    if isinstance(value, dict):
        return {k: _convert_ajaxpro_dates(v) for k, v in value.items()}
    return value


def _extract_column_name(col: Any) -> str:
    if isinstance(col, dict) and "Name" in col:
        return str(col["Name"])
    if isinstance(col, list) and col:
        return str(col[0])
    return str(col)


def _is_datatable_columns(obj: Any) -> bool:
    if not isinstance(obj, list) or not obj:
        return False
    return all(
        (isinstance(col, dict) and "Name" in col)
        or (isinstance(col, list) and len(col) >= 1 and isinstance(col[0], str))
        for col in obj
    )


def _convert_datatable_structures(value: Any) -> Any:
    if isinstance(value, dict):
        if "__datatable__" in value and isinstance(value["__datatable__"], list):
            pair = value["__datatable__"]
            if len(pair) == 2:
                columns_raw, rows_raw = pair
                columns = [_extract_column_name(col) for col in (columns_raw or [])]
                converted_rows: list[dict[str, Any]] = []
                for row in rows_raw or []:
                    if isinstance(row, list):
                        row_dict: dict[str, Any] = {}
                        for idx, col_name in enumerate(columns):
                            cell = row[idx] if idx < len(row) else None
                            row_dict[col_name] = _convert_datatable_structures(cell)
                        converted_rows.append(row_dict)
                return converted_rows
        return {k: _convert_datatable_structures(v) for k, v in value.items()}
    if isinstance(value, list):
        if (
            len(value) == 2
            and _is_datatable_columns(value[0])
            and isinstance(value[1], list)
        ):
            columns = [_extract_column_name(col) for col in value[0]]
            converted_rows = []
            for row in value[1]:
                if isinstance(row, list):
                    row_dict = {}
                    for idx, col_name in enumerate(columns):
                        cell = row[idx] if idx < len(row) else None
                        row_dict[col_name] = _convert_datatable_structures(cell)
                    converted_rows.append(row_dict)
            return converted_rows
        return [_convert_datatable_structures(item) for item in value]
    return value


def _rewrite_ajaxpro_js_expressions(raw_text: str) -> str:
    text = raw_text.strip()
    if text.endswith(";"):
        text = text[:-1].rstrip()

    out: list[str] = []
    paren_stack: list[bool] = []
    in_string = False
    escape_next = False
    idx = 0
    length = len(text)

    while idx < length:
        ch = text[idx]
        if in_string:
            out.append(ch)
            if escape_next:
                escape_next = False
            elif ch == "\\":
                escape_next = True
            elif ch == '"':
                in_string = False
            idx += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            idx += 1
            continue

        if text.startswith(DATATABLE_PREFIX, idx):
            out.append('{"__datatable__":[')
            paren_stack.append(True)
            idx += len(DATATABLE_PREFIX)
            continue

        date_match = NEW_DATE_PATTERN.match(text, idx)
        if date_match:
            epoch_ms = date_match.group(1)
            out.append(f'"/Date({epoch_ms})/"')
            idx = date_match.end()
            continue

        if ch == "(":
            paren_stack.append(False)
            out.append(ch)
            idx += 1
            continue

        if ch == ")":
            is_datatable = paren_stack.pop() if paren_stack else False
            if is_datatable:
                out.append("]}")
            else:
                out.append(ch)
            idx += 1
            continue

        out.append(ch)
        idx += 1

    return "".join(out)


def parse_ajaxpro_payload(raw_text: str) -> Any:
    rewritten = _rewrite_ajaxpro_js_expressions(raw_text)
    parsed = json.loads(rewritten)
    converted = _convert_datatable_structures(parsed)
    return _convert_ajaxpro_dates(converted)


def _extract_items_from_payload(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        if "error" in payload and payload["error"]:
            raise RuntimeError(f"AjaxPro error response: {payload['error']}")
        value = payload.get("value", payload)
    else:
        value = payload

    if isinstance(value, dict):
        for key in ("Items", "items", "Rows", "rows", "Data", "data"):
            candidate = value.get(key)
            if isinstance(candidate, list):
                return [item for item in candidate if isinstance(item, dict)]
        return []

    if not isinstance(value, list):
        return []

    if (
        len(value) >= 2
        and isinstance(value[1], list)
        and len(value[1]) >= 2
        and isinstance(value[1][1], list)
    ):
        dt_rows = [item for item in value[1][1] if isinstance(item, dict)]
        if dt_rows and any("CamId" in item for item in dt_rows):
            return dt_rows

    if all(isinstance(item, dict) for item in value):
        return [item for item in value if "CamId" in item or "Properties" in item]

    collected: list[dict[str, Any]] = []
    for elem in value:
        if isinstance(elem, list):
            for nested in elem:
                if isinstance(nested, list):
                    dicts = [d for d in nested if isinstance(d, dict) and "CamId" in d]
                    if dicts:
                        return dicts
                elif isinstance(nested, dict) and "CamId" in nested:
                    collected.append(nested)
    return collected


def _extract_coordinates(item: dict[str, Any]) -> tuple[float, float] | None:
    location = item.get("Location")
    if isinstance(location, list):
        for loc_row in location:
            if isinstance(loc_row, dict):
                coords = parse_wkt_point(loc_row.get("Shape"))
                if coords:
                    return coords
    elif isinstance(location, dict):
        coords = parse_wkt_point(location.get("Shape"))
        if coords:
            return coords
    elif isinstance(location, str):
        coords = parse_wkt_point(location)
        if coords:
            return coords

    return parse_wkt_point(item.get("Shape"))


def _normalize_camera_item(item: dict[str, Any]) -> CameraRecord | None:
    cam_id = str(item.get("CamId") or "").strip()
    if not cam_id:
        return None
    coords = _extract_coordinates(item)
    if coords is None:
        return None
    lng, lat = coords

    display_name = str(
        item.get("DisplayName") or item.get("Title") or item.get("Code") or cam_id
    ).strip()
    title = str(item.get("Title") or display_name).strip()
    district = str(
        item.get("district") or item.get("Disctrict") or item.get("District") or ""
    ).strip()

    raw_snapshot_url = str(item.get("SnapshotUrl") or "").strip()
    if raw_snapshot_url.startswith("http://"):
        raw_snapshot_url = "https://" + raw_snapshot_url[len("http://") :]
    snapshot_url = raw_snapshot_url or SNAPSHOT_API_TEMPLATE.format(cam_id=cam_id)

    raw_video_url = str(item.get("VideoUrl") or "").strip()
    if not raw_video_url.startswith(("http://", "https://")):
        raw_video_url = ""
    video_url = raw_video_url or HLS_STREAM_TEMPLATE.format(cam_id=cam_id)

    ptz_raw = item.get("PTZ")
    ptz = bool(ptz_raw) if isinstance(ptz_raw, bool) else str(ptz_raw).lower() == "true"

    angle_raw = item.get("Angle")
    angle = str(angle_raw).strip() if angle_raw not in (None, "") else None

    return CameraRecord(
        cam_id=cam_id,
        title=title,
        display_name=display_name,
        code=str(item.get("Code") or "").strip(),
        district=district,
        cam_type=str(item.get("CamType") or "").strip(),
        cam_status=str(item.get("CamStatus") or "UP").strip(),
        management_unit=str(item.get("ManagementUnit") or "").strip(),
        lat=lat,
        lng=lng,
        snapshot_url=snapshot_url,
        video_url=video_url,
        ptz=ptz,
        angle=angle,
    )


def fetch_cookies_with_playwright(
    url: str = PORTAL_BASE_URL,
    timeout_ms: int = 30000,
) -> dict[str, str]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(user_agent=DEFAULT_USER_AGENT)
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(1500)
        cookies = {
            cookie["name"]: cookie["value"]
            for cookie in context.cookies()
            if cookie.get("name") and cookie.get("value")
        }
        browser.close()
        return cookies


@contextmanager
def _build_portal_client(
    timeout: float = 20.0,
    use_playwright_fallback: bool = True,
) -> Iterator[httpx.Client]:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Referer": f"{PORTAL_BASE_URL}/",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    ssl_verify = os.getenv("CROSSMAP_SSL_VERIFY", "true").strip().lower() not in (
        "0",
        "false",
        "no",
    )
    with httpx.Client(
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
        verify=ssl_verify,
    ) as client:
        cookie_loaded = False
        try:
            response = client.get(f"{PORTAL_BASE_URL}/")
            response.raise_for_status()
            cookie_loaded = bool(client.cookies)
        except httpx.HTTPError:
            if not use_playwright_fallback:
                raise

        if not cookie_loaded and use_playwright_fallback:
            cookies = fetch_cookies_with_playwright(PORTAL_BASE_URL)
            for name, value in cookies.items():
                client.cookies.set(
                    name, value, domain="giaothong.hochiminhcity.gov.vn"
                )
        yield client


def fetch_camera_list(
    page: int = 1,
    limit: int = 50,
    search_key: str = "",
    district: str | None = None,
    timeout: float = 25.0,
    use_playwright_fallback: bool = True,
) -> list[CameraRecord]:
    filter_parts = ["Publish:true AND CamStatus:UP"]
    if district:
        filter_parts.append(f'Disctrict:"{district}"')

    payload = {
        "path": "/root/vdms/tangthu/data/layerdata/camera",
        "isInTree": False,
        "searchKey": search_key,
        "layer": ["CAMERA"],
        "detail": True,
        "page": page,
        "limit": limit,
        "filterQuery": [" AND ".join(filter_parts)],
        "sortby": {"SortInfo": [{"Field": "ModifiedDate", "Direction": 1}]},
        "returnFields": RETURN_FIELDS,
    }
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-AjaxPro-Method": "SearchQuery",
        "Referer": f"{PORTAL_BASE_URL}/",
        "User-Agent": DEFAULT_USER_AGENT,
    }

    with _build_portal_client(
        timeout=timeout, use_playwright_fallback=use_playwright_fallback
    ) as client:
        response = client.post(AJAXPRO_SEARCH_URL, json=payload, headers=headers)
        if response.status_code in (401, 403) and use_playwright_fallback:
            cookies = fetch_cookies_with_playwright(PORTAL_BASE_URL)
            for name, value in cookies.items():
                client.cookies.set(name, value, domain="giaothong.hochiminhcity.gov.vn")
            response = client.post(AJAXPRO_SEARCH_URL, json=payload, headers=headers)
        response.raise_for_status()
        parsed = parse_ajaxpro_payload(response.text)

    items = _extract_items_from_payload(parsed)
    cameras: list[CameraRecord] = []
    seen_ids: set[str] = set()
    for item in items:
        record = _normalize_camera_item(item)
        if record and record.cam_id not in seen_ids:
            seen_ids.add(record.cam_id)
            cameras.append(record)
    return cameras


def validate_jpeg_bytes(data: bytes, min_bytes: int = 5000) -> tuple[bool, int, int, str]:
    if not data or len(data) < min_bytes:
        return False, 0, 0, "payload_too_small"
    head = data[:32].lstrip()
    if head.startswith((b"<", b"{", b"[")):
        return False, 0, 0, "non_image_payload"
    if not data.startswith(b"\xff\xd8\xff"):
        return False, 0, 0, "invalid_jpeg_magic"
    try:
        with Image.open(BytesIO(data)) as img:
            img.verify()
        with Image.open(BytesIO(data)) as img:
            if (img.format or "").upper() != "JPEG":
                return False, 0, 0, f"unexpected_format_{img.format}"
            width, height = img.size
            if width < 160 or height < 120:
                return False, width, height, "resolution_too_small"
            return True, width, height, "ok"
    except (UnidentifiedImageError, OSError):
        return False, 0, 0, "corrupt_image"


def build_batch_directory(raw_root: Path, batch_id: str | None = None) -> tuple[str, Path]:
    resolved_id = batch_id or datetime.now(tz=HCMC_TZ).strftime("%Y-%m-%d_%H-%M-%S")
    batch_dir = raw_root / resolved_id
    batch_dir.mkdir(parents=True, exist_ok=True)
    return resolved_id, batch_dir


def _candidate_snapshot_urls(camera: CameraRecord) -> list[str]:
    primary = SNAPSHOT_API_TEMPLATE.format(cam_id=camera.cam_id)
    candidates = [primary]
    if camera.snapshot_url and camera.snapshot_url not in candidates:
        if "CameraHandler.ashx" not in camera.snapshot_url:
            candidates.append(camera.snapshot_url)
    return candidates


def capture_camera_snapshot(
    camera: CameraRecord,
    batch_dir: Path,
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> CameraCaptureResult:
    own_client = client is None
    http_client = client or httpx.Client(
        headers={"User-Agent": DEFAULT_USER_AGENT},
        timeout=timeout,
        follow_redirects=True,
    )
    last_error = "no_candidate_succeeded"
    try:
        for url in _candidate_snapshot_urls(camera):
            try:
                response = http_client.get(url)
                if response.status_code != 200:
                    last_error = f"http_{response.status_code}"
                    continue
                valid, width, height, reason = validate_jpeg_bytes(response.content)
                if not valid:
                    last_error = reason
                    continue

                folder_name = f"{camera.cam_id}_{slugify_location(camera.display_name)}"
                cam_dir = batch_dir / folder_name
                cam_dir.mkdir(parents=True, exist_ok=True)
                image_path = cam_dir / "raw.jpg"
                image_path.write_bytes(response.content)

                return CameraCaptureResult(
                    camera=camera,
                    captured_at=datetime.now(tz=HCMC_TZ).isoformat(),
                    image_path=str(image_path),
                    image_width=width,
                    image_height=height,
                    byte_size=len(response.content),
                    source_url=url,
                    folder_name=folder_name,
                )
            except httpx.HTTPError as exc:
                last_error = str(exc)
        raise RuntimeError(
            f"Failed to capture snapshot for camera {camera.cam_id}: {last_error}"
        )
    finally:
        if own_client:
            http_client.close()


def capture_cameras_batch(
    cameras: list[CameraRecord],
    raw_root: Path,
    batch_id: str | None = None,
    limit: int | None = None,
    timeout: float = 15.0,
    max_workers: int = 16,
) -> tuple[str, list[CameraCaptureResult], list[dict[str, str]]]:
    resolved_batch_id, batch_dir = build_batch_directory(raw_root, batch_id=batch_id)
    captures: list[CameraCaptureResult] = []
    failures: list[dict[str, str]] = []
    effective_limit = None if limit is None or limit <= 0 else limit
    candidate_cameras = (
        cameras
        if effective_limit is None
        else cameras[: min(len(cameras), max(effective_limit * 2, effective_limit))]
    )

    thread_local = threading.local()

    def _get_client() -> httpx.Client:
        client = getattr(thread_local, "client", None)
        if client is None:
            client = httpx.Client(
                headers={"User-Agent": DEFAULT_USER_AGENT},
                timeout=timeout,
                follow_redirects=True,
            )
            thread_local.client = client
            created_clients.append(client)
        return client

    created_clients: list[httpx.Client] = []
    client_lock = threading.Lock()

    def _capture_one(camera: CameraRecord) -> CameraCaptureResult:
        with client_lock:
            client = getattr(thread_local, "client", None)
            if client is None:
                client = httpx.Client(
                    headers={"User-Agent": DEFAULT_USER_AGENT},
                    timeout=timeout,
                    follow_redirects=True,
                )
                thread_local.client = client
                created_clients.append(client)
        return capture_camera_snapshot(
            camera=camera,
            batch_dir=batch_dir,
            timeout=timeout,
            client=client,
        )

    try:
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(candidate_cameras) or 1))) as executor:
            future_map = {
                executor.submit(_capture_one, camera): camera
                for camera in candidate_cameras
            }
            for future in as_completed(future_map):
                camera = future_map[future]
                try:
                    result = future.result()
                    captures.append(result)
                except Exception as exc:
                    failures.append(
                        {
                            "cam_id": camera.cam_id,
                            "display_name": camera.display_name,
                            "error": str(exc),
                        }
                    )
    finally:
        for client in created_clients:
            client.close()

    if effective_limit is not None and len(captures) > effective_limit:
        captures = captures[:effective_limit]

    return resolved_batch_id, captures, failures


def capture_camera_snapshot_bytes(
    camera: CameraRecord,
    timeout: float = 15.0,
    client: httpx.Client | None = None,
) -> tuple[bytes, str, int, int, str]:
    own_client = client is None
    http_client = client or httpx.Client(
        headers={"User-Agent": DEFAULT_USER_AGENT},
        timeout=timeout,
        follow_redirects=True,
    )
    last_error = "no_candidate_succeeded"
    try:
        for url in _candidate_snapshot_urls(camera):
            try:
                response = http_client.get(url)
                if response.status_code != 200:
                    last_error = f"http_{response.status_code}"
                    continue
                valid, width, height, reason = validate_jpeg_bytes(response.content)
                if not valid:
                    last_error = reason
                    continue
                captured_at = datetime.now(tz=HCMC_TZ).isoformat()
                return response.content, url, width, height, captured_at
            except httpx.HTTPError as exc:
                last_error = str(exc)
        raise RuntimeError(
            f"Failed to capture snapshot for camera {camera.cam_id}: {last_error}"
        )
    finally:
        if own_client:
            http_client.close()


def capture_cameras_bytes_batch(
    cameras: list[CameraRecord],
    limit: int | None = 8,
    timeout: float = 15.0,
    max_workers: int = 16,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    effective_limit = None if limit is None or limit <= 0 else limit
    candidate_cameras = (
        cameras
        if effective_limit is None
        else cameras[: min(len(cameras), max(effective_limit * 2, effective_limit))]
    )

    items: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    thread_local = threading.local()
    created_clients: list[httpx.Client] = []
    client_lock = threading.Lock()

    def _capture_one(camera: CameraRecord) -> dict[str, Any]:
        with client_lock:
            client = getattr(thread_local, "client", None)
            if client is None:
                client = httpx.Client(
                    headers={"User-Agent": DEFAULT_USER_AGENT},
                    timeout=timeout,
                    follow_redirects=True,
                )
                thread_local.client = client
                created_clients.append(client)

        image_bytes, source_url, width, height, captured_at = capture_camera_snapshot_bytes(
            camera=camera,
            timeout=timeout,
            client=client,
        )
        folder_name = f"{camera.cam_id}_{slugify_location(camera.display_name)}"
        return {
            "camera": camera,
            "folder_name": folder_name,
            "captured_at": captured_at,
            "source_url": source_url,
            "image_bytes": image_bytes,
            "image_width": width,
            "image_height": height,
            "byte_size": len(image_bytes),
        }

    try:
        worker_count = max(1, min(max_workers, len(candidate_cameras) or 1))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            future_map = {
                executor.submit(_capture_one, camera): camera
                for camera in candidate_cameras
            }
            for future in as_completed(future_map):
                camera = future_map[future]
                try:
                    items.append(future.result())
                except Exception as exc:
                    failures.append(
                        {
                            "cam_id": camera.cam_id,
                            "display_name": camera.display_name,
                            "error": str(exc),
                        }
                    )
    finally:
        for client in created_clients:
            client.close()

    if effective_limit is not None and len(items) > effective_limit:
        items = items[:effective_limit]

    return items, failures
