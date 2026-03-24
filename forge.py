"""
AgentForge V3 — 主入口 CLI

使用 typer + rich 构建命令行界面。
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

# 修复 Windows 终端 GBK 编码问题
if sys.platform == "win32":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

import asyncio

import typer
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.tree import Tree

# 确保项目根目录在 sys.path 中
ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.config_loader import ConfigLoader

app = typer.Typer(
    name="forge",
    help="AgentForge V3 — AI 多智能体协作引擎",
    add_completion=False,
)
console = Console(force_terminal=True)

# ── 子命令组 ──────────────────────────────────────────────

config_app = typer.Typer(help="配置管理")
agents_app = typer.Typer(help="Agent 管理")
squads_app = typer.Typer(help="小队管理")
stats_app = typer.Typer(help="统计与可观测性")
memory_app = typer.Typer(help="记忆管理")
knowledge_app = typer.Typer(help="知识库管理")
heartbeat_app = typer.Typer(help="定时任务管理")
profile_app = typer.Typer(help="Profile 管理")

app.add_typer(config_app, name="config")
app.add_typer(agents_app, name="agents")
app.add_typer(squads_app, name="squads")
app.add_typer(stats_app, name="stats")
app.add_typer(memory_app, name="memory")
app.add_typer(knowledge_app, name="knowledge")
app.add_typer(heartbeat_app, name="heartbeat")
app.add_typer(profile_app, name="profile")


def _get_loader() -> ConfigLoader:
    """获取 ConfigLoader 实例。"""
    return ConfigLoader(ROOT_DIR)


# ── 根命令 ────────────────────────────────────────────────

@app.callback(invoke_without_command=True)
def main(ctx: typer.Context):
    """AgentForge V3 — AI 多智能体协作引擎"""
    if ctx.invoked_subcommand is None:
        console.print(
            Panel(
                "[bold cyan]AgentForge V3[/bold cyan]\n"
                "AI 多智能体协作引擎\n\n"
                "使用 [green]forge --help[/green] 查看所有命令",
                title="AgentForge",
                border_style="blue",
            )
        )


# ── config 子命令 ─────────────────────────────────────────

@config_app.command("show")
def config_show():
    """显示当前全局配置。"""
    loader = _get_loader()
    cfg = loader.load_forge_config()

    table = Table(title="AgentForge 全局配置", show_header=True, header_style="bold magenta")
    table.add_column("配置项", style="cyan")
    table.add_column("值", style="green")

    table.add_row("名称", cfg.name)
    table.add_row("版本", cfg.version)
    table.add_row("所有者", cfg.owner)
    table.add_row("语言", cfg.language)

    # LLM providers
    providers = cfg.llm.get("providers", {})
    table.add_row("LLM 提供商", ", ".join(providers.keys()) if providers else "无")

    # Routing
    routing = cfg.llm.get("routing", {})
    table.add_row("简单任务模型", str(routing.get("simple_tasks", "")))
    table.add_row("标准任务模型", str(routing.get("standard_tasks", "")))
    table.add_row("复杂任务模型", str(routing.get("complex_tasks", "")))

    # Budget
    budget = cfg.llm.get("budget", {})
    table.add_row("日Token上限", str(budget.get("daily_limit", "")))

    # Active profile
    active = loader.detect_active_profile()
    table.add_row("活跃 Profile", active or "无")

    # Channels
    channels = cfg.channels
    enabled_channels = [k for k, v in channels.items() if isinstance(v, dict) and v.get("enabled")]
    table.add_row("已启用通道", ", ".join(enabled_channels) if enabled_channels else "无")

    # API Keys status
    api_keys = loader.resolve_api_keys(cfg)
    key_status = []
    for provider, keys in api_keys.items():
        status = f"{provider}: {len(keys)} key(s)" if keys else f"{provider}: [red]未配置[/red]"
        key_status.append(status)
    table.add_row("API Keys", ", ".join(key_status) if key_status else "无")

    console.print(table)

    # 列出可用 Profiles
    profiles = loader.list_profiles()
    if profiles:
        console.print(f"\n可用 Profiles: [cyan]{', '.join(profiles)}[/cyan]")


# ── agents 子命令 ─────────────────────────────────────────

@agents_app.command("list")
def agents_list(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile 名称"),
):
    """列出当前 Profile 的所有 Agent。"""
    loader = _get_loader()
    profile_name = profile or loader.detect_active_profile()
    if not profile_name:
        console.print("[red]错误: 未找到可用的 Profile，请用 --profile 指定[/red]")
        raise typer.Exit(1)

    try:
        bundle = loader.load_profile(profile_name)
    except FileNotFoundError as e:
        console.print(f"[red]错误: {e}[/red]")
        raise typer.Exit(1)

    if not bundle.agents:
        console.print(f"[yellow]Profile '{profile_name}' 中没有定义 Agent[/yellow]")
        return

    table = Table(
        title=f"Agent 列表 -- {profile_name}",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("ID", style="cyan")
    table.add_column("名称", style="green")
    table.add_column("Soul Core", style="white", max_width=50)
    table.add_column("小队", style="yellow")
    table.add_column("模型", style="blue")
    table.add_column("权限", style="red", justify="center")

    for agent in bundle.agents:
        table.add_row(
            agent.agent_id,
            agent.name,
            agent.soul_core[:50],
            agent.squad,
            agent.llm.get("default_model", ""),
            str(agent.capabilities.get("permission_level", "")),
        )

    console.print(table)
    console.print(f"\n共 [cyan]{len(bundle.agents)}[/cyan] 个 Agent")


@agents_app.command("show")
def agents_show(
    agent_id: str = typer.Argument(help="Agent ID"),
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile 名称"),
):
    """显示单个 Agent 的详细信息。"""
    loader = _get_loader()
    profile_name = profile or loader.detect_active_profile()
    if not profile_name:
        console.print("[red]错误: 未找到可用的 Profile[/red]")
        raise typer.Exit(1)

    try:
        bundle = loader.load_profile(profile_name)
    except FileNotFoundError as e:
        console.print(f"[red]错误: {e}[/red]")
        raise typer.Exit(1)

    agent = bundle.get_agent(agent_id)
    if not agent:
        console.print(f"[red]错误: Agent '{agent_id}' 不存在[/red]")
        raise typer.Exit(1)

    console.print(Panel(f"[bold]{agent.name}[/bold] ({agent.agent_id})", border_style="cyan"))

    table = Table(show_header=False, box=None, padding=(0, 2))
    table.add_column("字段", style="cyan")
    table.add_column("内容")

    table.add_row("Soul Core", agent.soul_core)
    table.add_row("Soul Interface", agent.soul_interface.strip())
    table.add_row("小队", agent.squad)
    table.add_row("默认模型", agent.llm.get("default_model", ""))
    table.add_row("复杂模型", agent.llm.get("complex_model", "N/A"))
    table.add_row("Temperature", str(agent.llm.get("temperature", "")))
    table.add_row("权限等级", str(agent.capabilities.get("permission_level", "")))
    table.add_row("可委派", str(agent.capabilities.get("can_delegate", False)))
    tools = agent.capabilities.get("tools", [])
    table.add_row("工具", ", ".join(tools) if tools else "无")
    access = agent.capabilities.get("can_access_agents", [])
    table.add_row("可访问Agent", ", ".join(access) if access else "无")
    table.add_row("短期记忆上限", str(agent.memory.get("max_short_term", "")))

    console.print(table)

    # Soul Full
    if agent.soul_full:
        console.print(Panel(agent.soul_full.strip(), title="Soul Full", border_style="dim"))


# ── squads 子命令 ─────────────────────────────────────────

@squads_app.command("list")
def squads_list(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile 名称"),
):
    """列出当前 Profile 的所有小队。"""
    loader = _get_loader()
    profile_name = profile or loader.detect_active_profile()
    if not profile_name:
        console.print("[red]错误: 未找到可用的 Profile，请用 --profile 指定[/red]")
        raise typer.Exit(1)

    try:
        bundle = loader.load_profile(profile_name)
    except FileNotFoundError as e:
        console.print(f"[red]错误: {e}[/red]")
        raise typer.Exit(1)

    if not bundle.squads:
        console.print(f"[yellow]Profile '{profile_name}' 中没有定义小队[/yellow]")
        return

    table = Table(
        title=f"小队列表 -- {profile_name}",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("ID", style="cyan")
    table.add_column("名称", style="green")
    table.add_column("Lead", style="yellow")
    table.add_column("成员", style="white")
    table.add_column("KPI", style="red")

    for squad in bundle.squads:
        table.add_row(
            squad.squad_id,
            squad.name,
            squad.lead,
            ", ".join(squad.members),
            squad.kpi,
        )

    console.print(table)
    console.print(f"\n共 [cyan]{len(bundle.squads)}[/cyan] 个小队")


@squads_app.command("show")
def squads_show(
    squad_id: str = typer.Argument(help="小队 ID"),
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile 名称"),
):
    """显示单个小队的详细信息及其成员。"""
    loader = _get_loader()
    profile_name = profile or loader.detect_active_profile()
    if not profile_name:
        console.print("[red]错误: 未找到可用的 Profile[/red]")
        raise typer.Exit(1)

    try:
        bundle = loader.load_profile(profile_name)
    except FileNotFoundError as e:
        console.print(f"[red]错误: {e}[/red]")
        raise typer.Exit(1)

    squad = bundle.get_squad(squad_id)
    if not squad:
        console.print(f"[red]错误: 小队 '{squad_id}' 不存在[/red]")
        raise typer.Exit(1)

    console.print(Panel(f"[bold]{squad.name}[/bold] ({squad.squad_id})", border_style="cyan"))
    console.print(f"Lead: [yellow]{squad.lead}[/yellow]")
    console.print(f"KPI: {squad.kpi}")

    # 显示成员树
    tree = Tree(f"[cyan]{squad.name}[/cyan] 成员")
    agents = bundle.get_squad_agents(squad_id)
    for agent in agents:
        label = f"[yellow]{agent.agent_id}[/yellow] - {agent.name}"
        if agent.agent_id == squad.lead:
            label += " [bold magenta](Lead)[/bold magenta]"
        tree.add(label)

    console.print(tree)


# ── version 命令 ──────────────────────────────────────────

@app.command("version")
def version():
    """显示版本信息。"""
    console.print("[bold cyan]AgentForge[/bold cyan] v3.0.0")


# ── doctor 命令 ───────────────────────────────────────────

@app.command("doctor")
def doctor():
    """健康检查：验证项目配置和依赖。"""
    console.print(Panel("[bold]AgentForge 健康检查[/bold]", border_style="blue"))

    loader = _get_loader()
    checks: list[tuple[str, bool, str]] = []

    # 检查 config/forge.yaml
    config_path = ROOT_DIR / "config" / "forge.yaml"
    checks.append(("config/forge.yaml", config_path.exists(), "全局配置文件"))

    # 尝试加载 ForgeConfig
    try:
        cfg = loader.load_forge_config()
        checks.append(("配置解析", True, f"v{cfg.version} by {cfg.owner}"))
    except Exception as e:
        checks.append(("配置解析", False, str(e)))

    # 检查 profiles
    profiles = loader.list_profiles()
    checks.append(("Profile 配置", len(profiles) > 0, f"找到: {', '.join(profiles) if profiles else '无'}"))

    # 验证每个 Profile 可正常加载
    for pname in profiles:
        try:
            bundle = loader.load_profile(pname)
            info = f"{len(bundle.agents)} agents, {len(bundle.squads)} squads, {len(bundle.workflows)} workflows"
            checks.append((f"  Profile: {pname}", True, info))
        except Exception as e:
            checks.append((f"  Profile: {pname}", False, str(e)))

    # 检查 data 目录
    data_dir = ROOT_DIR / "data"
    checks.append(("data/ 目录", data_dir.exists(), "运行时数据目录"))

    # 检查关键依赖
    deps = {"yaml": "pyyaml", "rich": "rich", "typer": "typer", "httpx": "httpx", "dotenv": "python-dotenv"}
    for module, package in deps.items():
        try:
            __import__(module)
            checks.append((f"依赖: {package}", True, "已安装"))
        except ImportError:
            checks.append((f"依赖: {package}", False, "未安装"))

    # API Keys
    if cfg:
        api_keys = loader.resolve_api_keys(cfg)
        for provider, keys in api_keys.items():
            if keys:
                checks.append((f"API Key: {provider}", True, f"{len(keys)} key(s) 已配置"))
            else:
                checks.append((f"API Key: {provider}", False, "未配置 (在 .env 中设置)"))

    table = Table(show_header=True, header_style="bold")
    table.add_column("检查项", style="cyan")
    table.add_column("状态", justify="center")
    table.add_column("说明", style="dim")

    for name, ok, desc in checks:
        status = "[green]OK[/green]" if ok else "[red]FAIL[/red]"
        table.add_row(name, status, desc)

    console.print(table)

    passed = sum(1 for _, ok, _ in checks if ok)
    total = len(checks)
    if passed == total:
        console.print(f"\n[bold green]全部 {total} 项检查通过！[/bold green]")
    else:
        console.print(f"\n[bold yellow]{passed}/{total} 项通过，请根据提示修复。[/bold yellow]")


# ── 运行时初始化辅助 ──────────────────────────────────

def _init_runtime(
    profile_name: str | None = None,
    agent_id: str | None = None,
):
    """
    初始化 Agent 运行时所需的全部组件。

    Returns:
        (AgentRuntime, MissionRouter, ProfileBundle)
    """
    from core.agent import AgentRuntime
    from core.llm import ResilientLLMClient
    from core.router import MissionRouter
    from guardrails.budget import BudgetGuard
    from memory.store import MemoryStore
    from observability.token_tracker import TokenTracker

    loader = _get_loader()
    forge_cfg = loader.load_forge_config()

    # 加载 Profile
    pname = profile_name or loader.detect_active_profile()
    if not pname:
        console.print("[red]错误: 未找到可用的 Profile[/red]")
        raise typer.Exit(1)

    try:
        bundle = loader.load_profile(pname)
    except FileNotFoundError as e:
        console.print(f"[red]错误: {e}[/red]")
        raise typer.Exit(1)

    # 确定 Agent
    target_agent_id = agent_id or "ceo"
    agent_cfg = bundle.get_agent(target_agent_id)
    if not agent_cfg:
        console.print(f"[red]错误: Agent '{target_agent_id}' 不存在[/red]")
        raise typer.Exit(1)

    # 初始化基础组件
    db_path = str(ROOT_DIR / "data" / "memories.db")
    tracker_path = str(ROOT_DIR / "data" / "token_usage.db")

    tracker = TokenTracker(tracker_path)
    budget = BudgetGuard(forge_cfg, tracker)
    llm_client = ResilientLLMClient(forge_cfg, tracker, budget)
    memory_store = MemoryStore(db_path)

    # 可选: 向量检索（仅在 chromadb 可用时）
    memory_retriever = None
    try:
        from memory.retriever import MemoryRetriever
        chroma_dir = str(ROOT_DIR / "data" / "chroma")
        memory_retriever = MemoryRetriever(chroma_dir)
    except Exception:
        pass

    runtime = AgentRuntime(
        agent_config=agent_cfg,
        forge_config=forge_cfg,
        llm_client=llm_client,
        memory_store=memory_store,
        memory_retriever=memory_retriever,
        profile_bundle=bundle,
    )

    router = MissionRouter(bundle, default_agent=target_agent_id)

    return runtime, router, bundle


async def _async_execute(runtime, mission):
    """异步执行任务的包装器。"""
    if runtime.memory_store:
        await runtime.memory_store.init()
    return await runtime.execute(mission)


def _run_mission(instruction: str, agent_id: str | None, profile: str | None):
    """执行一次任务并输出结果。"""
    runtime, router, bundle = _init_runtime(profile_name=profile, agent_id=agent_id)

    # 如果指定了 agent_id，强制路由
    mission = router.route(instruction, force_agent=agent_id)

    # 显示路由信息
    route_desc = router.describe_route(mission)
    console.print(f"[dim]路由: {route_desc}  |  Mission: {mission.id}[/dim]")

    # 如果路由到了不同的 Agent，需要切换 runtime
    if mission.target_agent and mission.target_agent != runtime.config.agent_id:
        runtime, _, _ = _init_runtime(profile_name=profile, agent_id=mission.target_agent)

    console.print()

    # 执行
    result = asyncio.run(_async_execute(runtime, mission))

    # 显示结果
    if result.status == "completed":
        console.print(Panel(
            Markdown(result.content),
            title=f"[green]{runtime.config.name}[/green]",
            border_style="green",
        ))
    else:
        console.print(Panel(
            result.content,
            title=f"[red]{result.status}[/red]",
            border_style="red",
        ))

    # 统计
    console.print(
        f"[dim]Tokens: {result.tokens_used}  |  "
        f"Model: {result.model_used}  |  "
        f"Duration: {result.duration:.1f}s  |  "
        f"Steps: {len(result.results)}[/dim]"
    )

    return result


# ── chat 命令 ──────────────────────────────────────────

@app.command("chat")
def chat(
    agent: str = typer.Option(None, "--agent", "-a", help="指定 Agent ID"),
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile 名称"),
):
    """交互式对话模式。"""
    runtime, router, bundle = _init_runtime(profile_name=profile, agent_id=agent)

    agent_name = runtime.config.name
    agent_id = runtime.config.agent_id

    console.print(Panel(
        f"[bold cyan]AgentForge Chat[/bold cyan]\n\n"
        f"当前 Agent: [yellow]{agent_name}[/yellow] ({agent_id})\n"
        f"输入消息开始对话，输入 [green]/quit[/green] 退出\n"
        f"输入 [green]@agent_id 消息[/green] 可切换 Agent",
        border_style="blue",
    ))

    while True:
        try:
            user_input = console.input(f"\n[bold green]You>[/bold green] ")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]再见！[/dim]")
            break

        user_input = user_input.strip()
        if not user_input:
            continue
        if user_input.lower() in ("/quit", "/exit", "/q"):
            console.print("[dim]再见！[/dim]")
            break
        if user_input.lower() == "/help":
            console.print(
                "[cyan]/quit[/cyan] - 退出\n"
                "[cyan]@agent_id 消息[/cyan] - 指定 Agent 执行\n"
                "[cyan]/agents[/cyan] - 列出可用 Agent"
            )
            continue
        if user_input.lower() == "/agents":
            for a in bundle.agents:
                marker = " <--" if a.agent_id == agent_id else ""
                console.print(f"  [cyan]{a.agent_id}[/cyan] - {a.name}{marker}")
            continue

        # 路由
        mission = router.route(user_input, force_agent=None)

        # 如果路由到了不同的 Agent，创建对应 runtime
        current_runtime = runtime
        if mission.target_agent and mission.target_agent != agent_id:
            try:
                current_runtime, _, _ = _init_runtime(
                    profile_name=profile, agent_id=mission.target_agent,
                )
            except SystemExit:
                console.print(f"[red]Agent '{mission.target_agent}' 不可用[/red]")
                continue

        route_desc = router.describe_route(mission)
        console.print(f"[dim]{route_desc}[/dim]")

        # 执行
        try:
            result = asyncio.run(_async_execute(current_runtime, mission))
        except Exception as e:
            console.print(f"[red]执行错误: {e}[/red]")
            continue

        # 显示结果
        target_name = current_runtime.config.name
        if result.status == "completed":
            console.print(f"\n[bold yellow]{target_name}>[/bold yellow]")
            console.print(Markdown(result.content))
        else:
            console.print(f"\n[red]{target_name} ({result.status})>[/red] {result.content}")

        console.print(
            f"[dim]tokens={result.tokens_used} model={result.model_used} "
            f"duration={result.duration:.1f}s[/dim]"
        )


# ── mission 命令 ───────────────────────────────────────

@app.command("mission")
def mission_cmd(
    instruction: str = typer.Argument(help="任务指令"),
    agent: str = typer.Option(None, "--agent", "-a", help="指定 Agent ID"),
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile 名称"),
):
    """执行一次性任务。"""
    _run_mission(instruction, agent_id=agent, profile=profile)


# ── stats 子命令 ─────────────────────────────────────────

def _get_stats_components():
    """初始化统计所需的组件。"""
    from observability.token_tracker import TokenTracker
    from observability.tracer import MissionTracer
    from observability.stats import StatsReporter

    db_path = str(ROOT_DIR / "data" / "token_usage.db")
    trace_db = str(ROOT_DIR / "data" / "traces.db")

    tracker = TokenTracker(db_path)
    tracer = MissionTracer(trace_db)
    reporter = StatsReporter(tracker, tracer)

    return tracker, tracer, reporter


@stats_app.callback(invoke_without_command=True)
def stats_default(ctx: typer.Context):
    """统计与可观测性。默认显示今日统计。"""
    if ctx.invoked_subcommand is None:
        stats_today()


@stats_app.command("today")
def stats_today():
    """显示今日统计。"""
    tracker, tracer, reporter = _get_stats_components()

    async def _run():
        return await reporter.daily_report()

    report = asyncio.run(_run())

    table = Table(title=f"AgentForge 日报 — {report['date']}", show_header=True, header_style="bold magenta")
    table.add_column("指标", style="cyan")
    table.add_column("值", style="green", justify="right")

    table.add_row("Token 总消耗", f"{report['tokens']['total']:,}")
    table.add_row("总成本", f"${report['cost']:.4f}")
    table.add_row("LLM 调用次数", str(report["calls"]))
    table.add_row("任务数", str(report["missions"]["total"]))
    table.add_row("总步骤数", str(report["missions"]["steps"]))
    table.add_row("重规划次数", str(report["missions"]["replans"]))

    savings = report.get("savings", {})
    if savings.get("ratio"):
        table.add_row("Token 节省率", f"{savings['ratio']:.1%}")

    console.print(table)

    # 按 Agent 展示
    by_agent = report["tokens"].get("by_agent", {})
    if by_agent:
        agent_table = Table(title="按 Agent", show_header=True, header_style="bold")
        agent_table.add_column("Agent", style="cyan")
        agent_table.add_column("Tokens", style="green", justify="right")
        for agent, tokens in sorted(by_agent.items(), key=lambda x: x[1], reverse=True):
            agent_table.add_row(agent, f"{tokens:,}")
        console.print(agent_table)

    # 按 Model 展示
    by_model = report["tokens"].get("by_model", {})
    if by_model:
        model_table = Table(title="按模型", show_header=True, header_style="bold")
        model_table.add_column("Model", style="cyan")
        model_table.add_column("Tokens", style="green", justify="right")
        for model, tokens in sorted(by_model.items(), key=lambda x: x[1], reverse=True):
            model_table.add_row(model, f"{tokens:,}")
        console.print(model_table)


@stats_app.command("week")
def stats_week():
    """显示本周统计。"""
    tracker, tracer, reporter = _get_stats_components()

    async def _run():
        return await reporter.weekly_report()

    report = asyncio.run(_run())

    table = Table(title=f"AgentForge 周报 — {report['period']}", show_header=True, header_style="bold magenta")
    table.add_column("指标", style="cyan")
    table.add_column("值", style="green", justify="right")

    totals = report["totals"]
    table.add_row("Token 总消耗", f"{totals['tokens']:,}")
    table.add_row("总成本", f"${totals['cost']:.4f}")
    table.add_row("LLM 调用次数", str(totals["calls"]))
    table.add_row("任务数", str(totals.get("missions", 0)))

    trends = report["trends"]
    table.add_row("日均 Tokens", f"{trends['avg_daily_tokens']:,}")
    table.add_row("日均成本", f"${trends['avg_daily_cost']:.4f}")
    table.add_row("趋势", trends["token_trend"])

    console.print(table)

    # 每日明细
    daily_table = Table(title="每日明细", show_header=True, header_style="bold")
    daily_table.add_column("日期", style="cyan")
    daily_table.add_column("Tokens", justify="right")
    daily_table.add_column("成本", justify="right")
    daily_table.add_column("调用", justify="right")

    for day in report["daily_breakdown"]:
        daily_table.add_row(
            day["date"],
            f"{day['tokens']['total']:,}",
            f"${day['cost']:.4f}",
            str(day["calls"]),
        )

    console.print(daily_table)


@stats_app.command("agent")
def stats_agent(
    agent_id: str = typer.Argument(help="Agent ID"),
):
    """显示指定 Agent 的统计。"""
    tracker, tracer, reporter = _get_stats_components()

    async def _run():
        return await tracker.get_agent_detail(agent_id)

    detail = asyncio.run(_run())

    table = Table(title=f"Agent 统计 — {agent_id}", show_header=True, header_style="bold magenta")
    table.add_column("指标", style="cyan")
    table.add_column("值", style="green", justify="right")

    table.add_row("日期", detail["date"])
    table.add_row("Token 消耗", f"{detail['tokens']:,}")
    table.add_row("成本", f"${detail['cost']:.4f}")
    table.add_row("调用次数", str(detail["calls"]))

    console.print(table)

    by_model = detail.get("by_model", {})
    if by_model:
        model_table = Table(title="按模型", show_header=True, header_style="bold")
        model_table.add_column("Model", style="cyan")
        model_table.add_column("Tokens", justify="right")
        model_table.add_column("成本", justify="right")
        model_table.add_column("调用", justify="right")
        for model, data in by_model.items():
            model_table.add_row(model, f"{data['tokens']:,}", f"${data['cost']:.4f}", str(data["calls"]))
        console.print(model_table)


@stats_app.command("ranking")
def stats_ranking(
    period: str = typer.Option("day", "--period", help="统计周期: day / week"),
):
    """Agent Token 消耗排行。"""
    tracker, tracer, reporter = _get_stats_components()

    async def _run():
        return await reporter.agent_ranking(period=period)

    ranking = asyncio.run(_run())

    if not ranking:
        console.print("[yellow]暂无排行数据[/yellow]")
        return

    table = Table(
        title=f"Agent 排行 ({period})",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("#", style="dim", justify="right")
    table.add_column("Agent", style="cyan")
    table.add_column("Tokens", style="green", justify="right")

    if period == "day":
        table.add_column("成本", justify="right")
        table.add_column("调用", justify="right")
        for item in ranking:
            table.add_row(
                str(item["rank"]),
                item["agent_id"],
                f"{item['tokens']:,}",
                f"${item.get('cost', 0):.4f}",
                str(item.get("calls", 0)),
            )
    else:
        table.add_column("活跃天数", justify="right")
        table.add_column("日均", justify="right")
        for item in ranking:
            table.add_row(
                str(item["rank"]),
                item["agent_id"],
                f"{item['tokens']:,}",
                str(item.get("days_active", 0)),
                f"{item.get('avg_daily_tokens', 0):,}",
            )

    console.print(table)


# ── trace 命令 ────────────────────────────────────────────

@app.command("trace")
def trace_cmd(
    mission_id: str = typer.Argument(None, help="Mission ID (留空列出最近任务)"),
    limit: int = typer.Option(10, "--limit", "-n", help="列表限制条数"),
):
    """查看 Mission 追踪链。"""
    from observability.tracer import MissionTracer

    tracer = MissionTracer(str(ROOT_DIR / "data" / "traces.db"))

    if not mission_id:
        # 列出最近 Mission
        async def _list():
            return await tracer.get_recent_missions(limit=limit)

        missions = asyncio.run(_list())

        if not missions:
            console.print("[yellow]暂无 Mission 记录[/yellow]")
            return

        table = Table(title="最近 Mission", show_header=True, header_style="bold magenta")
        table.add_column("Mission ID", style="cyan")
        table.add_column("指令", max_width=40)
        table.add_column("Agent", style="yellow")
        table.add_column("状态", style="green")
        table.add_column("步骤", justify="right")
        table.add_column("Tokens", justify="right")
        table.add_column("耗时", justify="right")

        for m in missions:
            status_style = "green" if m["status"] == "completed" else (
                "red" if m["status"] == "failed" else "yellow"
            )
            table.add_row(
                m["mission_id"],
                m["instruction"][:40],
                m["agent"],
                f"[{status_style}]{m['status']}[/{status_style}]",
                str(m["steps"]),
                f"{m['total_tokens']:,}",
                f"{m['total_duration']:.1f}s",
            )

        console.print(table)
        return

    # 显示具体 Mission 的追踪链
    async def _get():
        return await tracer.get_trace(mission_id)

    trace = asyncio.run(_get())

    if not trace:
        console.print(f"[red]Mission '{mission_id}' 不存在[/red]")
        return

    console.print(Panel(f"[bold]Mission Trace: {mission_id}[/bold]", border_style="cyan"))

    tree = Tree(f"[cyan]{mission_id}[/cyan]")

    for event in trace:
        etype = event["event_type"]
        ts = event["timestamp"]

        if etype == "start":
            tree.add(f"[green]START[/green] {event['content'][:60]} ({ts})")

        elif etype == "step":
            step_label = (
                f"[yellow]STEP {event['step_id']}[/yellow] "
                f"agent={event['agent_id']} model={event['model']} "
                f"tokens={event['total_tokens']} "
                f"duration={event['duration']:.1f}s "
                f"quality={event['quality_decision']}"
            )
            if event.get("quality_score") is not None:
                step_label += f" (score={event['quality_score']:.1f})"
            tree.add(step_label)

        elif etype == "replan":
            tree.add(f"[magenta]REPLAN[/magenta] {event['content'][:60]}")

        elif etype == "tool_call":
            meta = event.get("metadata", {})
            ok = "[green]OK[/green]" if meta.get("success") else "[red]FAIL[/red]"
            tree.add(f"[blue]TOOL[/blue] {event['content']} {ok}")

        elif etype == "error":
            tree.add(f"[red]ERROR[/red] {event['content'][:80]}")

        elif etype == "end":
            meta = event.get("metadata", {})
            tree.add(
                f"[green]END[/green] status={meta.get('status', '')} "
                f"tokens={event['total_tokens']} "
                f"cost=${meta.get('total_cost', 0):.4f} "
                f"duration={event['duration']:.1f}s"
            )

    console.print(tree)


# ── init 命令 ─────────────────────────────────────────────

@app.command("init")
def init_cmd(
    profile: str = typer.Option("ecommerce", "--profile", "-p", help="初始化 Profile 名称"),
):
    """初始化 AgentForge 项目环境。"""
    import shutil

    # 创建 data 目录
    data_dir = ROOT_DIR / "data"
    data_dir.mkdir(exist_ok=True)
    (data_dir / "logs").mkdir(exist_ok=True)
    (data_dir / "chroma").mkdir(exist_ok=True)

    # 创建 .env（如果不存在）
    env_file = ROOT_DIR / ".env"
    env_example = ROOT_DIR / ".env.example"
    if not env_file.exists() and env_example.exists():
        shutil.copy(env_example, env_file)
        console.print("[green]已创建 .env 文件 (从 .env.example 复制)[/green]")
    elif env_file.exists():
        console.print("[dim].env 已存在，跳过[/dim]")

    # 验证 Profile 存在
    loader = _get_loader()
    profiles = loader.list_profiles()

    if profile not in profiles:
        console.print(f"[red]错误: Profile '{profile}' 不存在[/red]")
        console.print(f"可用 Profile: [cyan]{', '.join(profiles)}[/cyan]")
        raise typer.Exit(1)

    # 设置活跃 Profile（写入 data/.active_profile）
    active_file = data_dir / ".active_profile"
    active_file.write_text(profile, encoding="utf-8")

    console.print(f"[green]项目初始化完成！[/green]")
    console.print(f"  活跃 Profile: [cyan]{profile}[/cyan]")
    console.print(f"  数据目录: [cyan]{data_dir}[/cyan]")
    console.print(f"\n[dim]下一步: 编辑 .env 填入 API Key，然后运行 forge doctor[/dim]")


# ── memory 子命令 ─────────────────────────────────────────

@memory_app.command("show")
def memory_show(
    agent: str = typer.Option(..., "--agent", "-a", help="Agent ID"),
    type: str = typer.Option(None, "--type", "-t", help="记忆类型: short_term / long_term"),
    limit: int = typer.Option(20, "--limit", "-n", help="显示条数"),
):
    """显示 Agent 的记忆。"""
    from memory.store import MemoryStore

    db_path = str(ROOT_DIR / "data" / "memories.db")
    store = MemoryStore(db_path)

    async def _run():
        await store.init()
        if type == "long_term":
            return await store.get_long_term(agent, limit=limit)
        elif type == "short_term":
            return await store.get_short_term(agent, limit=limit)
        else:
            return await store.get_all(agent, limit=limit)

    memories = asyncio.run(_run())

    if not memories:
        console.print(f"[yellow]Agent '{agent}' 暂无记忆[/yellow]")
        return

    table = Table(
        title=f"Agent '{agent}' 记忆 ({type or 'all'})",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("ID", style="dim", max_width=8)
    table.add_column("类型", style="cyan")
    table.add_column("重要度", justify="right")
    table.add_column("内容", max_width=60)
    table.add_column("时间", style="dim")

    for m in memories:
        table.add_row(
            str(m.id)[:8],
            m.type,
            f"{m.importance:.1f}" if m.importance else "-",
            m.content[:60],
            m.timestamp[:19] if m.timestamp else "",
        )

    console.print(table)
    console.print(f"\n共 [cyan]{len(memories)}[/cyan] 条记忆")


@memory_app.command("clear")
def memory_clear(
    agent: str = typer.Option(..., "--agent", "-a", help="Agent ID"),
    confirm: bool = typer.Option(False, "--yes", "-y", help="跳过确认"),
):
    """清除 Agent 的所有记忆。"""
    from memory.store import MemoryStore

    if not confirm:
        typer.confirm(f"确定要清除 Agent '{agent}' 的所有记忆？", abort=True)

    db_path = str(ROOT_DIR / "data" / "memories.db")
    store = MemoryStore(db_path)

    async def _run():
        await store.init()
        return await store.clear(agent)

    count = asyncio.run(_run())
    console.print(f"[green]已清除 Agent '{agent}' 的 {count} 条记忆[/green]")


@memory_app.command("count")
def memory_count(
    agent: str = typer.Option(..., "--agent", "-a", help="Agent ID"),
):
    """统计 Agent 的记忆数量。"""
    from memory.store import MemoryStore

    db_path = str(ROOT_DIR / "data" / "memories.db")
    store = MemoryStore(db_path)

    async def _run():
        await store.init()
        total = await store.count(agent)
        short = await store.count(agent, type="short_term")
        long = await store.count(agent, type="long_term")
        return total, short, long

    total, short, long = asyncio.run(_run())
    console.print(f"Agent [cyan]{agent}[/cyan]  总计: {total}  短期: {short}  长期: {long}")


# ── knowledge 子命令 ──────────────────────────────────────

@knowledge_app.command("add")
def knowledge_add(
    file_path: str = typer.Argument(help="文件或目录路径"),
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
):
    """导入文档到知识库。"""
    from knowledge.rag import KnowledgeBase

    loader = _get_loader()
    pname = profile or loader.detect_active_profile() or "default"

    chroma_dir = str(ROOT_DIR / "data" / "chroma")
    kb = KnowledgeBase(chroma_dir, profile=pname)

    target = Path(file_path)
    if not target.exists():
        console.print(f"[red]错误: 路径不存在 '{file_path}'[/red]")
        raise typer.Exit(1)

    if target.is_dir():
        result = kb.ingest_directory(str(target))
        console.print(
            f"[green]批量导入完成[/green]\n"
            f"  文件数: {result['total_files']}\n"
            f"  成功: {result['successful']}\n"
            f"  失败: {result['failed']}\n"
            f"  总 chunks: {result['total_chunks']}"
        )
    else:
        result = kb.ingest(str(target))
        if result["status"] == "success":
            console.print(
                f"[green]导入成功[/green]: {result['file_path']}\n"
                f"  chunks: {result['chunks_added']}"
            )
        else:
            console.print(f"[red]导入失败[/red]: {result['message']}")


@knowledge_app.command("list")
def knowledge_list(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
):
    """查看知识库信息。"""
    from knowledge.rag import KnowledgeBase

    loader = _get_loader()
    pname = profile or loader.detect_active_profile() or "default"

    chroma_dir = str(ROOT_DIR / "data" / "chroma")
    kb = KnowledgeBase(chroma_dir, profile=pname)

    info = asyncio.run(kb.info())

    table = Table(title=f"知识库 — {pname}", show_header=True, header_style="bold magenta")
    table.add_column("指标", style="cyan")
    table.add_column("值", style="green")

    table.add_row("Profile", info.get("profile", pname))
    table.add_row("总 Chunks", str(info.get("total_chunks", 0)))
    table.add_row("状态", info.get("status", "unknown"))
    table.add_row("来源数", str(len(info.get("sources", []))))

    console.print(table)

    sources = info.get("sources", [])
    if sources:
        console.print("\n[bold]已导入来源:[/bold]")
        for s in sources[:20]:
            console.print(f"  [dim]{s}[/dim]")


@knowledge_app.command("clear")
def knowledge_clear(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
    confirm: bool = typer.Option(False, "--yes", "-y", help="跳过确认"),
):
    """清空知识库。"""
    from knowledge.rag import KnowledgeBase

    loader = _get_loader()
    pname = profile or loader.detect_active_profile() or "default"

    if not confirm:
        typer.confirm(f"确定要清空 Profile '{pname}' 的知识库？", abort=True)

    chroma_dir = str(ROOT_DIR / "data" / "chroma")
    kb = KnowledgeBase(chroma_dir, profile=pname)

    result = asyncio.run(kb.clear())
    console.print(f"[green]知识库已清空[/green]: {result.get('message', 'done')}")


# ── heartbeat 子命令 ──────────────────────────────────────

@heartbeat_app.command("list")
def heartbeat_list(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
):
    """列出定时任务。"""
    from scheduler.heartbeat import HeartbeatScheduler

    loader = _get_loader()
    pname = profile or loader.detect_active_profile()
    if not pname:
        console.print("[red]错误: 未找到可用的 Profile[/red]")
        raise typer.Exit(1)

    profile_path = str(ROOT_DIR / "profiles" / pname)
    scheduler = HeartbeatScheduler()
    count = scheduler.load_from_profile(profile_path)

    jobs = scheduler.list_jobs()

    if not jobs:
        console.print(f"[yellow]Profile '{pname}' 无定时任务[/yellow]")
        return

    table = Table(
        title=f"定时任务 — {pname}",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("名称", style="cyan")
    table.add_column("类型", style="yellow")
    table.add_column("调度", style="white")
    table.add_column("Agent", style="green")
    table.add_column("启用", justify="center")
    table.add_column("下次执行", style="dim")

    for job in jobs:
        enabled = "[green]Yes[/green]" if job.get("enabled") else "[red]No[/red]"
        schedule = job.get("cron") or job.get("interval") or job.get("condition", "")
        next_run = job.get("next_run", "")
        if next_run:
            next_run = str(next_run)[:19]

        table.add_row(
            job["name"],
            job.get("trigger_type", ""),
            str(schedule),
            job.get("agent", ""),
            enabled,
            next_run,
        )

    console.print(table)
    console.print(f"\n共 [cyan]{len(jobs)}[/cyan] 个定时任务 (已加载 {count} 个)")


@heartbeat_app.command("run")
def heartbeat_run(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
    once: bool = typer.Option(False, "--once", help="只执行一次检查后退出"),
):
    """启动定时任务调度器。"""
    from scheduler.heartbeat import HeartbeatScheduler

    loader = _get_loader()
    pname = profile or loader.detect_active_profile()
    if not pname:
        console.print("[red]错误: 未找到可用的 Profile[/red]")
        raise typer.Exit(1)

    profile_path = str(ROOT_DIR / "profiles" / pname)
    scheduler = HeartbeatScheduler(check_interval=60)
    count = scheduler.load_from_profile(profile_path)

    console.print(f"[green]已加载 {count} 个定时任务 (Profile: {pname})[/green]")

    if once:
        console.print("[dim]执行一次检查...[/dim]")
        asyncio.run(scheduler._tick())
        console.print("[green]检查完成[/green]")
    else:
        console.print("[dim]调度器启动中... (Ctrl+C 退出)[/dim]")
        try:
            asyncio.run(scheduler.run())
        except KeyboardInterrupt:
            console.print("\n[dim]调度器已停止[/dim]")


# ── profile 子命令 ────────────────────────────────────────

@profile_app.command("list")
def profile_list():
    """列出所有可用 Profile。"""
    loader = _get_loader()
    profiles = loader.list_profiles()
    active = loader.detect_active_profile()

    if not profiles:
        console.print("[yellow]未找到任何 Profile[/yellow]")
        return

    table = Table(title="可用 Profile", show_header=True, header_style="bold magenta")
    table.add_column("Profile", style="cyan")
    table.add_column("状态", justify="center")
    table.add_column("Agent数", justify="right")
    table.add_column("描述", max_width=50)

    for pname in profiles:
        is_active = pname == active
        status = "[green]Active[/green]" if is_active else ""
        try:
            bundle = loader.load_profile(pname)
            agent_count = str(len(bundle.agents))
            desc = getattr(bundle.profile, "description", "") if bundle.profile else ""
        except Exception:
            agent_count = "?"
            desc = "[red]加载失败[/red]"

        table.add_row(pname, status, agent_count, desc[:50] if desc else "")

    console.print(table)


@profile_app.command("switch")
def profile_switch(
    name: str = typer.Argument(help="要切换到的 Profile 名称"),
):
    """切换活跃 Profile。"""
    loader = _get_loader()
    profiles = loader.list_profiles()

    if name not in profiles:
        console.print(f"[red]错误: Profile '{name}' 不存在[/red]")
        console.print(f"可用 Profile: [cyan]{', '.join(profiles)}[/cyan]")
        raise typer.Exit(1)

    # 验证可加载
    try:
        bundle = loader.load_profile(name)
    except Exception as e:
        console.print(f"[red]错误: Profile '{name}' 加载失败 — {e}[/red]")
        raise typer.Exit(1)

    # 写入活跃 Profile
    active_file = ROOT_DIR / "data" / ".active_profile"
    active_file.parent.mkdir(parents=True, exist_ok=True)
    active_file.write_text(name, encoding="utf-8")

    console.print(f"[green]已切换到 Profile: {name}[/green]")
    console.print(f"  Agents: {len(bundle.agents)}, Squads: {len(bundle.squads)}, Workflows: {len(bundle.workflows)}")


@profile_app.command("merge")
def profile_merge(
    base: str = typer.Argument(help="基础 Profile"),
    overlay: str = typer.Argument(help="叠加 Profile"),
):
    """合并两个 Profile（overlay 覆盖 base）。"""
    import yaml

    loader = _get_loader()
    profiles = loader.list_profiles()

    for name in [base, overlay]:
        if name not in profiles:
            console.print(f"[red]错误: Profile '{name}' 不存在[/red]")
            raise typer.Exit(1)

    base_dir = ROOT_DIR / "profiles" / base
    overlay_dir = ROOT_DIR / "profiles" / overlay
    merged_name = f"{base}-{overlay}"
    merged_dir = ROOT_DIR / "profiles" / merged_name

    if merged_dir.exists():
        console.print(f"[yellow]合并 Profile '{merged_name}' 已存在，将覆盖[/yellow]")

    import shutil
    # 复制 base 作为基础
    if merged_dir.exists():
        shutil.rmtree(merged_dir)
    shutil.copytree(base_dir, merged_dir)

    # 叠加 overlay 中的文件
    for src_file in overlay_dir.rglob("*"):
        if src_file.is_file():
            rel = src_file.relative_to(overlay_dir)
            dst = merged_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)

            # YAML 文件做深合并，其他直接覆盖
            if src_file.suffix in (".yaml", ".yml") and dst.exists():
                try:
                    with open(dst, "r", encoding="utf-8") as f:
                        base_data = yaml.safe_load(f) or {}
                    with open(src_file, "r", encoding="utf-8") as f:
                        overlay_data = yaml.safe_load(f) or {}

                    if isinstance(base_data, dict) and isinstance(overlay_data, dict):
                        base_data.update(overlay_data)
                        with open(dst, "w", encoding="utf-8") as f:
                            yaml.dump(base_data, f, allow_unicode=True, default_flow_style=False)
                        continue
                except Exception:
                    pass

            shutil.copy2(src_file, dst)

    console.print(f"[green]合并完成: {merged_name}[/green]")
    console.print(f"  路径: {merged_dir}")


# ── profile builder 子命令 ─────────────────────────────────

def _get_builder():
    """创建 BuilderEngine 实例。"""
    from core.llm_client import ResilientLLMClient
    from builder.engine import BuilderEngine

    loader = _get_loader()
    cfg = loader.load_forge_config()
    llm_client = ResilientLLMClient(cfg.llm)
    return BuilderEngine(llm_client=llm_client, db_path=str(ROOT_DIR / "data" / "builder.db"))


@profile_app.command("create")
def profile_create(
    interactive: bool = typer.Option(True, "--interactive/--no-interactive", help="交互式采集"),
    from_docs: str = typer.Option(None, "--from-docs", help="从文档目录导入"),
    industry: str = typer.Option(None, "--industry", help="行业名称（配合 --from-docs）"),
):
    """通过对话或文档创建新的 AI 团队 Profile。"""
    builder = _get_builder()

    async def _run():
        if from_docs:
            # 文档导入模式
            doc_path = Path(from_docs)
            if not doc_path.exists():
                console.print(f"[red]错误: 路径 '{from_docs}' 不存在[/red]")
                raise typer.Exit(1)

            files = [str(f) for f in doc_path.rglob("*") if f.is_file() and f.suffix in (".txt", ".md", ".pdf", ".docx", ".yaml", ".yml")]
            if not files:
                console.print(f"[red]错误: '{from_docs}' 中未找到可导入的文档[/red]")
                raise typer.Exit(1)

            console.print(f"[cyan]找到 {len(files)} 个文档，开始导入...[/cyan]")
            session, first_q = await builder.create_session()

            # 如果提供了行业，先注入
            if industry:
                await builder.intake_interactive(session.session_id, f"我们公司的行业是 {industry}")

            intake_data = await builder.intake_from_docs(session.session_id, files)
            console.print(f"[green]文档导入完成[/green]")

            # 直接生成
            console.print("[cyan]正在生成 Profile...[/cyan]")
            session, issues = await builder.generate_profile(session.session_id)
            _show_generation_result(session, issues)

        else:
            # 交互式模式
            session, first_q = await builder.create_session()
            console.print(Panel(
                "[bold cyan]Profile Builder — 交互式采集[/bold cyan]\n\n"
                "通过 5 轮对话采集您的业务信息，自动生成 AI 团队配置。\n"
                "输入 [yellow]/done[/yellow] 可提前结束采集，[yellow]/quit[/yellow] 退出。",
                border_style="blue",
            ))
            console.print(f"\n[bold]Builder:[/bold] {first_q}\n")

            while True:
                try:
                    user_input = console.input("[bold green]You:[/bold green] ").strip()
                except (EOFError, KeyboardInterrupt):
                    console.print("\n[dim]已退出[/dim]")
                    return

                if not user_input:
                    continue
                if user_input.lower() == "/quit":
                    console.print("[dim]已退出（会话已保存）[/dim]")
                    return
                if user_input.lower() == "/done":
                    console.print("[cyan]提前结束采集，开始生成...[/cyan]")
                    break

                session, response = await builder.intake_interactive(session.session_id, user_input)
                console.print(f"\n[bold]Builder:[/bold] {response}\n")

                # 检查采集是否完成
                status = builder.get_intake_status(session)
                if status.get("overall", 0) >= 100:
                    console.print("[green]信息采集完成！[/green]")
                    break

            # 生成 Profile
            console.print("\n[cyan]正在生成 AI 团队配置...[/cyan]")
            with console.status("[cyan]生成中..."):
                session, issues = await builder.generate_profile(session.session_id)
            _show_generation_result(session, issues)

    asyncio.run(_run())


def _show_generation_result(session, issues):
    """显示生成结果。"""
    profile = session.generated_profile
    if not profile:
        console.print("[red]生成失败：未产生有效 Profile[/red]")
        return

    errors = [i for i in issues if i["level"] == "error"]
    warnings = [i for i in issues if i["level"] == "warning"]

    table = Table(title="生成结果", show_header=True, header_style="bold magenta")
    table.add_column("项目", style="cyan")
    table.add_column("数量", justify="right")
    table.add_row("Agents", str(len(profile.agents)))
    table.add_row("Workflows", str(len(profile.workflows)))
    table.add_row("知识文档", str(len(profile.knowledge_docs)))
    table.add_row("校验错误", f"[red]{len(errors)}[/red]" if errors else "0")
    table.add_row("校验警告", f"[yellow]{len(warnings)}[/yellow]" if warnings else "0")
    console.print(table)

    if issues:
        console.print("\n[bold]校验详情:[/bold]")
        for i in issues:
            icon = "[red]ERROR[/red]" if i["level"] == "error" else "[yellow]WARN[/yellow]"
            console.print(f"  {icon} [{i['field']}] {i['message']}")

    console.print(f"\n[dim]Session ID: {session.session_id}[/dim]")
    console.print("[dim]运行 forge profile export <session_id> 导出，或 forge profile calibrate <session_id> 校准[/dim]")


@profile_app.command("validate")
def profile_validate(
    name: str = typer.Argument(help="Profile 名称或 Builder session ID"),
):
    """校验 Profile 配置合法性。"""
    from builder.validator import ProfileValidator
    from builder.models import GeneratedProfile
    import yaml

    validator = ProfileValidator()

    # 尝试从 profiles/ 目录加载
    profile_dir = ROOT_DIR / "profiles" / name
    if profile_dir.exists():
        pf = profile_dir / "profile.yaml"
        sf = profile_dir / "squads.yaml"
        gp = GeneratedProfile(
            profile_yaml=pf.read_text(encoding="utf-8") if pf.exists() else "",
            squads_yaml=sf.read_text(encoding="utf-8") if sf.exists() else "",
        )
        agents_dir = profile_dir / "agents"
        if agents_dir.exists():
            for f in agents_dir.glob("*.yaml"):
                gp.agents[f.stem] = f.read_text(encoding="utf-8")
        workflows_dir = profile_dir / "workflows"
        if workflows_dir.exists():
            for f in workflows_dir.glob("*.yaml"):
                gp.workflows[f.stem] = f.read_text(encoding="utf-8")

        issues = validator.validate(gp)
    else:
        # 尝试作为 session_id 从 BuilderEngine 加载
        builder = _get_builder()

        async def _load():
            session = await builder.get_session(name)
            if not session or not session.generated_profile:
                console.print(f"[red]错误: '{name}' 不是有效的 Profile 名称或 Session ID[/red]")
                raise typer.Exit(1)
            return validator.validate(session.generated_profile)

        issues = asyncio.run(_load())

    errors = [i for i in issues if i["level"] == "error"]
    warnings = [i for i in issues if i["level"] == "warning"]

    if not issues:
        console.print(f"[green]Profile '{name}' 校验通过，无问题[/green]")
        return

    console.print(f"[bold]校验结果:[/bold] {len(errors)} 个错误, {len(warnings)} 个警告\n")
    for i in issues:
        icon = "[red]ERROR[/red]" if i["level"] == "error" else "[yellow]WARN[/yellow]"
        console.print(f"  {icon} [{i['field']}] {i['message']}")

    if errors:
        raise typer.Exit(1)


@profile_app.command("calibrate")
def profile_calibrate(
    session_id: str = typer.Argument(help="Builder Session ID"),
    case: str = typer.Option(None, "--case", "-c", help="单个测试指令"),
    case_file: str = typer.Option(None, "--case-file", "-f", help="测试用例文件 (YAML)"),
):
    """用真实场景校准 Profile。"""
    import yaml
    from builder.models import CalibrationCase

    builder = _get_builder()
    cases: list[CalibrationCase] = []

    if case_file:
        cf = Path(case_file)
        if not cf.exists():
            console.print(f"[red]错误: 文件 '{case_file}' 不存在[/red]")
            raise typer.Exit(1)
        data = yaml.safe_load(cf.read_text(encoding="utf-8"))
        if isinstance(data, list):
            for item in data:
                cases.append(CalibrationCase(
                    instruction=item.get("instruction", ""),
                    expected_behavior=item.get("expected_behavior", ""),
                    expected_output_keywords=item.get("expected_output_keywords", []),
                ))
    elif case:
        cases.append(CalibrationCase(instruction=case, expected_behavior="", expected_output_keywords=[]))
    else:
        # 交互式输入
        console.print("[bold]输入测试用例 (空行结束):[/bold]")
        while len(cases) < 5:
            try:
                instruction = console.input(f"[cyan]用例 {len(cases) + 1} 指令:[/cyan] ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not instruction:
                break
            expected = console.input("[dim]  期望行为 (可选):[/dim] ").strip()
            keywords = console.input("[dim]  关键词 (逗号分隔, 可选):[/dim] ").strip()
            cases.append(CalibrationCase(
                instruction=instruction,
                expected_behavior=expected,
                expected_output_keywords=[k.strip() for k in keywords.split(",") if k.strip()] if keywords else [],
            ))

    if not cases:
        console.print("[yellow]无有效测试用例[/yellow]")
        raise typer.Exit(1)

    console.print(f"\n[cyan]开始校准 ({len(cases)} 个用例)...[/cyan]")

    async def _run():
        with console.status("[cyan]校准中..."):
            session, report = await builder.calibrate(session_id, cases)
        _show_calibration_report(report)
        console.print(f"\n[dim]Session: {session.session_id} | Phase: {session.phase.value}[/dim]")

    asyncio.run(_run())


def _show_calibration_report(report: dict):
    """显示校准报告。"""
    passed = report.get("passed", False)
    score = report.get("overall_score", 0)

    status = "[green]PASSED[/green]" if passed else "[red]FAILED[/red]"
    console.print(f"\n[bold]校准结果:[/bold] {status} — 综合评分 {score:.1f}/10\n")

    if report.get("strengths"):
        console.print("[green]优势:[/green]")
        for s in report["strengths"]:
            console.print(f"  [green]+[/green] {s}")

    if report.get("weaknesses"):
        console.print("[red]不足:[/red]")
        for w in report["weaknesses"]:
            console.print(f"  [red]-[/red] {w}")

    if report.get("recommendation"):
        console.print(f"\n[italic]{report['recommendation']}[/italic]")


@profile_app.command("export")
def profile_export(
    session_id: str = typer.Argument(help="Builder Session ID"),
    output: str = typer.Option("", "--output", "-o", help="输出目录"),
    zip: bool = typer.Option(False, "--zip", help="导出为 ZIP 文件"),
):
    """导出 Profile。"""
    builder = _get_builder()

    async def _run():
        if zip:
            zip_bytes = await builder.export_zip(session_id)
            out_path = Path(output) if output else Path(f"profile_{session_id}.zip")
            out_path.write_bytes(zip_bytes)
            console.print(f"[green]ZIP 导出成功:[/green] {out_path} ({len(zip_bytes)} bytes)")
        else:
            output_path, summary = await builder.finalize(session_id, output_dir=output)
            console.print(f"[green]Profile 导出成功:[/green] {output_path}")

            table = Table(title="导出摘要", show_header=True, header_style="bold magenta")
            table.add_column("项目", style="cyan")
            table.add_column("内容", justify="right")
            for key, val in summary.items():
                table.add_row(str(key), str(val))
            console.print(table)

    asyncio.run(_run())


@profile_app.command("optimize")
def profile_optimize(
    name: str = typer.Argument(help="已部署的 Profile 名称"),
    days: int = typer.Option(30, "--days", "-d", help="分析最近 N 天数据"),
    apply: bool = typer.Option(False, "--apply", help="自动应用优化建议"),
):
    """基于使用反馈优化 Profile。"""
    builder = _get_builder()

    async def _run():
        # 分析
        console.print(f"[cyan]分析 '{name}' 最近 {days} 天的运行数据...[/cyan]")
        with console.status("[cyan]分析中..."):
            analysis = await builder.analyze_deployed_profile(name, days)

        console.print("[green]分析完成[/green]")
        if analysis.get("summary"):
            console.print(f"\n{analysis['summary']}")

        # 获取建议
        with console.status("[cyan]生成优化建议..."):
            suggestions = await builder.suggest_improvements(name)

        if not suggestions:
            console.print("[green]当前配置运行良好，无优化建议[/green]")
            return

        console.print(f"\n[bold]发现 {len(suggestions)} 条优化建议:[/bold]\n")
        for idx, s in enumerate(suggestions, 1):
            confidence = s.get("confidence", 0)
            color = "green" if confidence >= 0.8 else "yellow" if confidence >= 0.5 else "red"
            console.print(
                f"  {idx}. [{color}]●[/{color}] {s.get('title', '未命名')}\n"
                f"     {s.get('description', '')}\n"
                f"     置信度: [{color}]{confidence:.0%}[/{color}]"
            )

        if apply:
            console.print(f"\n[cyan]正在应用 {len(suggestions)} 条优化...[/cyan]")
            for s in suggestions:
                result = await builder.apply_improvement(name, s)
                status = "[green]OK[/green]" if result.get("applied") else "[red]SKIP[/red]"
                console.print(f"  {status} {s.get('title', '')}")
            console.print("[green]优化完成[/green]")
        else:
            console.print("\n[dim]添加 --apply 标志可自动应用优化建议[/dim]")

    asyncio.run(_run())


# ── reload 命令 ───────────────────────────────────────────

@app.command("reload")
def reload_cmd(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
):
    """热加载配置（验证并报告变更）。"""
    loader = _get_loader()

    # 重新加载全局配置
    try:
        cfg = loader.load_forge_config()
        console.print(f"[green]全局配置加载成功[/green] (v{cfg.version})")
    except Exception as e:
        console.print(f"[red]全局配置加载失败: {e}[/red]")
        raise typer.Exit(1)

    # 重新加载 Profile
    pname = profile or loader.detect_active_profile()
    if pname:
        try:
            bundle = loader.load_profile(pname)
            console.print(
                f"[green]Profile '{pname}' 加载成功[/green]\n"
                f"  Agents: {len(bundle.agents)}\n"
                f"  Squads: {len(bundle.squads)}\n"
                f"  Workflows: {len(bundle.workflows)}"
            )
        except Exception as e:
            console.print(f"[red]Profile '{pname}' 加载失败: {e}[/red]")
    else:
        console.print("[yellow]无活跃 Profile[/yellow]")

    console.print("\n[dim]配置已重新加载。运行中的服务需要重启才能生效。[/dim]")


# ── serve 命令 ────────────────────────────────────────────

@app.command("serve")
def serve_cmd(
    profile: str = typer.Option(None, "--profile", "-p", help="指定 Profile"),
    no_heartbeat: bool = typer.Option(False, "--no-heartbeat", help="不启动定时任务"),
    no_api: bool = typer.Option(False, "--no-api", help="不启动 API 服务"),
    no_ws: bool = typer.Option(False, "--no-ws", help="不启动 WebSocket 服务"),
):
    """启动所有服务（Gateway + API + Heartbeat）。"""
    from core.engine import ForgeEngine

    engine = ForgeEngine(root_dir=ROOT_DIR, profile_name=profile)

    if not engine.profile_name:
        console.print("[red]错误: 未找到可用的 Profile，请先运行 forge init[/red]")
        raise typer.Exit(1)

    bundle = engine.bundle
    console.print(Panel(
        f"[bold cyan]AgentForge Server[/bold cyan]\n\n"
        f"Profile: [yellow]{engine.profile_name}[/yellow]\n"
        f"Agents: {len(bundle.agents)} | Squads: {len(bundle.squads)} | Workflows: {len(bundle.workflows)}",
        border_style="blue",
    ))

    async def _serve():
        # 配置 logging 输出到终端
        import logging
        logger = logging.getLogger("forge.serve")
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(name)s] %(message)s",
            datefmt="%H:%M:%S",
        )

        console.print("[dim]正在初始化组件...[/dim]")
        await engine.async_init()
        console.print("[green]组件初始化完成[/green]")

        tasks = []

        # WebSocket
        if not no_ws:
            from channels.gateway import MessageGateway
            ws_cfg = engine.forge_config.channels.get("gateway", {})
            engine._gateway = MessageGateway(
                config=ws_cfg,
                message_handler=engine.handle_message,
            )
            ws_port = ws_cfg.get("port", 8765)
            console.print(f"[green]WebSocket 服务[/green] ws://0.0.0.0:{ws_port}")
            tasks.append(asyncio.create_task(engine._gateway.start_ws_server()))

        # API
        if not no_api:
            from channels.api import APIChannel
            api_cfg = engine.forge_config.channels.get("api", {})
            engine._api_channel = APIChannel(api_cfg)
            engine._api_channel.set_message_handler(engine.handle_message)
            engine._api_channel.set_agents_provider(engine.get_agents_info)
            engine._api_channel.set_stats_provider(engine.get_stats)
            engine._api_channel.set_engine(engine)

            try:
                from builder.engine import BuilderEngine
                engine._builder_engine = BuilderEngine(
                    llm_client=engine._llm_client,
                    forge_engine=engine,
                    db_path=str(engine._data_dir / "builder.db"),
                )
                engine._api_channel.set_builder_engine(engine._builder_engine)
                console.print("[green]Builder 引擎[/green] 已绑定")
            except Exception as e:
                console.print(f"[yellow]Builder 引擎跳过:[/yellow] {e}")

            # 初始化可视化工作流引擎
            try:
                from core.workflow.registry import NodeRegistry
                from core.workflow.nodes import register_builtin_nodes
                from core.workflow.engine import WorkflowEngine
                from core.workflow.store import WorkflowStore

                _node_registry = NodeRegistry()
                register_builtin_nodes(_node_registry)

                _wf_store = WorkflowStore(str(engine._data_dir / "workflows.db"))
                await _wf_store.init()

                # 将 ResilientLLMClient 直接传入，AiNode 会自适配 .chat() 接口
                _wf_engine = WorkflowEngine(
                    registry=_node_registry,
                    ai_generate=getattr(engine, "_llm_client", None),
                )

                # V19: 智能驾驶舱组件
                from core.pattern_engine import PatternEngine, FocusGenerator
                from core.insight_engine import UnifiedInsightEngine as InsightEngine, WorkflowEventEmitter

                _pattern_engine = PatternEngine(engine._memory_store)
                _focus_generator = FocusGenerator(engine._memory_store, getattr(engine, "_llm_client", None))
                _insight_engine = InsightEngine(engine._memory_store)
                _wf_event_emitter = WorkflowEventEmitter(engine._memory_store, getattr(engine, "_gateway", None))

                engine._api_channel._node_registry = _node_registry
                engine._api_channel._workflow_store = _wf_store
                engine._api_channel._workflow_engine = _wf_engine
                engine._api_channel._pattern_engine = _pattern_engine
                engine._api_channel._focus_generator = _focus_generator
                engine._api_channel._insight_engine = _insight_engine
                engine._api_channel._wf_event_emitter = _wf_event_emitter

                # V7.5: 后台定时凝练用户行为模式（越用越聪明）
                async def _pattern_condensation_loop():
                    """每小时凝练一次活跃用户的行为模式。"""
                    await asyncio.sleep(60)  # 启动后 1 分钟开始
                    while True:
                        try:
                            users = await engine._memory_store.get_active_users_today()
                            for u in users:
                                uid = u.get("user_id", "")
                                pid = u.get("position_id", "")
                                if uid:
                                    result = await _pattern_engine.condense_patterns(uid, pid)
                                    if result.get("new", 0) > 0 or result.get("updated", 0) > 0:
                                        logger.info("模式凝练: user=%s new=%d updated=%d decayed=%d",
                                                     uid, result["new"], result["updated"], result.get("decayed", 0))
                        except Exception as e:
                            logger.debug("模式凝练异常: %s", e)

                        # V22: Skill 智能涌现（LLM 蒸馏）
                        try:
                            from core.skill_emergence import SkillEmergenceDetector
                            _detector = SkillEmergenceDetector(engine._memory_store, engine._llm_client)
                            new_skills = await _detector.detect_and_create(uid, pid)
                            if new_skills:
                                for ns in new_skills:
                                    logger.info("Skill 智能涌现: user=%s skill=%s", uid, ns.get("display_name", ns.get("name", "")))
                        except Exception as e:
                            logger.debug("Skill 涌现检查异常: %s", e)

                        await asyncio.sleep(3600)  # 每小时执行一次

                asyncio.get_event_loop().create_task(_pattern_condensation_loop())

                # 初始化统一触发器管理器 (替代 ScheduleManager + WebhookManager)
                from core.workflow.trigger import TriggerManager

                async def _trigger_execute(wf_id: str, trigger_data: list[dict]) -> Any:
                    """触发器触发的工作流执行。"""
                    wf = await _wf_store.get_workflow(wf_id)
                    if not wf:
                        logger.warning("Triggered workflow %s not found", wf_id)
                        return None
                    pinned = await _wf_store.list_pinned_nodes(wf_id)
                    state = await _wf_engine.execute(
                        wf, trigger_data=trigger_data,
                        pinned_data=pinned if pinned else None,
                    )
                    trigger_info = trigger_data[0] if trigger_data else {}
                    await _wf_store.save_execution(
                        state.execution_id, wf_id, state.status,
                        data=state.to_dict(),
                        trigger_data={"trigger": trigger_info.get("trigger", "schedule")},
                    )
                    return state

                async def _on_trigger_complete(trg, status: str, error: str = "") -> None:
                    """触发器执行完成回调 -- 写入工位事件 + 通知。"""
                    ms = getattr(engine, '_memory_store', None)
                    if not ms:
                        return
                    wf = await _wf_store.get_workflow(trg.workflow_id)
                    wf_name = wf.name if wf else trg.workflow_id
                    if status == "success":
                        title = f"定时工作流「{wf_name}」执行完成"
                        summary = f"触发器: {trg.name} | 第 {trg.run_count} 次执行"
                    else:
                        title = f"定时工作流「{wf_name}」执行失败"
                        summary = error[:100] if error else "未知错误"
                    try:
                        await ms.add_workstation_event(
                            user_id="system",
                            event_type="workflow_completed" if status == "success" else "workflow_failed",
                            title=title,
                            summary=summary,
                            context_id=trg.id,
                            context_data={"trigger_id": trg.id, "workflow_id": trg.workflow_id, "status": status},
                        )
                    except Exception as e:
                        logger.warning("Failed to save trigger completion event: %s", e)

                _trigger_mgr = TriggerManager(
                    execute_fn=_trigger_execute,
                    store=_wf_store,
                    on_complete=_on_trigger_complete,
                )

                # 从数据库加载已有触发器
                try:
                    loaded = await _trigger_mgr.load_from_db()
                    if loaded:
                        logger.info("Loaded %d triggers from DB", loaded)
                except Exception as e:
                    logger.warning("Failed to load triggers from DB: %s", e)

                _trigger_mgr.start()
                engine._api_channel._trigger_manager = _trigger_mgr

                console.print(f"[green]工作流引擎[/green] {len(_node_registry)} 个节点类型已注册")
            except Exception as e:
                console.print(f"[yellow]工作流引擎跳过:[/yellow] {e}")

            api_port = api_cfg.get("port", 8080)
            console.print(f"[green]API 服务[/green] http://0.0.0.0:{api_port}")
            tasks.append(asyncio.create_task(engine._api_channel.start_server()))

        # Heartbeat
        if not no_heartbeat and engine.profile_name:
            from scheduler.heartbeat import HeartbeatScheduler
            hb_cfg = engine.forge_config.raw.get("heartbeat", {}) if hasattr(engine.forge_config, "raw") else {}
            engine._scheduler = HeartbeatScheduler(
                check_interval=hb_cfg.get("check_interval", 60),
                mission_executor=engine._heartbeat_executor,
            )
            profile_path = str(ROOT_DIR / "profiles" / engine.profile_name)
            count = engine._scheduler.load_from_profile(profile_path)
            if count > 0:
                console.print(f"[green]定时调度器[/green] {count} 个任务已加载")
                tasks.append(asyncio.create_task(engine._scheduler.run()))
            else:
                console.print("[dim]无定时任务[/dim]")

        console.print(f"\n[bold green]服务已启动[/bold green] (Ctrl+C 停止)")

        # 保持事件循环存活（WS/API 服务器启动后即返回，需要额外阻塞）
        stop_event = asyncio.Event()
        tasks.append(asyncio.create_task(stop_event.wait()))

        if tasks:
            try:
                await asyncio.gather(*tasks)
            except asyncio.CancelledError:
                pass

    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        console.print("\n[dim]服务已停止[/dim]")


# ── 入口 ──────────────────────────────────────────────────

if __name__ == "__main__":
    app()
