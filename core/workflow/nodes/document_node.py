"""
批次 5 文档集成节点 — Google Sheets / Notion / 飞书多维表格。
"""

from __future__ import annotations

import json as _json
from typing import Any

from core.workflow.types import (
    NodeTypeDescription, NodeProperty, PropertyType, PropertyOption,
    DisplayOptions, TypeOptions, NodeOutput, WorkflowNode, ExecutionContext,
)
from core.workflow.registry import NodeType


# ── Google Sheets ─────────────────────────────────────────────────────────────

class GoogleSheetsNode(NodeType):
    """Google Sheets 读写节点（Service Account 认证）。"""

    description = NodeTypeDescription(
        name="googleSheets",
        display_name="Google Sheets",
        description="Read or write data to Google Sheets spreadsheets",
        icon="FileSpreadsheet",
        group="document",
        color="#0F9D58",
        subtitle='{{ $parameter.operation }}',
        properties=[
            NodeProperty(
                name="credentialsJson",
                display_name="Service Account JSON",
                type=PropertyType.JSON,
                default="{}",
                required=True,
                description="Google Service Account credentials JSON content",
            ),
            NodeProperty(
                name="spreadsheetId",
                display_name="Spreadsheet ID",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms",
                description="The ID from the spreadsheet URL",
            ),
            NodeProperty(
                name="sheetName",
                display_name="Sheet Name",
                type=PropertyType.STRING,
                default="Sheet1",
                placeholder="Sheet1",
            ),
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="read",
                no_data_expression=True,
                options=[
                    PropertyOption("Read Rows",   "read",   "Read all rows from sheet"),
                    PropertyOption("Append Rows", "append", "Append rows to sheet"),
                    PropertyOption("Update Cell", "update", "Update a specific range"),
                ],
            ),
            NodeProperty(
                name="range",
                display_name="Range",
                type=PropertyType.STRING,
                default="A1:Z1000",
                placeholder="A1:Z1000",
                description="Cell range (e.g., A1:D10)",
                display_options=DisplayOptions(show={"operation": ["read", "update"]}),
            ),
            NodeProperty(
                name="values",
                display_name="Values (JSON)",
                type=PropertyType.JSON,
                default="[]",
                description='2D array: [["col1","col2"],["val1","val2"]]',
                display_options=DisplayOptions(show={"operation": ["append", "update"]}),
            ),
        ],
    )

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        p = node.parameters
        operation = p.get("operation", "read")
        spreadsheet_id = p.get("spreadsheetId", "")
        sheet_name = p.get("sheetName", "Sheet1")
        cell_range = p.get("range", "A1:Z1000")

        # 解析 credentials
        creds_raw = p.get("credentialsJson", "{}")
        try:
            creds = _json.loads(creds_raw) if isinstance(creds_raw, str) else creds_raw
        except _json.JSONDecodeError:
            return NodeOutput(items=[{"success": False, "error": "Invalid credentials JSON"}])

        # 获取 access token
        token = await self._get_access_token(creds)
        if not token:
            return NodeOutput(items=[{"success": False, "error": "Failed to get access token from credentials"}])

        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        base_url = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}"

        try:
            async with aiohttp.ClientSession() as session:
                if operation == "read":
                    range_str = f"{sheet_name}!{cell_range}"
                    url = f"{base_url}/values/{range_str}"
                    async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        data = await resp.json()
                        if resp.status != 200:
                            return NodeOutput(items=[{"success": False, "error": data.get("error", {}).get("message", str(data))}])
                        rows = data.get("values", [])
                        if not rows:
                            return NodeOutput(items=[{"_empty": True, "rowCount": 0}])
                        # 第一行作为 header
                        headers_row = rows[0]
                        items = []
                        for row in rows[1:]:
                            item = {}
                            for i, h in enumerate(headers_row):
                                item[h] = row[i] if i < len(row) else ""
                            items.append(item)
                        return NodeOutput(items=items if items else [{"_empty": True, "rowCount": 0}])

                elif operation == "append":
                    values_raw = p.get("values", "[]")
                    values = _json.loads(values_raw) if isinstance(values_raw, str) else values_raw
                    range_str = f"{sheet_name}!A1"
                    url = f"{base_url}/values/{range_str}:append?valueInputOption=USER_ENTERED"
                    async with session.post(url, json={"values": values}, headers=headers,
                                          timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        data = await resp.json()
                        if resp.status != 200:
                            return NodeOutput(items=[{"success": False, "error": data.get("error", {}).get("message", str(data))}])
                        updates = data.get("updates", {})
                        return NodeOutput(items=[{
                            "success": True,
                            "updatedRange": updates.get("updatedRange", ""),
                            "updatedRows": updates.get("updatedRows", 0),
                        }])

                else:  # update
                    values_raw = p.get("values", "[]")
                    values = _json.loads(values_raw) if isinstance(values_raw, str) else values_raw
                    range_str = f"{sheet_name}!{cell_range}"
                    url = f"{base_url}/values/{range_str}?valueInputOption=USER_ENTERED"
                    async with session.put(url, json={"values": values}, headers=headers,
                                         timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        data = await resp.json()
                        if resp.status != 200:
                            return NodeOutput(items=[{"success": False, "error": data.get("error", {}).get("message", str(data))}])
                        return NodeOutput(items=[{
                            "success": True,
                            "updatedRange": data.get("updatedRange", ""),
                            "updatedCells": data.get("updatedCells", 0),
                        }])

        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])

    async def _get_access_token(self, creds: dict) -> str | None:
        """使用 Service Account JSON 获取 Google OAuth2 access token。"""
        try:
            import jwt as pyjwt
            import time
            import aiohttp

            now = int(time.time())
            payload = {
                "iss": creds.get("client_email", ""),
                "scope": "https://www.googleapis.com/auth/spreadsheets",
                "aud": "https://oauth2.googleapis.com/token",
                "iat": now,
                "exp": now + 3600,
            }
            private_key = creds.get("private_key", "")
            encoded = pyjwt.encode(payload, private_key, algorithm="RS256")

            async with aiohttp.ClientSession() as session:
                async with session.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                        "assertion": encoded,
                    },
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    data = await resp.json()
                    return data.get("access_token")
        except ImportError:
            return None
        except Exception:
            return None


