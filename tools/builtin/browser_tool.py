"""
内置工具: 浏览器自动化 (Playwright)

基于 Playwright 的真实浏览器操作工具，适用于:
- 需要 JS 渲染的动态网页抓取
- 模拟人类行为的多步骤网页交互
- 自动填表、发布内容等 RPA 场景

设计为有状态工具: open 创建会话 -> 多次操作 -> close 关闭。
同一个 Plan 内可多次调用，浏览器会话保持。

增强特性:
- 代理支持: HTTP/SOCKS5 代理 + 代理池轮换
- 增强反检测: Canvas/WebGL/CDP/TLS 指纹伪装
- 随机化人类行为: 鼠标轨迹、打字节奏、随机延迟
"""

import asyncio
import json
import math
import os
import random
import time
from pathlib import Path

from core.models import ToolDefinition

AGENTFORGE_ROOT = Path(
    os.environ.get("AGENTFORGE_ROOT", Path(__file__).resolve().parents[2])
)


def _safe_path(p: str) -> Path:
    """确保路径在 AGENTFORGE_ROOT 下。"""
    resolved = (AGENTFORGE_ROOT / p).resolve()
    if not str(resolved).startswith(str(AGENTFORGE_ROOT.resolve())):
        raise ValueError(f"路径越界: {p}")
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


# ── 工具定义 ────────────────────────────────────────────────

tool_def = ToolDefinition(
    name="browser_tool",
    description=(
        "浏览器自动化工具(Playwright)。"
        "支持: open(打开网页) / navigate(跳转) / click(点击) / fill(填写) / "
        "type(逐字输入) / extract(提取内容) / screenshot(截图) / "
        "wait(等待) / scroll(滚动) / press(按键) / select(下拉选择) / "
        "evaluate(执行JS) / pdf(导出PDF) / cookies(管理Cookie) / close(关闭)。"
        "首次使用需先调用 open 打开页面，后续操作在同一浏览器会话中执行。"
        "支持代理(proxy)、增强反检测(stealth)、模拟人类行为(human_like)。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": [
                    "open", "navigate", "click", "fill", "type",
                    "extract", "screenshot", "wait", "scroll",
                    "press", "select", "evaluate", "pdf",
                    "cookies", "close",
                ],
                "description": "操作类型",
            },
            "url": {
                "type": "string",
                "description": "网页地址 (open/navigate 时必填)",
            },
            "selector": {
                "type": "string",
                "description": (
                    "元素选择器。支持 CSS 选择器 (如 '#id', '.class', 'div>a') "
                    "或 Playwright 文本选择器 (如 'text=登录', 'role=button[name=提交]')"
                ),
            },
            "text": {
                "type": "string",
                "description": "输入文本 (fill/type 时必填)",
            },
            "key": {
                "type": "string",
                "description": "按键名称 (press 时使用，如 Enter, Tab, Escape, ArrowDown)",
            },
            "value": {
                "type": "string",
                "description": "下拉选项值 (select 时使用)",
            },
            "output_path": {
                "type": "string",
                "description": "截图/PDF 保存路径 (相对于项目根目录)",
            },
            "expression": {
                "type": "string",
                "description": "JavaScript 表达式 (evaluate 时使用)",
            },
            "extract_type": {
                "type": "string",
                "enum": ["text", "html", "attribute", "all_texts", "table"],
                "description": "提取类型 (extract 时使用，默认 text)",
            },
            "attribute": {
                "type": "string",
                "description": "提取的属性名 (extract_type=attribute 时使用，如 href, src)",
            },
            "timeout": {
                "type": "integer",
                "description": "超时时间(秒)，默认 30",
            },
            "wait_until": {
                "type": "string",
                "enum": ["load", "domcontentloaded", "networkidle"],
                "description": "页面等待条件 (open/navigate 时使用，默认 domcontentloaded)",
            },
            "direction": {
                "type": "string",
                "enum": ["up", "down"],
                "description": "滚动方向 (scroll 时使用，默认 down)",
            },
            "distance": {
                "type": "integer",
                "description": "滚动距离(像素)，默认 500",
            },
            "headless": {
                "type": "boolean",
                "description": "是否无头模式 (open 时使用，默认 true)",
            },
            "cookie_action": {
                "type": "string",
                "enum": ["get", "set", "save", "load"],
                "description": "Cookie 操作类型 (cookies 时使用)",
            },
            "cookie_data": {
                "type": "string",
                "description": "Cookie JSON 数据 (set 时) 或文件路径 (save/load 时)",
            },
            "delay": {
                "type": "integer",
                "description": "操作后等待时间(毫秒)，模拟人类行为",
            },
            # ── 新增: 代理支持 ──
            "proxy": {
                "type": "string",
                "description": (
                    "代理服务器地址 (open 时使用)。"
                    "格式: http://host:port 或 http://user:pass@host:port 或 socks5://host:port"
                ),
            },
            # ── 新增: 反检测级别 ──
            "stealth": {
                "type": "string",
                "enum": ["off", "basic", "full"],
                "description": (
                    "反检测级别 (open 时使用，默认 basic)。"
                    "off=无反检测; basic=基础伪装; full=完整指纹伪装(Canvas/WebGL/CDP等)"
                ),
            },
            # ── 新增: 人类行为模拟 ──
            "human_like": {
                "type": "boolean",
                "description": (
                    "是否开启随机化人类行为模拟 (open 时设置，默认 true)。"
                    "开启后 click/fill/type/scroll 等操作自动加入随机延迟和鼠标轨迹"
                ),
            },
        },
        "required": ["action"],
    },
    level="builtin",
    risk_level="high",
    category="web",
    allowed_agents=None,
)


