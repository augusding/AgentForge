"""
知识库文件元数据存储。

ChromaDB 只存文本块，不跟踪文件级信息（id, name, size, type 等）。
本模块用一个 JSON 文件记录文件级元数据，供 API 返回 KnowledgeFile 对象。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class KnowledgeMetaStore:
    """轻量 JSON 持久化的文件元数据注册表。"""

    def __init__(self, meta_path: str | Path):
        self._path = Path(meta_path)
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self):
        if self._path.exists():
            try:
                self._data = json.loads(self._path.read_text(encoding="utf-8"))
            except Exception as e:
                logger.warning("Failed to load knowledge metadata: %s", e)
                self._data = {}

    def _save(self):
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def add(
        self,
        file_id: str,
        name: str,
        file_size: int,
        file_type: str,
        category: str,
        chunk_count: int,
        status: str,
        stored_path: str,
        position_ids: list[str] | None = None,
        scope_tags: list[str] | None = None,
    ) -> dict:
        now = datetime.now().isoformat()
        entry = {
            "id": file_id,
            "name": name,
            "file_type": file_type,
            "file_size": file_size,
            "category": category,
            "chunk_count": chunk_count,
            "index_status": status,
            "created_at": now,
            "updated_at": now,
            "last_indexed_at": now if status == "indexed" else None,
            "stored_path": stored_path,
            "position_ids": position_ids or [],
            "scope_tags": scope_tags or [],
        }
        self._data[file_id] = entry
        self._save()
        return entry

    def remove(self, file_id: str) -> Optional[dict]:
        entry = self._data.pop(file_id, None)
        if entry is not None:
            self._save()
        return entry

    def get(self, file_id: str) -> Optional[dict]:
        return self._data.get(file_id)

    def update(self, file_id: str, updates: dict) -> Optional[dict]:
        """更新文件元数据的指定字段。"""
        entry = self._data.get(file_id)
        if not entry:
            return None
        allowed = {"category", "position_ids", "scope_tags", "index_status", "chunk_count"}
        for k, v in updates.items():
            if k in allowed:
                entry[k] = v
        entry["updated_at"] = datetime.now().isoformat()
        self._save()
        return entry

    def list_all(self) -> list[dict]:
        return sorted(
            self._data.values(),
            key=lambda x: x.get("created_at", ""),
            reverse=True,
        )

    def list_for_position(self, position_id: str) -> list[dict]:
        """获取某岗位可访问的文件（岗位专属 + 全局无岗位限制的）。"""
        results = []
        for entry in self._data.values():
            pids = entry.get("position_ids", [])
            if not pids or position_id in pids:
                results.append(entry)
        return sorted(results, key=lambda x: x.get("created_at", ""), reverse=True)

    def list_by_scope_tags(self, tags: list[str]) -> list[dict]:
        """获取匹配任意 scope_tag 的文件。"""
        tag_set = set(tags)
        results = []
        for entry in self._data.values():
            entry_tags = set(entry.get("scope_tags", []))
            if not entry_tags or entry_tags & tag_set:
                results.append(entry)
        return sorted(results, key=lambda x: x.get("created_at", ""), reverse=True)

    def get_file_ids_by_scope(self, scope_tags: list[str], position_id: str = "") -> list[str]:
        """获取匹配岗位或 scope_tags 的文件 ID 列表（用于 RAG 过滤）。"""
        tag_set = set(scope_tags) if scope_tags else set()
        result = []
        for fid, entry in self._data.items():
            pids = entry.get("position_ids", [])
            etags = set(entry.get("scope_tags", []))
            # 全局文件（无岗位限制）或岗位匹配或标签匹配
            if not pids and not etags:
                result.append(fid)
            elif position_id and position_id in pids:
                result.append(fid)
            elif tag_set and etags & tag_set:
                result.append(fid)
        return result
