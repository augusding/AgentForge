#!/usr/bin/env bash
# AgentForge V3 — 安装脚本
set -e

echo "=========================================="
echo "  AgentForge V3 安装程序"
echo "=========================================="
echo ""

# 检查 Python 版本
check_python() {
    if command -v python3 &> /dev/null; then
        PYTHON=python3
    elif command -v python &> /dev/null; then
        PYTHON=python
    else
        echo "[ERROR] 未找到 Python，请先安装 Python 3.11+"
        exit 1
    fi

    VERSION=$($PYTHON -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
    MAJOR=$($PYTHON -c "import sys; print(sys.version_info.major)")
    MINOR=$($PYTHON -c "import sys; print(sys.version_info.minor)")

    if [ "$MAJOR" -lt 3 ] || ([ "$MAJOR" -eq 3 ] && [ "$MINOR" -lt 11 ]); then
        echo "[ERROR] 需要 Python 3.11+，当前版本: $VERSION"
        exit 1
    fi

    echo "[OK] Python $VERSION ($PYTHON)"
}

# 安装依赖
install_deps() {
    echo ""
    echo "正在安装 Python 依赖..."
    $PYTHON -m pip install -r requirements.txt
    echo "[OK] 依赖安装完成"
}

# 创建目录
create_dirs() {
    echo ""
    echo "创建数据目录..."
    mkdir -p data/logs data/chroma
    echo "[OK] data/ 目录已创建"
}

# 复制 .env
setup_env() {
    echo ""
    if [ ! -f .env ]; then
        if [ -f .env.example ]; then
            cp .env.example .env
            echo "[OK] 已创建 .env 文件 (从 .env.example 复制)"
        else
            echo "[WARN] 未找到 .env.example，请手动创建 .env"
        fi
    else
        echo "[OK] .env 已存在，跳过"
    fi
}

# 运行
check_python
install_deps
create_dirs
setup_env

echo ""
echo "=========================================="
echo "  安装完成！"
echo "=========================================="
echo ""
echo "下一步:"
echo "  1. 编辑 .env 文件，填入 API Key:"
echo "     - ANTHROPIC_API_KEY (必需)"
echo "     - DEEPSEEK_API_KEY (可选)"
echo "     - DASHSCOPE_API_KEY (可选)"
echo ""
echo "  2. 初始化项目:"
echo "     python forge.py init --profile ecommerce"
echo ""
echo "  3. 运行健康检查:"
echo "     python forge.py doctor"
echo ""
echo "  4. 开始使用:"
echo "     python forge.py chat"
echo "     python forge.py mission \"分析本月销售数据\""
echo ""
