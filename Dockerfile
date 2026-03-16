# AgentForge V3 — Docker 镜像
FROM python:3.11-slim

LABEL maintainer="Rocky" \
      description="AgentForge V3 — AI 多智能体协作引擎"

WORKDIR /app

# 系统依赖 — chromadb 和其他包需要编译工具
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        gcc g++ python3-dev build-essential && \
    rm -rf /var/lib/apt/lists/*

# Python 依赖（先装依赖，利用 Docker 缓存层）
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip -i https://pypi.tuna.tsinghua.edu.cn/simple && \
    pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 复制项目
COPY . .

# 创建数据目录
RUN mkdir -p data/logs data/chroma

# 端口: API(8080) + WebSocket(8765)
EXPOSE 8080 8765

# 环境变量
ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

# 默认命令: 启动所有服务
CMD ["python", "forge.py", "serve"]
