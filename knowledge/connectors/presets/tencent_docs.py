"""
腾讯文档连接器 — 占位/预览实现

状态: 开发中
- 配置表单可渲染，测试连接返回提示信息
- 数据拉取返回"尚在开发中"提示
- 预留 TC3-HMAC-SHA256 签名方法，API 可用后即可接入

腾讯文档 API 参考:
- 云 API: https://cloud.tencent.com/document/product/1379
- 需要 SecretId + SecretKey（腾讯云 CAM 凭证）
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import datetime, timezone

from knowledge.connectors.base import (
    BaseConnector,
    ConfigFieldDef,
    Document,
    FetchResult,
    SourceSchema,
    TestResult,
    registry,
)

logger = logging.getLogger(__name__)


class TencentDocsConnector(BaseConnector):
    """
    腾讯文档连接器（开发中）。

    当前为占位实现，提供完整的配置界面和认证签名方法。
    待腾讯文档开放 API 完善后可直接对接。
    """

    connector_type = "tencent_docs"
    display_name = "腾讯文档"
    icon = "📝"
    description = "同步腾讯文档内容（开发中，敬请期待）"

    @classmethod
    def get_config_fields(cls) -> list[ConfigFieldDef]:
        return [
            # ── 腾讯云凭证 ──
            ConfigFieldDef(
                key="secret_id",
                field_type="string",
                title="SecretId",
                placeholder="腾讯云 API 密钥 SecretId",
                required=True,
                group="腾讯云凭证",
                help_text="在腾讯云控制台 → 访问管理 → API 密钥管理中获取",
            ),
            ConfigFieldDef(
                key="secret_key",
                field_type="password",
                title="SecretKey",
                placeholder="腾讯云 API 密钥 SecretKey",
                required=True,
                group="腾讯云凭证",
            ),

            # ── 数据范围 ──
            ConfigFieldDef(
                key="folder_token",
                field_type="string",
                title="文件夹 Token（可选）",
                placeholder="指定同步的文件夹 Token",
                group="数据范围",
                help_text="可选，限制同步范围到特定文件夹",
            ),
            ConfigFieldDef(
                key="doc_types",
                field_type="array",
                title="文档类型",
                placeholder="doc, sheet, slide, mind",
                default=["doc", "sheet"],
                group="数据范围",
                help_text="要同步的文档类型",
            ),

            # ── 高级 ──
            ConfigFieldDef(
                key="max_docs",
                field_type="number",
                title="最大文档数",
                default=5000,
                group="高级",
            ),
            ConfigFieldDef(
                key="region",
                field_type="string",
                title="地域",
                default="ap-guangzhou",
                group="高级",
                help_text="腾讯云 API 地域，通常无需修改",
            ),
        ]

    # ── TC3 签名（预留）──────────────────────────

    @staticmethod
    def _tc3_sign(
        secret_key: str,
        date: str,
        service: str,
        string_to_sign: str,
    ) -> str:
        """
        TC3-HMAC-SHA256 签名计算。

        实现腾讯云 API v3 签名方法，供后续 API 调用使用。
        参考: https://cloud.tencent.com/document/api/1379/83536
        """
        def _hmac_sha256(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        secret_date = _hmac_sha256(
            ("TC3" + secret_key).encode("utf-8"), date
        )
        secret_service = _hmac_sha256(secret_date, service)
        secret_signing = _hmac_sha256(secret_service, "tc3_request")
        return hmac.new(
            secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256
        ).hexdigest()

    @staticmethod
    def _build_tc3_auth_header(
        secret_id: str,
        secret_key: str,
        service: str,
        action: str,
        payload: str,
        region: str = "ap-guangzhou",
    ) -> dict[str, str]:
        """
        构建完整的 TC3 认证请求头。

        返回可直接用于 httpx 请求的 headers dict。
        """
        timestamp = int(time.time())
        date = datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")
        credential_scope = f"{date}/{service}/tc3_request"

        # CanonicalRequest
        http_method = "POST"
        canonical_uri = "/"
        canonical_querystring = ""
        content_type = "application/json; charset=utf-8"
        canonical_headers = (
            f"content-type:{content_type}\n"
            f"host:{service}.tencentcloudapi.com\n"
            f"x-tc-action:{action.lower()}\n"
        )
        signed_headers = "content-type;host;x-tc-action"
        hashed_payload = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        canonical_request = (
            f"{http_method}\n{canonical_uri}\n{canonical_querystring}\n"
            f"{canonical_headers}\n{signed_headers}\n{hashed_payload}"
        )

        # StringToSign
        algorithm = "TC3-HMAC-SHA256"
        hashed_canonical = hashlib.sha256(
            canonical_request.encode("utf-8")
        ).hexdigest()
        string_to_sign = (
            f"{algorithm}\n{timestamp}\n{credential_scope}\n{hashed_canonical}"
        )

        # Signature
        signature = TencentDocsConnector._tc3_sign(
            secret_key, date, service, string_to_sign
        )

        authorization = (
            f"{algorithm} Credential={secret_id}/{credential_scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )

        return {
            "Authorization": authorization,
            "Content-Type": content_type,
            "Host": f"{service}.tencentcloudapi.com",
            "X-TC-Action": action,
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Version": "2021-02-41",
            "X-TC-Region": region,
        }

    # ── 接口实现 ──────────────────────────────────

    async def test_connection(self, config: dict) -> TestResult:
        """
        测试连接 — 验证凭证格式有效性。

        注意: 当前为占位实现，仅检查凭证非空。
        完整实现将使用 TC3 签名调用 DescribeDocList API。
        """
        secret_id = config.get("secret_id", "").strip()
        secret_key = config.get("secret_key", "").strip()

        if not secret_id or not secret_key:
            return TestResult(
                success=False,
                message="请填写 SecretId 和 SecretKey",
            )

        # 基本格式检查
        if len(secret_id) < 10:
            return TestResult(
                success=False,
                message="SecretId 格式不正确，请检查",
            )

        return TestResult(
            success=True,
            message="凭证格式验证通过（腾讯文档连接器开发中，完整 API 对接即将推出）",
            details={
                "status": "preview",
                "note": "当前为预览版本，API 对接功能持续开发中",
            },
        )

    async def fetch_schema(self, config: dict) -> SourceSchema:
        """获取数据源结构 — 返回开发中提示。"""
        return SourceSchema(
            raw={
                "status": "developing",
                "message": "腾讯文档连接器正在开发中，Schema 获取功能即将推出",
                "supported_types": ["doc", "sheet", "slide", "mind"],
            },
        )

    async def fetch_data(
        self,
        config: dict,
        field_mapping: dict,
        last_cursor: str = "",
    ) -> FetchResult:
        """数据拉取 — 返回开发中提示。"""
        return FetchResult(
            documents=[],
            errors=["腾讯文档连接器尚在开发中，数据拉取功能即将推出"],
            has_more=False,
        )


# ── 注册 ──
registry.register(TencentDocsConnector())