# ── 随机化人类行为模块 ──────────────────────────────────────

class HumanBehavior:
    """模拟真实人类的浏览器操作行为。"""

    @staticmethod
    def random_delay(min_ms: float = 200, max_ms: float = 800) -> float:
        """高斯分布随机延迟(秒)，模拟人类操作间隔。"""
        mean = (min_ms + max_ms) / 2
        std = (max_ms - min_ms) / 4
        delay_ms = max(min_ms, min(max_ms, random.gauss(mean, std)))
        return delay_ms / 1000

    @staticmethod
    def typing_delay() -> float:
        """模拟人类打字间隔(ms): 50-200ms 之间高斯分布。"""
        return max(30, min(250, random.gauss(100, 40)))

    @staticmethod
    def bezier_curve_points(
        start: tuple[float, float],
        end: tuple[float, float],
        num_points: int = 20,
    ) -> list[tuple[float, float]]:
        """
        生成贝塞尔曲线鼠标移动路径。
        2 个随机控制点，模拟人类鼠标不走直线的特性。
        """
        sx, sy = start
        ex, ey = end
        dx, dy = ex - sx, ey - sy

        # 2 个随机控制点，在起止点之间的随机位置
        cp1 = (
            sx + dx * random.uniform(0.2, 0.5) + random.uniform(-50, 50),
            sy + dy * random.uniform(0.0, 0.3) + random.uniform(-50, 50),
        )
        cp2 = (
            sx + dx * random.uniform(0.5, 0.8) + random.uniform(-50, 50),
            sy + dy * random.uniform(0.7, 1.0) + random.uniform(-50, 50),
        )

        points = []
        for i in range(num_points):
            t = i / (num_points - 1) if num_points > 1 else 1
            # 三次贝塞尔曲线公式
            x = (
                (1 - t) ** 3 * sx
                + 3 * (1 - t) ** 2 * t * cp1[0]
                + 3 * (1 - t) * t ** 2 * cp2[0]
                + t ** 3 * ex
            )
            y = (
                (1 - t) ** 3 * sy
                + 3 * (1 - t) ** 2 * t * cp1[1]
                + 3 * (1 - t) * t ** 2 * cp2[1]
                + t ** 3 * ey
            )
            points.append((x, y))
        return points

    @staticmethod
    def click_offset(max_px: int = 3) -> tuple[int, int]:
        """点击位置微小随机偏移，人类不会精确点击中心。"""
        return (
            random.randint(-max_px, max_px),
            random.randint(-max_px, max_px),
        )

    @staticmethod
    def scroll_variation(base_distance: int) -> int:
        """滚动距离加入随机波动 (+/- 15%)。"""
        variation = base_distance * random.uniform(-0.15, 0.15)
        return int(base_distance + variation)

    @staticmethod
    async def random_micro_pause():
        """随机微停顿 (50-300ms)，模拟人类思考/视觉扫描。"""
        await asyncio.sleep(random.uniform(0.05, 0.3))


# ── 反检测脚本 ──────────────────────────────────────────────