# ── Notion ────────────────────────────────────────────────────────────────────

class NotionNode(NodeType):
    """Notion 数据库读写节点。"""

    description = NodeTypeDescription(
        name="notion",
        display_name="Notion",
        description="Read or create pages in Notion databases",
        icon="FileText",
        group="document",
        color="#000000",
        subtitle='{{ $parameter.operation }}',
        properties=[
            NodeProperty(
                name="apiKey",
                display_name="Notion API Key",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="ntn_xxx or secret_xxx",
                description="Notion integration token",
            ),
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="queryDatabase",
                no_data_expression=True,
                options=[
                    PropertyOption("Query Database", "queryDatabase", "Query pages from a Notion database"),
                    PropertyOption("Create Page",    "createPage",    "Create a new page in a database"),
                    PropertyOption("Update Page",    "updatePage",    "Update properties of an existing page"),
                    PropertyOption("Get Page",       "getPage",       "Get a page by ID"),
                ],
            ),
            NodeProperty(
                name="databaseId",
                display_name="Database ID",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
                display_options=DisplayOptions(show={"operation": ["queryDatabase", "createPage"]}),
            ),
            NodeProperty(
                name="pageId",
                display_name="Page ID",
                type=PropertyType.STRING,
                default="",
                placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
                display_options=DisplayOptions(show={"operation": ["updatePage", "getPage"]}),
            ),
            NodeProperty(
                name="filterJson",
                display_name="Filter (JSON)",
                type=PropertyType.JSON,
                default="{}",
                description="Notion database filter object",
                display_options=DisplayOptions(show={"operation": ["queryDatabase"]}),
            ),
            NodeProperty(
                name="sorts",
                display_name="Sorts (JSON)",
                type=PropertyType.JSON,
                default="[]",
                description='e.g. [{"property":"Name","direction":"ascending"}]',
                display_options=DisplayOptions(show={"operation": ["queryDatabase"]}),
            ),
            NodeProperty(
                name="properties",
                display_name="Properties (JSON)",
                type=PropertyType.JSON,
                default="{}",
                description="Notion page properties object for create/update",
                display_options=DisplayOptions(show={"operation": ["createPage", "updatePage"]}),
            ),
            NodeProperty(
                name="maxResults",
                display_name="Max Results",
                type=PropertyType.NUMBER,
                default=100,
                type_options=TypeOptions(min_value=1, max_value=1000),
                display_options=DisplayOptions(show={"operation": ["queryDatabase"]}),
            ),
        ],
    )

    _NOTION_API = "https://api.notion.com/v1"
    _NOTION_VERSION = "2022-06-28"

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        p = node.parameters
        api_key = p.get("apiKey", "")
        operation = p.get("operation", "queryDatabase")

        if not api_key:
            return NodeOutput(items=[{"success": False, "error": "API Key is required"}])

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Notion-Version": self._NOTION_VERSION,
        }

        try:
            async with aiohttp.ClientSession() as session:
                if operation == "queryDatabase":
                    return await self._query_database(session, headers, p)
                elif operation == "createPage":
                    return await self._create_page(session, headers, p)
                elif operation == "updatePage":
                    return await self._update_page(session, headers, p)
                elif operation == "getPage":
                    return await self._get_page(session, headers, p)
                else:
                    return NodeOutput(items=[{"success": False, "error": f"Unknown operation: {operation}"}])
        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])

    async def _query_database(self, session, headers: dict, p: dict) -> NodeOutput:
        db_id = p.get("databaseId", "")
        max_results = int(p.get("maxResults", 100) or 100)

        filter_raw = p.get("filterJson", "{}")
        filter_obj = _json.loads(filter_raw) if isinstance(filter_raw, str) else filter_raw

        sorts_raw = p.get("sorts", "[]")
        sorts_obj = _json.loads(sorts_raw) if isinstance(sorts_raw, str) else sorts_raw

        body: dict[str, Any] = {"page_size": min(max_results, 100)}
        if filter_obj and filter_obj != {}:
            body["filter"] = filter_obj
        if sorts_obj and sorts_obj != []:
            body["sorts"] = sorts_obj

        url = f"{self._NOTION_API}/databases/{db_id}/query"
        all_pages: list[dict] = []

        while True:
            async with session.post(url, json=body, headers=headers,
                                   timeout=aiohttp.ClientTimeout(total=30)) as resp:
                data = await resp.json()
                if resp.status != 200:
                    return NodeOutput(items=[{"success": False, "error": data.get("message", str(data))}])

                results = data.get("results", [])
                for page in results:
                    flat = self._flatten_page(page)
                    all_pages.append(flat)

                if len(all_pages) >= max_results or not data.get("has_more"):
                    break
                body["start_cursor"] = data.get("next_cursor")

        return NodeOutput(items=all_pages[:max_results] if all_pages else [{"_empty": True, "count": 0}])

    async def _create_page(self, session, headers: dict, p: dict) -> NodeOutput:
        db_id = p.get("databaseId", "")
        props_raw = p.get("properties", "{}")
        props = _json.loads(props_raw) if isinstance(props_raw, str) else props_raw

        body = {"parent": {"database_id": db_id}, "properties": props}
        url = f"{self._NOTION_API}/pages"

        async with session.post(url, json=body, headers=headers,
                               timeout=aiohttp.ClientTimeout(total=30)) as resp:
            data = await resp.json()
            if resp.status != 200:
                return NodeOutput(items=[{"success": False, "error": data.get("message", str(data))}])
            return NodeOutput(items=[{"success": True, "pageId": data.get("id"), "url": data.get("url")}])

    async def _update_page(self, session, headers: dict, p: dict) -> NodeOutput:
        page_id = p.get("pageId", "")
        props_raw = p.get("properties", "{}")
        props = _json.loads(props_raw) if isinstance(props_raw, str) else props_raw

        url = f"{self._NOTION_API}/pages/{page_id}"
        async with session.patch(url, json={"properties": props}, headers=headers,
                                timeout=aiohttp.ClientTimeout(total=30)) as resp:
            data = await resp.json()
            if resp.status != 200:
                return NodeOutput(items=[{"success": False, "error": data.get("message", str(data))}])
            return NodeOutput(items=[{"success": True, "pageId": data.get("id"), "url": data.get("url")}])

    async def _get_page(self, session, headers: dict, p: dict) -> NodeOutput:
        page_id = p.get("pageId", "")
        url = f"{self._NOTION_API}/pages/{page_id}"
        async with session.get(url, headers=headers,
                              timeout=aiohttp.ClientTimeout(total=30)) as resp:
            data = await resp.json()
            if resp.status != 200:
                return NodeOutput(items=[{"success": False, "error": data.get("message", str(data))}])
            return NodeOutput(items=[self._flatten_page(data)])

    @staticmethod
    def _flatten_page(page: dict) -> dict:
        """将 Notion page 对象扁平化为简单 dict。"""
        flat: dict[str, Any] = {
            "id": page.get("id", ""),
            "url": page.get("url", ""),
            "created_time": page.get("created_time", ""),
            "last_edited_time": page.get("last_edited_time", ""),
        }
        props = page.get("properties", {})
        for name, prop in props.items():
            prop_type = prop.get("type", "")
            if prop_type == "title":
                texts = prop.get("title", [])
                flat[name] = "".join(t.get("plain_text", "") for t in texts)
            elif prop_type == "rich_text":
                texts = prop.get("rich_text", [])
                flat[name] = "".join(t.get("plain_text", "") for t in texts)
            elif prop_type == "number":
                flat[name] = prop.get("number")
            elif prop_type == "select":
                sel = prop.get("select")
                flat[name] = sel.get("name", "") if sel else ""
            elif prop_type == "multi_select":
                flat[name] = [s.get("name", "") for s in prop.get("multi_select", [])]
            elif prop_type == "date":
                d = prop.get("date")
                flat[name] = d.get("start", "") if d else ""
            elif prop_type == "checkbox":
                flat[name] = prop.get("checkbox", False)
            elif prop_type == "url":
                flat[name] = prop.get("url", "")
            elif prop_type == "email":
                flat[name] = prop.get("email", "")
            elif prop_type == "status":
                s = prop.get("status")
                flat[name] = s.get("name", "") if s else ""
            else:
                flat[name] = prop.get(prop_type)
        return flat


