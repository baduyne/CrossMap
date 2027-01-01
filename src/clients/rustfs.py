from __future__ import annotations

import json
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


class RustFSClient:
    def __init__(
        self,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "us-east-1",
    ) -> None:
        self.endpoint_url = endpoint_url
        self.access_key = access_key
        self.secret_key = secret_key
        self.bucket = bucket
        self.region = region
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(s3={"addressing_style": "path"}),
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self.bucket)

    def put_bytes(self, key: str, body: bytes, content_type: str) -> str:
        self._client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=body,
            ContentType=content_type,
        )
        return f"s3://{self.bucket}/{key}"

    def put_json(self, key: str, payload: Any) -> str:
        encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        return self.put_bytes(
            key=key,
            body=encoded,
            content_type="application/json",
        )

    def get_json(self, key: str) -> Any:
        response = self._client.get_object(Bucket=self.bucket, Key=key)
        raw = response["Body"].read().decode("utf-8")
        return json.loads(raw)

    def get_bytes(self, key: str) -> bytes:
        response = self._client.get_object(Bucket=self.bucket, Key=key)
        return response["Body"].read()

    @staticmethod
    def parse_s3_uri(uri: str) -> tuple[str, str]:
        if not uri.startswith("s3://"):
            raise ValueError(f"Expected s3:// URI, got: {uri}")
        without_scheme = uri[len("s3://") :]
        bucket, sep, key = without_scheme.partition("/")
        if not sep or not bucket or not key:
            raise ValueError(f"Invalid s3:// URI: {uri}")
        return bucket, key

    def get_bytes_by_uri(self, uri: str) -> bytes:
        bucket, key = self.parse_s3_uri(uri)
        response = self._client.get_object(Bucket=bucket, Key=key)
        return response["Body"].read()