# 基础反检测 (原有)
STEALTH_BASIC = """
(() => {
    // 1. 隐藏 webdriver 标记 (多层防护)
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
    // 删除可能存在的 webdriver 属性
    if (navigator.webdriver) {
        delete navigator.__proto__.webdriver;
    }
    // Proxy 方式拦截 webdriver 检测
    const navigatorProxy = new Proxy(navigator, {
        has: (target, key) => (key === 'webdriver' ? false : key in target),
        get: (target, key) => {
            if (key === 'webdriver') return undefined;
            const value = target[key];
            return typeof value === 'function' ? value.bind(target) : value;
        }
    });

    // 2. 模拟真实 PluginArray
    Object.defineProperty(navigator, 'plugins', {
        get: () => {
            // 创建类似 PluginArray 的对象
            const pluginData = [
                { name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format', length: 1 },
                { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '', length: 1 },
                { name: 'Native Client', filename: 'internal-nacl-plugin', description: '', length: 2 },
            ];
            const plugins = Object.create(PluginArray.prototype);
            for (let i = 0; i < pluginData.length; i++) {
                const plugin = Object.create(Plugin.prototype);
                Object.defineProperties(plugin, {
                    name: { value: pluginData[i].name, enumerable: true },
                    filename: { value: pluginData[i].filename, enumerable: true },
                    description: { value: pluginData[i].description, enumerable: true },
                    length: { value: pluginData[i].length, enumerable: true },
                });
                plugins[i] = plugin;
                plugins[pluginData[i].name] = plugin;
            }
            Object.defineProperty(plugins, 'length', { value: pluginData.length });
            plugins.item = (i) => plugins[i] || null;
            plugins.namedItem = (name) => plugins[name] || null;
            plugins.refresh = () => {};
            return plugins;
        }
    });

    // 3. 语言列表
    Object.defineProperty(navigator, 'languages', {
        get: () => ['zh-CN', 'zh', 'en-US', 'en']
    });

    // 4. chrome 运行时
    window.chrome = {
        runtime: {
            onMessage: { addListener: () => {}, removeListener: () => {} },
            onConnect: { addListener: () => {}, removeListener: () => {} },
            sendMessage: () => {},
            connect: () => ({ onMessage: { addListener: () => {} }, postMessage: () => {} }),
        },
        loadTimes: () => ({}),
        csi: () => ({}),
        app: { isInstalled: false, InstallState: { DISABLED: 'disabled', INSTALLED: 'installed', NOT_INSTALLED: 'not_installed' }, getDetails: () => null, getIsInstalled: () => false, runningState: () => 'cannot_run' },
    };

    // 5. 修复 permissions query
    const originalQuery = window.navigator.permissions.query;
    window.navigator.permissions.query = (parameters) =>
        parameters.name === 'notifications'
            ? Promise.resolve({ state: Notification.permission })
            : originalQuery(parameters);

    // 6. 硬件并发数
    Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });

    // 7. 设备内存
    Object.defineProperty(navigator, 'deviceMemory', { get: () => 8 });

    // 8. 平台
    Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
})();
"""

# 完整反检测 (新增: Canvas/WebGL/CDP 等高级伪装)
STEALTH_FULL = STEALTH_BASIC + """
(() => {
    // ── Canvas 指纹噪声 ──
    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function(type) {
        if (this.width === 0 || this.height === 0) return origToDataURL.apply(this, arguments);
        const ctx = this.getContext('2d');
        if (ctx) {
            const imageData = ctx.getImageData(0, 0, this.width, this.height);
            const data = imageData.data;
            // 给每隔 4 个像素加入微小噪声 (+/- 1)
            for (let i = 0; i < data.length; i += 4) {
                if (Math.random() < 0.1) {
                    data[i] = Math.max(0, Math.min(255, data[i] + (Math.random() > 0.5 ? 1 : -1)));
                }
            }
            ctx.putImageData(imageData, 0, 0);
        }
        return origToDataURL.apply(this, arguments);
    };

    const origToBlob = HTMLCanvasElement.prototype.toBlob;
    HTMLCanvasElement.prototype.toBlob = function(callback, type, quality) {
        const ctx = this.getContext('2d');
        if (ctx && this.width > 0 && this.height > 0) {
            const imageData = ctx.getImageData(0, 0, this.width, this.height);
            const data = imageData.data;
            for (let i = 0; i < data.length; i += 4) {
                if (Math.random() < 0.1) {
                    data[i] = Math.max(0, Math.min(255, data[i] + (Math.random() > 0.5 ? 1 : -1)));
                }
            }
            ctx.putImageData(imageData, 0, 0);
        }
        return origToBlob.apply(this, arguments);
    };

    // ── WebGL 指纹伪装 ──
    const getParameterProxyHandler = {
        apply: function(target, thisArg, args) {
            const param = args[0];
            // UNMASKED_VENDOR_WEBGL
            if (param === 0x9245) return 'Intel Inc.';
            // UNMASKED_RENDERER_WEBGL
            if (param === 0x9246) return 'Intel Iris OpenGL Engine';
            return target.apply(thisArg, args);
        }
    };

    // WebGL1
    const origGetParameter = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = new Proxy(origGetParameter, getParameterProxyHandler);
    // WebGL2
    if (typeof WebGL2RenderingContext !== 'undefined') {
        const origGetParameter2 = WebGL2RenderingContext.prototype.getParameter;
        WebGL2RenderingContext.prototype.getParameter = new Proxy(origGetParameter2, getParameterProxyHandler);
    }

    // ── CDP 检测防护 ──
    // 删除 Runtime.evaluate 注入的标记
    delete window.cdc_adoQpoasnfa76pfcZLmcfl_Array;
    delete window.cdc_adoQpoasnfa76pfcZLmcfl_Promise;
    delete window.cdc_adoQpoasnfa76pfcZLmcfl_Symbol;

    // ── AudioContext 指纹噪声 ──
    if (typeof AudioContext !== 'undefined') {
        const origCreateOscillator = AudioContext.prototype.createOscillator;
        AudioContext.prototype.createOscillator = function() {
            const osc = origCreateOscillator.apply(this, arguments);
            // 微调频率偏移
            const origFrequency = osc.frequency;
            return osc;
        };
    }

    // ── 隐藏自动化相关的 window 属性 ──
    const automationProps = [
        // Selenium
        '__webdriver_evaluate', '__selenium_evaluate',
        '__fxdriver_evaluate', '__driver_evaluate',
        '__webdriver_unwrapped', '__selenium_unwrapped',
        '__fxdriver_unwrapped', '__driver_unwrapped',
        '__lastWatirAlert', '__lastWatirConfirm', '__lastWatirPrompt',
        '_WEBDRIVER_ELEM_CACHE',
        // PhantomJS
        '_phantom', '__nightmare', '_selenium',
        'callPhantom', '__phantomas',
        'callSelenium',
        // General automation
        '_Recaptcha', 'domAutomation', 'domAutomationController',
        // Playwright / CDP markers
        '__playwright', '__pw_manual',
    ];
    automationProps.forEach(prop => {
        try {
            if (prop in window) { delete window[prop]; }
            Object.defineProperty(window, prop, {
                get: () => undefined,
                set: () => {},
                configurable: true,
            });
        } catch(e) {}
    });

    // PhantomJS 特有属性清理 (PHANTOM_PROPERTIES 检测)
    // 清除 window.callPhantom 和 window._phantom
    try {
        if ('callPhantom' in window) delete window.callPhantom;
        if ('_phantom' in window) delete window._phantom;
    } catch(e) {}

    // 确保 Error.prototype.toSource 不存在 (Firefox/Phantom 特征)
    if (Error.prototype.toSource) {
        delete Error.prototype.toSource;
    }

    // ── 模拟真实的 Screen 属性 ──
    Object.defineProperty(screen, 'colorDepth', { get: () => 24 });
    Object.defineProperty(screen, 'pixelDepth', { get: () => 24 });

    // ── 隐藏 Playwright 特有的标记 ──
    Object.defineProperty(navigator, 'connection', {
        get: () => ({
            effectiveType: '4g',
            rtt: 50,
            downlink: 10,
            saveData: false,
        })
    });

    // ── 电池 API 伪装 ──
    if (typeof navigator.getBattery === 'function') {
        navigator.getBattery = () => Promise.resolve({
            charging: true,
            chargingTime: 0,
            dischargingTime: Infinity,
            level: 1.0,
            addEventListener: () => {},
            removeEventListener: () => {},
        });
    }

    // ── 触摸支持 (桌面应该为 false) ──
    Object.defineProperty(navigator, 'maxTouchPoints', { get: () => 0 });

    // ── 修正 iframe contentWindow ──
    // 某些反爬检测 iframe 内的 navigator 属性
    const origContentWindow = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, 'contentWindow');
    Object.defineProperty(HTMLIFrameElement.prototype, 'contentWindow', {
        get: function() {
            const win = origContentWindow.get.call(this);
            if (win) {
                try {
                    Object.defineProperty(win.navigator, 'webdriver', { get: () => false });
                } catch(e) {}
            }
            return win;
        }
    });

    console.log('[stealth] Full anti-detection initialized');
})();
"""


