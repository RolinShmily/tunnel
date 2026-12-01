"""Markdown report exporter."""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path

from .catalog import external_lookup_tools
from .probe import TargetConfig, detect_time_period
from .runner import RunRecord, render_web_url

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def default_report_dir() -> Path:
    repo_candidate = Path(__file__).resolve().parent.parent.parent.parent
    if (repo_candidate / "scripts").is_dir() and (repo_candidate / "README.md").is_file():
        return repo_candidate / "dist" / "bench-reports"
    return Path.cwd() / "bench-reports"


def _slugify(text: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("-", text.strip()).strip("-.")
    return cleaned[:48] or "vps"


def save_markdown_report(
    *,
    target: TargetConfig,
    records: list[RunRecord],
    node_label: str = "",
    period: str = "",
    report_links: list[str] | None = None,
    notes: str = "",
    output_dir: Path | None = None,
) -> Path:
    now = _dt.datetime.now()
    eff_period = period.strip() or detect_time_period(now)
    eff_label = node_label.strip() or target.label or target.effective_lookup_host() or target.mode
    out_dir = output_dir or default_report_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{now.strftime('%Y%m%d-%H%M%S')}-{_slugify(eff_label)}.md"
    out_path = out_dir / filename

    lookup_host = target.effective_lookup_host()
    lines: list[str] = [
        f"# VPS 体检记录 · {eff_label}",
        "",
        "## 基本信息",
        "",
        f"- **记录时间**：{now.strftime('%Y-%m-%d %H:%M:%S')}（{eff_period}）",
        f"- **测试目标**：`{target.display_title()}`",
        f"- **参考 IP / 主机**：`{lookup_host or '未指定'}`",
        f"- **检测端口**：`{target.default_port}`",
        "",
    ]

    if report_links:
        lines.extend(["## 上游在线报告链接", ""])
        for link in report_links:
            cleaned = link.strip()
            if cleaned:
                lines.append(f"- {cleaned}")
        lines.append("")

    if notes.strip():
        lines.extend(["## 一句话结论 / 备注", "", notes.strip(), ""])

    if lookup_host:
        lines.extend(["## 外部体检直达链接（复查用）", ""])
        for tool in external_lookup_tools():
            url, _ = render_web_url(tool, lookup_host, target.default_port)
            lines.append(f"- **{tool.name}**：{url}")
        lines.append("")

    if records:
        lines.extend([
            "## 本次会话执行记录",
            "",
            "| 时间 | 工具 | 模式 | 退出码 | 实际命令 |",
            "| --- | --- | --- | --- | --- |",
        ])
        for rec in records:
            cmd_safe = rec.command_preview.replace("|", "\\|")
            rc_cell = f"`{rec.returncode}`（{rec.rc_note}）" if rec.rc_note else f"`{rec.returncode}`"
            lines.append(
                f"| {rec.timestamp} | `{rec.tool_id}` ({rec.tool_name}) | {rec.mode} | {rc_cell} | `{cmd_safe}` |"
            )
        lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path
