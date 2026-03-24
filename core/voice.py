"""
AgentForge — 语音转写模块

faster-whisper 本地 ASR + LLM 口语润色。
"""

from __future__ import annotations

import asyncio
import logging

logger = logging.getLogger(__name__)

# ── 单例 WhisperModel（懒加载）──────────────────────────────

_model = None
_model_lock = asyncio.Lock()


async def _get_model():
    global _model
    if _model is not None:
        return _model
    async with _model_lock:
        if _model is not None:
            return _model
        logger.info("正在加载 faster-whisper base 模型 (首次加载需下载 ~150MB)...")
        loop = asyncio.get_event_loop()
        _model = await loop.run_in_executor(None, _load_model)
        logger.info("faster-whisper 模型加载完成")
        return _model


def _load_model():
    from faster_whisper import WhisperModel
    return WhisperModel("base", device="cpu", compute_type="int8")


# ── 音频转写 ────────────────────────────────────────────────

def _run_transcribe(model, audio_path: str) -> str:
    """直接用 faster-whisper 转写音频（内置 PyAV 解码，支持 webm/opus/mp3/wav）。"""
    segments, _info = model.transcribe(
        audio_path,
        language="zh",
        beam_size=5,
        vad_filter=True,
    )
    return "".join(seg.text for seg in segments).strip()


async def transcribe_audio(audio_path: str) -> str:
    """
    对音频文件执行 ASR 转写，返回原始文本。

    faster-whisper 通过 PyAV 直接解码，支持 webm/opus/mp3/wav 等格式，
    无需额外安装 ffmpeg。
    """
    loop = asyncio.get_event_loop()
    model = await _get_model()
    text = await loop.run_in_executor(None, _run_transcribe, model, audio_path)
    logger.info("ASR 转写完成: %d 字", len(text))
    return text


# ── LLM 口语润色 ────────────────────────────────────────────

_REFINE_SYSTEM = """你是一个语音转文字后处理器。用户通过语音输入了以下中文内容。
请清理它：去除口头禅和填充词（嗯、那个、就是说等），修正语法，提取核心意图，
输出一句简洁的指令或问题。只返回清理后的文本，不要加任何解释。
如果原文已经很简洁，直接原样返回。"""


async def refine_transcript(llm_client, raw_text: str) -> str:
    """用 LLM 将口语化的转写结果润色为简洁意图。"""
    if not raw_text or len(raw_text.strip()) <= 3:
        return raw_text.strip()

    try:
        resp = await llm_client.chat(
            "tier1",
            system=_REFINE_SYSTEM,
            messages=[{"role": "user", "content": raw_text}],
            temperature=0.3,
            max_tokens=512,
        )
        cleaned = resp.content.strip()
        if cleaned:
            logger.info("LLM 润色: '%s' -> '%s'", raw_text[:50], cleaned[:50])
            return cleaned
        return raw_text.strip()
    except Exception as e:
        logger.warning("LLM 润色失败，返回原始文本: %s", e)
        return raw_text.strip()
