from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import httpx

DEFAULT_CAMERA_INGESTOR_URL = os.getenv(
    "CROSSMAP_CAMERA_SERVICE_URL", "http://localhost:8001"
)
DEFAULT_YOLO_DETECTOR_URL = os.getenv(
    "CROSSMAP_YOLO_SERVICE_URL", "http://localhost:8002"
)
DEFAULT_WEB_APP_URL = os.getenv("CROSSMAP_WEB_APP_URL", "http://localhost:8000")
DEFAULT_COMPOSE_FILE = Path(__file__).resolve().parent / "docker-compose.yml"


@dataclass(slots=True)
class ServiceEndpointConfig:
    camera_ingestor_url: str = DEFAULT_CAMERA_INGESTOR_URL
    yolo_detector_url: str = DEFAULT_YOLO_DETECTOR_URL
    web_app_url: str = DEFAULT_WEB_APP_URL
    compose_file: Path = DEFAULT_COMPOSE_FILE
    timeout: float = 30.0


@dataclass(slots=True)
class ServiceHealthStatus:
    name: str
    url: str
    reachable: bool
    status_code: int | None
    detail: dict[str, Any] | str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DockerContainerStatus:
    name: str
    image: str
    status: str
    state: str
    ports: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ContainerClient:
    def __init__(self, config: ServiceEndpointConfig | None = None) -> None:
        self.config = config or ServiceEndpointConfig()

    def check_http_health(self, service_name: str, base_url: str) -> ServiceHealthStatus:
        target = f"{base_url.rstrip('/')}/health"
        try:
            with httpx.Client(timeout=3.0) as client:
                response = client.get(target)
                detail: dict[str, Any] | str
                try:
                    detail = response.json()
                except ValueError:
                    detail = response.text
                return ServiceHealthStatus(
                    name=service_name,
                    url=base_url,
                    reachable=response.status_code == 200,
                    status_code=response.status_code,
                    detail=detail,
                )
        except httpx.HTTPError as exc:
            return ServiceHealthStatus(
                name=service_name,
                url=base_url,
                reachable=False,
                status_code=None,
                detail=str(exc),
            )

    def check_all_services(self) -> dict[str, ServiceHealthStatus]:
        return {
            "camera_ingestor": self.check_http_health(
                "camera-ingestor", self.config.camera_ingestor_url
            ),
            "yolo_detector": self.check_http_health(
                "yolo-detector", self.config.yolo_detector_url
            ),
        }

    def list_docker_containers(
        self, name_filter: str = "crossmap"
    ) -> tuple[bool, list[DockerContainerStatus], str | None]:
        if shutil.which("docker") is None:
            return False, [], "docker_cli_not_found"
        try:
            proc = subprocess.run(
                ["docker", "ps", "-a", "--format", "{{json .}}"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
        except Exception as exc:
            return False, [], str(exc)

        if proc.returncode != 0:
            err = proc.stderr.strip() or f"docker_exit_{proc.returncode}"
            return False, [], err

        containers: list[DockerContainerStatus] = []
        for line in proc.stdout.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            name = str(row.get("Names") or "")
            if name_filter and name_filter.lower() not in name.lower():
                continue
            containers.append(
                DockerContainerStatus(
                    name=name,
                    image=str(row.get("Image") or ""),
                    status=str(row.get("Status") or ""),
                    state=str(row.get("State") or ""),
                    ports=str(row.get("Ports") or ""),
                )
            )
        return True, containers, None

    def _run_compose(self, args: list[str], timeout: int = 120) -> tuple[bool, str]:
        if shutil.which("docker") is None:
            return False, "docker_cli_not_found"
        cmd = ["docker", "compose", "-f", str(self.config.compose_file), *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except Exception as exc:
            return False, str(exc)
        output = (proc.stdout + "\n" + proc.stderr).strip()
        return proc.returncode == 0, output

    def compose_up(self, detach: bool = True, build: bool = False) -> tuple[bool, str]:
        args = ["up"]
        if detach:
            args.append("-d")
        if build:
            args.append("--build")
        return self._run_compose(args, timeout=300)

    def compose_down(self) -> tuple[bool, str]:
        return self._run_compose(["down"], timeout=60)

    def compose_ps(self) -> tuple[bool, str]:
        return self._run_compose(["ps"], timeout=15)

    def get_system_status(self, mode: str = "local") -> dict[str, Any]:
        services = self.check_all_services()
        docker_ok, containers, docker_error = self.list_docker_containers()
        return {
            "mode": mode,
            "docker_available": docker_ok,
            "docker_error": docker_error,
            "containers": [item.to_dict() for item in containers],
            "services": {
                key: status.to_dict() for key, status in services.items()
            },
        }

    def fetch_cameras(
        self,
        page: int = 1,
        limit: int = 50,
        search_key: str = "",
        district: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "page": page,
            "limit": limit,
            "search_key": search_key,
        }
        if district:
            params["district"] = district
        url = f"{self.config.camera_ingestor_url.rstrip('/')}/cameras"
        with httpx.Client(timeout=self.config.timeout) as client:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()

    def capture_batch(
        self,
        limit: int = 8,
        page: int = 1,
        search_key: str = "",
        district: str | None = None,
        batch_id: str | None = None,
        camera_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "limit": limit,
            "page": page,
            "search_key": search_key,
            "district": district,
            "batch_id": batch_id,
            "camera_ids": camera_ids,
        }
        url = f"{self.config.camera_ingestor_url.rstrip('/')}/capture"
        with httpx.Client(timeout=max(self.config.timeout, 120.0)) as client:
            response = client.post(url, json=payload)
            response.raise_for_status()
            return response.json()

    def detect_image(
        self,
        image_path: str,
        output_annotated_path: str | None = None,
        model_name: str | None = None,
        conf: float | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "image_path": image_path,
            "output_annotated_path": output_annotated_path,
            "model_name": model_name,
            "conf": conf,
        }
        url = f"{self.config.yolo_detector_url.rstrip('/')}/detect"
        with httpx.Client(timeout=max(self.config.timeout, 60.0)) as client:
            response = client.post(url, json=payload)
            response.raise_for_status()
            return response.json()