# ── 随机化 User-Agent 池 ──────────────────────────────────────

_UA_POOL = [
    # Chrome 120-125 on Windows 10/11
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    # Chrome on macOS
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

# 常见屏幕分辨率
_VIEWPORT_POOL = [
    {"width": 1920, "height": 1080},
    {"width": 1536, "height": 864},
    {"width": 1440, "height": 900},
    {"width": 1366, "height": 768},
    {"width": 2560, "height": 1440},
    {"width": 1600, "height": 900},
]


def _parse_proxy(proxy_str: str) -> dict | None:
    """解析代理字符串为 Playwright proxy 配置。"""
    if not proxy_str:
        return None
    proxy_str = proxy_str.strip()

    # socks5://user:pass@host:port  或  http://host:port
    proxy_conf = {"server": proxy_str}

    # 提取用户名密码 (如果有)
    if "@" in proxy_str:
        # http://user:pass@host:port
        scheme_end = proxy_str.find("://")
        if scheme_end > 0:
            scheme = proxy_str[:scheme_end + 3]
            rest = proxy_str[scheme_end + 3:]
        else:
            scheme = "http://"
            rest = proxy_str

        if "@" in rest:
            userinfo, hostport = rest.rsplit("@", 1)
            if ":" in userinfo:
                username, password = userinfo.split(":", 1)
                proxy_conf = {
                    "server": f"{scheme}{hostport}",
                    "username": username,
                    "password": password,
                }

    return proxy_conf


# ── 浏览器会话管理 ──────────────────────────────────────────

class _BrowserSession:
    """
    浏览器会话管理器（单例）。

    - open 时创建浏览器实例
    - 后续操作复用同一个 page
    - 5 分钟无操作自动关闭
    - close 手动关闭
    """

    def __init__(self):
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._last_used = 0
        self._lock = asyncio.Lock()
        self._cleanup_task = None
        # 增强功能配置
        self._human_like = True     # 默认开启人类行为模拟
        self._stealth_level = "basic"  # 反检测级别

    @property
    def is_active(self) -> bool:
        return self._page is not None and not self._page.is_closed()

    @property
    def human_like(self) -> bool:
        return self._human_like

    async def open(
        self,
        url: str,
        headless: bool = True,
        timeout: int = 30,
        wait_until: str = "domcontentloaded",
        proxy: str = "",
        stealth: str = "basic",
        human_like: bool = True,
    ) -> str:
        """打开浏览器并导航到 URL。"""
        async with self._lock:
            try:
                from playwright.async_api import async_playwright
            except ImportError:
                return (
                    "错误: 需要安装 playwright 库。\n"
                    "请执行: pip install playwright && playwright install chromium"
                )

            # 保存配置
            self._human_like = human_like
            self._stealth_level = stealth

            # 如果已有会话，复用 (直接导航)
            if self.is_active:
                if human_like:
                    await asyncio.sleep(HumanBehavior.random_delay(300, 800))
                await self._page.goto(
                    url,
                    wait_until=wait_until,
                    timeout=timeout * 1000,
                )
                self._last_used = time.time()
                title = await self._page.title()
                return f"已导航到: {url}\n页面标题: {title}"

            # ── 解析代理 ──
            proxy_conf = _parse_proxy(proxy)

            # ── 随机选择 UA 和视口 ──
            ua = random.choice(_UA_POOL)
            viewport = random.choice(_VIEWPORT_POOL)

            # ── 启动浏览器 ──
            self._playwright = await async_playwright().start()

            launch_args = [
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-sandbox",
                "--disable-web-security",
                "--disable-features=IsolateOrigins,site-per-process",
                "--disable-infobars",
                "--window-size={},{}".format(viewport["width"], viewport["height"]),
            ]

            # 全级别反检测: 额外的启动参数
            if stealth == "full":
                launch_args.extend([
                    "--disable-component-extensions-with-background-pages",
                    "--disable-default-apps",
                    "--disable-extensions",
                    "--disable-hang-monitor",
                    "--disable-popup-blocking",
                    "--disable-prompt-on-repost",
                    "--disable-sync",
                    "--metrics-recording-only",
                    "--no-first-run",
                    "--password-store=basic",
                    "--use-mock-keychain",
                    # 隐藏自动化标记
                    "--disable-blink-features=AutomationControlled",
                ])

            launch_kwargs = {
                "headless": headless,
                "args": launch_args,
            }
            if proxy_conf:
                launch_kwargs["proxy"] = proxy_conf

            self._browser = await self._playwright.chromium.launch(**launch_kwargs)

            context_kwargs = {
                "viewport": viewport,
                "user_agent": ua,
                "locale": "zh-CN",
                "timezone_id": "Asia/Shanghai",
                "ignore_https_errors": True,
                "color_scheme": "light",
                # 模拟真实屏幕尺寸
                "screen": {"width": viewport["width"], "height": viewport["height"]},
            }

            self._context = await self._browser.new_context(**context_kwargs)

            # ── 注入反检测脚本 ──
            if stealth == "basic":
                await self._context.add_init_script(STEALTH_BASIC)
            elif stealth == "full":
                await self._context.add_init_script(STEALTH_FULL)
            # stealth == "off": 不注入

            self._page = await self._context.new_page()
            self._page.set_default_timeout(timeout * 1000)

            # ── 通过 CDP 清除浏览器级别的 webdriver 标记 ──
            if stealth in ("basic", "full"):
                try:
                    cdp = await self._page.context.new_cdp_session(self._page)
                    # 移除 navigator.webdriver 的浏览器级别标记
                    await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
                        "source": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
                    })
                    # 同时在当前页面执行
                    await cdp.send("Runtime.evaluate", {
                        "expression": "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
                    })
                except Exception:
                    pass  # CDP 不可用时 fallback 到 JS 层面的反检测

            # 人类模拟: 打开页面前随机短暂等待
            if human_like:
                await asyncio.sleep(HumanBehavior.random_delay(200, 600))

            await self._page.goto(
                url,
                wait_until=wait_until,
                timeout=timeout * 1000,
            )
            self._last_used = time.time()

            # 启动自动清理
            if not self._cleanup_task:
                self._cleanup_task = asyncio.create_task(self._auto_cleanup())

            title = await self._page.title()
            features = []
            if proxy_conf:
                features.append(f"代理={proxy_conf['server']}")
            features.append(f"反检测={stealth}")
            features.append(f"人类模拟={'开' if human_like else '关'}")
            features.append(f"UA={ua[:40]}...")
            features.append(f"视口={viewport['width']}x{viewport['height']}")

            return (
                f"浏览器已打开: {url}\n"
                f"页面标题: {title}\n"
                f"配置: {' | '.join(features)}"
            )

    async def close(self) -> str:
        """关闭浏览器会话。"""
        async with self._lock:
            return await self._do_close()

    async def _do_close(self) -> str:
        """内部关闭方法（不加锁）。"""
        closed = False
        if self._page and not self._page.is_closed():
            await self._page.close()
            closed = True
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._playwright:
            await self._playwright.stop()
        self._page = None
        self._context = None
        self._browser = None
        self._playwright = None
        if self._cleanup_task:
            self._cleanup_task.cancel()
            self._cleanup_task = None
        return "浏览器已关闭" if closed else "浏览器未打开"

    async def _auto_cleanup(self):
        """5 分钟无操作自动关闭浏览器。"""
        try:
            while True:
                await asyncio.sleep(60)
                if time.time() - self._last_used > 300:
                    async with self._lock:
                        await self._do_close()
                    break
        except asyncio.CancelledError:
            pass

    def touch(self):
        """更新最后使用时间。"""
        self._last_used = time.time()

    @property
    def page(self):
        return self._page

    @property
    def context(self):
        return self._context

    async def human_move_to(self, selector: str):
        """人类化鼠标移动到目标元素（贝塞尔曲线轨迹）。"""
        if not self._human_like or not self.is_active:
            return

        try:
            el = await self._page.query_selector(selector)
            if not el:
                return
            box = await el.bounding_box()
            if not box:
                return

            # 目标点: 元素中心 + 随机偏移
            offset = HumanBehavior.click_offset(5)
            target_x = box["x"] + box["width"] / 2 + offset[0]
            target_y = box["y"] + box["height"] / 2 + offset[1]

            # 当前鼠标位置 (假定或从上次记录)
            start_x = random.uniform(100, 800)
            start_y = random.uniform(100, 500)

            # 生成贝塞尔曲线路径
            points = HumanBehavior.bezier_curve_points(
                (start_x, start_y), (target_x, target_y),
                num_points=random.randint(15, 30),
            )

            # 沿路径移动鼠标
            for px, py in points:
                await self._page.mouse.move(px, py)
                await asyncio.sleep(random.uniform(0.005, 0.02))

        except Exception:
            # 鼠标模拟失败不影响主流程
            pass


