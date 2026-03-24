"""
AgentForge V3 — 沙箱执行器

在子进程中安全执行动态生成的代码，带资源限制。
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class SandboxResult:
    """沙箱执行结果。"""
    success: bool
    output: str
    error: str = ""
    exit_code: int = 0
    timed_out: bool = False


class Sandbox:
    """
    沙箱执行器。

    用法:
        sandbox = Sandbox(timeout=10, max_output_chars=5000)
        result = await sandbox.execute("print('hello')", test_input="")
    """

    def __init__(
        self,
        timeout: int = 10,
        max_output_chars: int = 5000,
    ):
        self.timeout = timeout
        self.max_output_chars = max_output_chars

    async def execute(
        self,
        code: str,
        test_input: str = "",
        timeout: int | None = None,
    ) -> SandboxResult:
        """
        在子进程中执行 Python 代码。

        Args:
            code: Python 代码
            test_input: 标准输入
            timeout: 超时秒数（覆盖默认值）

        Returns:
            SandboxResult
        """
        actual_timeout = timeout or self.timeout

        # 写入临时文件
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", delete=False, encoding="utf-8",
        ) as f:
            f.write(code)
            script_path = f.name

        try:
            # 工作目录设为 data/outputs/，生成的文件自动在可下载路径下
            _cwd = Path("data/outputs")
            _cwd.mkdir(parents=True, exist_ok=True)
            proc = await asyncio.create_subprocess_exec(
                sys.executable, script_path,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(_cwd),
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(input=test_input.encode("utf-8") if test_input else None),
                    timeout=actual_timeout,
                )

                stdout_str = stdout.decode("utf-8", errors="replace")[:self.max_output_chars]
                stderr_str = stderr.decode("utf-8", errors="replace")[:self.max_output_chars]

                return SandboxResult(
                    success=(proc.returncode == 0),
                    output=stdout_str,
                    error=stderr_str,
                    exit_code=proc.returncode or 0,
                )

            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                return SandboxResult(
                    success=False,
                    output="",
                    error=f"执行超时 ({actual_timeout}s)",
                    exit_code=-1,
                    timed_out=True,
                )

        except Exception as e:
            return SandboxResult(
                success=False,
                output="",
                error=f"沙箱异常: {e}",
                exit_code=-1,
            )
        finally:
            try:
                Path(script_path).unlink(missing_ok=True)
            except Exception:
                pass

    def validate_code(self, code: str, max_lines: int = 200) -> tuple[bool, str]:
        """
        静态安全扫描代码。

        V6.4: max_lines 从 50 提升至 200（Agent 生成的数据处理代码常超 50 行）。
        允许 open() 用于文件读写（Agent 需要生成文件给用户），但禁止访问系统路径。

        检查:
        - 行数限制
        - 危险系统调用（os.system, subprocess, shutil.rmtree 等）
        - 危险函数（eval, exec, __import__）
        - 系统路径访问

        Returns:
            (安全, 原因)
        """
        lines = code.strip().split("\n")

        # 行数限制
        if len(lines) > max_lines:
            return False, f"代码行数 {len(lines)} 超过限制 {max_lines}"

        # 危险模式 — 禁止系统级操作
        dangerous_patterns = [
            ("os.system", "禁止调用 os.system"),
            ("subprocess", "禁止使用 subprocess"),
            ("shutil.rmtree", "禁止调用 shutil.rmtree"),
            ("os.remove", "禁止调用 os.remove"),
            ("os.unlink", "禁止调用 os.unlink"),
            ("__import__", "禁止使用 __import__"),
            ("eval(", "禁止使用 eval"),
            ("exec(", "禁止使用 exec"),
            ("socket", "禁止使用 socket"),
        ]

        for pattern, reason in dangerous_patterns:
            if pattern in code:
                return False, reason

        # 禁止访问系统敏感路径
        sensitive_paths = ["/etc", "/usr", "/bin", "/sbin", "/var", "/root",
                           "C:\\Windows", "C:\\Program Files"]
        for sp in sensitive_paths:
            if sp in code:
                return False, f"禁止访问系统路径: {sp}"

        return True, ""