# ── 飞书多维表格 ──────────────────────────────────────────────────────────────

class FeishuDocNode(NodeType):
    """飞书多维表格（Bitable）读写节点。"""

    description = NodeTypeDescription(
        name="feishuDoc",
        display_name="Feishu Bitable (飞书多维表格)",
        description="Read or write records in Feishu Bitable (多维表格)",
        icon="Table",
        group="document",
        color="#3370FF",
        subtitle='{{ $parameter.operation }}',
        properties=[
            NodeProperty(
                name="appToken",
                display_name="App Token / Tenant Token",
                type=PropertyType.STRING,
                default="",
                required=True,
                description="Feishu app access_token or tenant_access_token",
            ),
            NodeProperty(
                name="operation",
                display_name="Operation",
                type=PropertyType.OPTIONS,
                default="listRecords",
                no_data_expression=True,
                options=[
                    PropertyOption("List Records",  "listRecords",  "List records from a bitable"),
                    PropertyOption("Create Record", "createRecord", "Create a new record"),
                    PropertyOption("Update Record", "updateRecord", "Update an existing record"),
                ],
            ),
            NodeProperty(
                name="bitableAppToken",
                display_name="Bitable App Token",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="bascnXXXXXX",
                description="The app_token of the bitable (from URL)",
            ),
            NodeProperty(
                name="tableId",
                display_name="Table ID",
                type=PropertyType.STRING,
                default="",
                required=True,
                placeholder="tblXXXXXX",
            ),
            NodeProperty(
                name="recordId",
                display_name="Record ID",
                type=PropertyType.STRING,
                default="",
                placeholder="recXXXXXX",
                display_options=DisplayOptions(show={"operation": ["updateRecord"]}),
            ),
            NodeProperty(
                name="fields",
                display_name="Fields (JSON)",
                type=PropertyType.JSON,
                default="{}",
                description='Record fields, e.g. {"Name": "test", "Status": "Done"}',
                display_options=DisplayOptions(show={"operation": ["createRecord", "updateRecord"]}),
            ),
            NodeProperty(
                name="pageSize",
                display_name="Page Size",
                type=PropertyType.NUMBER,
                default=100,
                type_options=TypeOptions(min_value=1, max_value=500),
                display_options=DisplayOptions(show={"operation": ["listRecords"]}),
            ),
        ],
    )

    _BASE_URL = "https://open.feishu.cn/open-apis/bitable/v1/apps"

    async def execute(self, node: WorkflowNode, inputs: list[dict], context: ExecutionContext) -> NodeOutput:
        import aiohttp

        p = node.parameters
        token = p.get("appToken", "")
        operation = p.get("operation", "listRecords")
        bitable_app = p.get("bitableAppToken", "")
        table_id = p.get("tableId", "")

        if not token:
            return NodeOutput(items=[{"success": False, "error": "App Token is required"}])

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        try:
            async with aiohttp.ClientSession() as session:
                if operation == "listRecords":
                    page_size = int(p.get("pageSize", 100) or 100)
                    url = f"{self._BASE_URL}/{bitable_app}/tables/{table_id}/records?page_size={page_size}"
                    async with session.get(url, headers=headers,
                                          timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        data = await resp.json()
                        if data.get("code", -1) != 0:
                            return NodeOutput(items=[{"success": False, "error": data.get("msg", str(data))}])
                        records = data.get("data", {}).get("items", [])
                        items = []
                        for rec in records:
                            flat = {"record_id": rec.get("record_id", "")}
                            flat.update(rec.get("fields", {}))
                            items.append(flat)
                        return NodeOutput(items=items if items else [{"_empty": True, "count": 0}])

                elif operation == "createRecord":
                    fields_raw = p.get("fields", "{}")
                    fields = _json.loads(fields_raw) if isinstance(fields_raw, str) else fields_raw
                    url = f"{self._BASE_URL}/{bitable_app}/tables/{table_id}/records"
                    async with session.post(url, json={"fields": fields}, headers=headers,
                                           timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        data = await resp.json()
                        if data.get("code", -1) != 0:
                            return NodeOutput(items=[{"success": False, "error": data.get("msg", str(data))}])
                        record = data.get("data", {}).get("record", {})
                        return NodeOutput(items=[{
                            "success": True,
                            "record_id": record.get("record_id", ""),
                            "fields": record.get("fields", {}),
                        }])

                else:  # updateRecord
                    record_id = p.get("recordId", "")
                    fields_raw = p.get("fields", "{}")
                    fields = _json.loads(fields_raw) if isinstance(fields_raw, str) else fields_raw
                    url = f"{self._BASE_URL}/{bitable_app}/tables/{table_id}/records/{record_id}"
                    async with session.put(url, json={"fields": fields}, headers=headers,
                                          timeout=aiohttp.ClientTimeout(total=30)) as resp:
                        data = await resp.json()
                        if data.get("code", -1) != 0:
                            return NodeOutput(items=[{"success": False, "error": data.get("msg", str(data))}])
                        record = data.get("data", {}).get("record", {})
                        return NodeOutput(items=[{
                            "success": True,
                            "record_id": record.get("record_id", ""),
                            "fields": record.get("fields", {}),
                        }])

        except Exception as e:
            return NodeOutput(items=[{"success": False, "error": str(e)}])