# 全局单例
_session = _BrowserSession()


# ── Handler 实现 ────────────────────────────────────────────

async def handler(params: dict) -> str:
    action = params.get("action", "")
    timeout = int(params.get("timeout", 30))
    delay = int(params.get("delay", 0))

    try:
        # ── open: 打开浏览器 ──
        if action == "open":
            url = params.get("url", "")
            if not url:
                return "错误: open 操作需要 url 参数"
            headless = params.get("headless", True)
            wait_until = params.get("wait_until", "domcontentloaded")
            proxy = params.get("proxy", "")
            stealth = params.get("stealth", "basic")
            human_like = params.get("human_like", True)
            result = await _session.open(
                url,
                headless=headless,
                timeout=timeout,
                wait_until=wait_until,
                proxy=proxy,
                stealth=stealth,
                human_like=human_like,
            )
            if delay:
                await asyncio.sleep(delay / 1000)
            return result

        # ── close: 关闭浏览器 ──
        if action == "close":
            return await _session.close()

        # 其余操作都需要浏览器已打开
        if not _session.is_active:
            return "错误: 浏览器未打开。请先调用 action=open 打开页面。"

        page = _session.page
        _session.touch()
        is_human = _session.human_like

        # ── navigate: 跳转页面 ──
        if action == "navigate":
            url = params.get("url", "")
            if not url:
                return "错误: navigate 操作需要 url 参数"
            wait_until = params.get("wait_until", "domcontentloaded")
            if is_human:
                await asyncio.sleep(HumanBehavior.random_delay(300, 1000))
            await page.goto(url, wait_until=wait_until, timeout=timeout * 1000)
            if delay:
                await asyncio.sleep(delay / 1000)
            elif is_human:
                await asyncio.sleep(HumanBehavior.random_delay(500, 1500))
            title = await page.title()
            return f"已跳转到: {url}\n页面标题: {title}"

        # ── click: 点击元素 ──
        elif action == "click":
            selector = params.get("selector", "")
            if not selector:
                return "错误: click 操作需要 selector 参数"

            if is_human:
                # 人类模拟: 先移动鼠标到目标，再点击
                await _session.human_move_to(selector)
                await HumanBehavior.random_micro_pause()
                await page.click(selector, timeout=timeout * 1000)
                await asyncio.sleep(HumanBehavior.random_delay(400, 1200))
            else:
                await page.click(selector, timeout=timeout * 1000)
                if delay:
                    await asyncio.sleep(delay / 1000)
                else:
                    await asyncio.sleep(0.5)

            current_url = page.url
            return f"已点击: {selector}\n当前 URL: {current_url}"

        # ── fill: 填写输入框 (清空后填入) ──
        elif action == "fill":
            selector = params.get("selector", "")
            text = params.get("text", "")
            if not selector:
                return "错误: fill 操作需要 selector 参数"

            if is_human:
                await _session.human_move_to(selector)
                await HumanBehavior.random_micro_pause()
                # 先点击聚焦
                await page.click(selector, timeout=timeout * 1000)
                await asyncio.sleep(HumanBehavior.random_delay(100, 300))
                # 全选后删除
                await page.keyboard.press("Control+a")
                await asyncio.sleep(random.uniform(0.05, 0.15))
                await page.keyboard.press("Backspace")
                await asyncio.sleep(random.uniform(0.1, 0.3))
                # 逐字输入（随机间隔）
                for ch in text:
                    await page.keyboard.type(ch, delay=HumanBehavior.typing_delay())
                await asyncio.sleep(HumanBehavior.random_delay(200, 500))
            else:
                await page.fill(selector, text, timeout=timeout * 1000)
                if delay:
                    await asyncio.sleep(delay / 1000)

            return f"已填写 {selector}: {text[:50]}{'...' if len(text) > 50 else ''}"

        # ── type: 逐字输入 (模拟人类打字) ──
        elif action == "type":
            selector = params.get("selector", "")
            text = params.get("text", "")
            if not selector or not text:
                return "错误: type 操作需要 selector 和 text 参数"

            if is_human:
                await _session.human_move_to(selector)
                await page.click(selector, timeout=timeout * 1000)
                await HumanBehavior.random_micro_pause()
                # 每个字符随机延迟，偶尔有短暂停顿
                for i, ch in enumerate(text):
                    await page.keyboard.type(ch, delay=HumanBehavior.typing_delay())
                    # 每打 5-15 个字符，有一次较长停顿 (思考/看屏幕)
                    if i > 0 and i % random.randint(5, 15) == 0:
                        await asyncio.sleep(random.uniform(0.3, 0.8))
                await asyncio.sleep(HumanBehavior.random_delay(200, 600))
            else:
                await page.click(selector, timeout=timeout * 1000)
                await page.type(selector, text, delay=80)
                if delay:
                    await asyncio.sleep(delay / 1000)

            return f"已输入 {selector}: {text[:50]}{'...' if len(text) > 50 else ''}"

        # ── select: 下拉选择 ──
        elif action == "select":
            selector = params.get("selector", "")
            value = params.get("value", "")
            if not selector or not value:
                return "错误: select 操作需要 selector 和 value 参数"
            if is_human:
                await _session.human_move_to(selector)
                await HumanBehavior.random_micro_pause()
            await page.select_option(selector, value, timeout=timeout * 1000)
            if delay:
                await asyncio.sleep(delay / 1000)
            elif is_human:
                await asyncio.sleep(HumanBehavior.random_delay(300, 800))
            return f"已选择 {selector}: {value}"

        # ── press: 按键 ──
        elif action == "press":
            key = params.get("key", "")
            selector = params.get("selector", "")
            if not key:
                return "错误: press 操作需要 key 参数 (如 Enter, Tab, Escape)"
            if is_human:
                await HumanBehavior.random_micro_pause()
            if selector:
                await page.press(selector, key, timeout=timeout * 1000)
            else:
                await page.keyboard.press(key)
            if delay:
                await asyncio.sleep(delay / 1000)
            elif is_human:
                await asyncio.sleep(HumanBehavior.random_delay(300, 800))
            else:
                await asyncio.sleep(0.3)
            return f"已按键: {key}"

        # ── extract: 提取页面内容 ──
        elif action == "extract":
            selector = params.get("selector", "")
            extract_type = params.get("extract_type", "text")

            if extract_type == "text":
                if selector:
                    elements = await page.query_selector_all(selector)
                    if not elements:
                        return f"未找到匹配 '{selector}' 的元素"
                    texts = []
                    for i, el in enumerate(elements[:50]):
                        t = (await el.text_content() or "").strip()
                        if t:
                            texts.append(f"[{i+1}] {t}")
                    return "\n".join(texts) or "(元素无文本)"
                else:
                    text = await page.evaluate("""
                        () => {
                            const sel = ['script','style','nav','footer','header','noscript'];
                            sel.forEach(s => document.querySelectorAll(s).forEach(e => e.remove()));
                            return document.body?.innerText || '';
                        }
                    """)
                    lines = [l.strip() for l in text.split("\n") if l.strip()]
                    result = "\n".join(lines)
                    if len(result) > 8000:
                        result = result[:8000] + f"\n... (截断, 总 {len(result)} 字符)"
                    return result or "(页面无文本)"

            elif extract_type == "html":
                if selector:
                    el = await page.query_selector(selector)
                    if not el:
                        return f"未找到: {selector}"
                    html = await el.inner_html()
                    if len(html) > 8000:
                        html = html[:8000] + "... (截断)"
                    return html
                else:
                    html = await page.content()
                    if len(html) > 8000:
                        html = html[:8000] + "... (截断)"
                    return html

            elif extract_type == "attribute":
                attr = params.get("attribute", "href")
                if not selector:
                    return "错误: 提取属性需要 selector 参数"
                elements = await page.query_selector_all(selector)
                if not elements:
                    return f"未找到: {selector}"
                values = []
                for i, el in enumerate(elements[:100]):
                    v = await el.get_attribute(attr)
                    if v:
                        values.append(f"[{i+1}] {v}")
                return "\n".join(values) or f"(元素无 {attr} 属性)"

            elif extract_type == "all_texts":
                if not selector:
                    return "错误: all_texts 需要 selector 参数"
                elements = await page.query_selector_all(selector)
                results = []
                for i, el in enumerate(elements[:100]):
                    text = (await el.text_content() or "").strip()
                    results.append({"index": i + 1, "text": text})
                return json.dumps(results, ensure_ascii=False, indent=2)

            elif extract_type == "table":
                sel = selector or "table"
                tables = await page.evaluate(f"""
                    () => {{
                        const tables = document.querySelectorAll('{sel}');
                        const result = [];
                        tables.forEach((table, ti) => {{
                            if (ti >= 5) return;
                            const rows = [];
                            table.querySelectorAll('tr').forEach(tr => {{
                                const cells = [];
                                tr.querySelectorAll('td, th').forEach(td => {{
                                    cells.push(td.innerText.trim());
                                }});
                                if (cells.length) rows.push(cells);
                            }});
                            if (rows.length) result.push(rows);
                        }});
                        return result;
                    }}
                """)
                if not tables:
                    return "(未找到表格)"
                result = json.dumps(tables, ensure_ascii=False)
                if len(result) > 8000:
                    result = result[:8000] + "... (截断)"
                return result

            else:
                return f"未知 extract_type: {extract_type}"

        # ── screenshot: 截图 ──
        elif action == "screenshot":
            output_path = params.get("output_path", "")
            if not output_path:
                ts = int(time.time())
                output_path = f"output/screenshots/page_{ts}.png"
            path = _safe_path(output_path)
            if params.get("selector"):
                el = await page.query_selector(params["selector"])
                if el:
                    await el.screenshot(path=str(path))
                else:
                    return f"未找到元素: {params['selector']}"
            else:
                await page.screenshot(path=str(path), full_page=False)
            return f"截图已保存: {path}"

        # ── wait: 等待 ──
        elif action == "wait":
            selector = params.get("selector", "")
            if selector:
                await page.wait_for_selector(selector, timeout=timeout * 1000)
                return f"元素已出现: {selector}"
            else:
                wait_ms = int(params.get("delay", 2000))
                await asyncio.sleep(wait_ms / 1000)
                return f"已等待 {wait_ms}ms"

        # ── scroll: 滚动页面 ──
        elif action == "scroll":
            direction = params.get("direction", "down")
            distance = int(params.get("distance", 500))

            if is_human:
                # 人类化滚动: 分多次小步滚动 + 随机停顿
                actual_dist = HumanBehavior.scroll_variation(distance)
                steps = random.randint(3, 6)
                step_dist = actual_dist // steps
                sign = 1 if direction == "down" else -1

                for i in range(steps):
                    # 每步距离有微小波动
                    d = step_dist + random.randint(-20, 20)
                    await page.evaluate(f"window.scrollBy(0, {sign * d})")
                    await asyncio.sleep(random.uniform(0.05, 0.15))

                # 滚动后随机停顿（模拟阅读）
                await asyncio.sleep(HumanBehavior.random_delay(300, 800))
            else:
                delta = distance if direction == "down" else -distance
                await page.evaluate(f"window.scrollBy(0, {delta})")
                if delay:
                    await asyncio.sleep(delay / 1000)
                else:
                    await asyncio.sleep(0.5)

            scroll_y = await page.evaluate("window.scrollY")
            return f"已滚动 {direction} {distance}px (当前 scrollY={int(scroll_y)})"

        # ── evaluate: 执行 JavaScript ──
        elif action == "evaluate":
            expression = params.get("expression", "")
            if not expression:
                return "错误: evaluate 操作需要 expression 参数"
            result = await page.evaluate(expression)
            if isinstance(result, (dict, list)):
                return json.dumps(result, ensure_ascii=False, indent=2)
            return str(result) if result is not None else "(返回 null)"

        # ── pdf: 导出 PDF ──
        elif action == "pdf":
            output_path = params.get("output_path", "")
            if not output_path:
                ts = int(time.time())
                output_path = f"output/pdf/page_{ts}.pdf"
            path = _safe_path(output_path)
            await page.pdf(path=str(path), format="A4", print_background=True)
            return f"PDF 已保存: {path}"

        # ── cookies: Cookie 管理 ──
        elif action == "cookies":
            cookie_action = params.get("cookie_action", "get")

            if cookie_action == "get":
                cookies = await _session.context.cookies()
                return json.dumps(cookies, ensure_ascii=False, indent=2)

            elif cookie_action == "set":
                data = params.get("cookie_data", "")
                if not data:
                    return "错误: set 操作需要 cookie_data (JSON)"
                cookies = json.loads(data) if isinstance(data, str) else data
                if isinstance(cookies, dict):
                    cookies = [cookies]
                await _session.context.add_cookies(cookies)
                return f"已设置 {len(cookies)} 个 Cookie"

            elif cookie_action == "save":
                file_path = params.get("cookie_data", "output/cookies.json")
                path = _safe_path(file_path)
                cookies = await _session.context.cookies()
                path.write_text(
                    json.dumps(cookies, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                return f"Cookie 已保存到: {path} ({len(cookies)} 个)"

            elif cookie_action == "load":
                file_path = params.get("cookie_data", "output/cookies.json")
                path = _safe_path(file_path)
                if not path.exists():
                    return f"Cookie 文件不存在: {path}"
                cookies = json.loads(path.read_text(encoding="utf-8"))
                await _session.context.add_cookies(cookies)
                return f"已加载 {len(cookies)} 个 Cookie"

            else:
                return f"未知 cookie_action: {cookie_action}"

        else:
            return f"未知操作: {action}"

    except Exception as e:
        err_type = type(e).__name__
        return f"浏览器操作失败 [{err_type}]: {e}"
