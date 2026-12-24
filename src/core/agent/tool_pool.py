"""模型一次请求可见的工具池组装。

``ChatGenerationTask`` 与开发者页的工具自检都走这里。自检若自己再拼一份池，
测的就不是生产路径：MCP 闸门、标签筛选、恒驻工具的去重都可能两边漂移。

顺序即模型看到的顺序：内置学术工具 → 用户导入 Skill → 远端 MCP → 恒驻工具 →
绘图兜底。顺序本身会影响模型的工具偏好，所以调整这里要当成行为改动看待。
"""

import logging
from dataclasses import dataclass
from typing import Optional

from src.core.feature_flags import (
    MCP_SERVER_TOOLS_ENABLED,
    MEDIA_GENERATION_TOOLS_ENABLED,
)

logger = logging.getLogger(__name__)

#: 每个请求都暴露的核心科研与工作区常驻工具，与用户勾选的标签、技能开关无关。
ALWAYS_TOOL_KEYS = (
    "ask_user",
    "suggest_follow_ups",
    "cite_references",
    "write_workspace_file",
    "edit_workspace_file",
    "read_workspace_file",
    "display_workspace_file",
    "list_workspace_files",
    "read_external_file",
    "list_external_directory",
    "write_external_file",
    "run_workspace_python",
    "run_workspace_shell",
    "check_installed_packages",
    "check_installed_bio_tools",
)

#: 通用多模态生成工具：受 ``MEDIA_GENERATION_TOOLS_ENABLED`` 硬闸控制，默认冻结不进池。
MEDIA_TOOL_KEYS = (
    "generate_image",
    "generate_video",
)

DEFAULT_TOOL_KEYS = ()


def _tool_name(schema: dict) -> str:
    return str((schema.get("function") or {}).get("name") or "Unknown")


@dataclass(frozen=True)
class ToolPool:
    """一次请求的工具清单，按来源分组以便自检与日志核对。"""

    schemas: list
    academic: list
    skills: list
    mcp: list
    always: list

    @property
    def raw_count(self) -> int:
        """内置 + 导入 Skill + MCP 的数量，不含恒驻工具。"""
        return len(self.academic) + len(self.skills) + len(self.mcp)

    @property
    def names(self) -> list:
        return [_tool_name(schema) for schema in self.schemas]

    def has(self, name: str) -> bool:
        return name in self.names


def build_tool_pool(
    skill_mgr,
    mcp_manager,
    *,
    use_academic: bool,
    academic_tags: Optional[list],
    use_external: bool,
    external_names: Optional[list],
    mcp_enabled: Optional[bool] = None,
    media_enabled: Optional[bool] = None,
) -> ToolPool:
    """组装本轮交给模型的工具池。

    ``mcp_enabled`` 与 ``media_enabled`` 只为自检保留：默认跟随 ``feature_flags``
    的硬闸，传 ``True`` 可以核对"闸门打开时确实会进池"，无需改全局常量。
    """
    schemas: list = []
    academic: list = []
    skills: list = []
    mcp: list = []

    if use_academic and skill_mgr is not None:
        for schema in skill_mgr.get_academic_schemas(academic_tags):
            schemas.append(schema)
            academic.append(_tool_name(schema))

    if use_external and skill_mgr is not None:
        for schema in skill_mgr.get_external_schemas(external_names):
            schemas.append(schema)
            skills.append(_tool_name(schema))

    gateway_open = MCP_SERVER_TOOLS_ENABLED if mcp_enabled is None else bool(mcp_enabled)
    if use_external and gateway_open and mcp_manager is not None:
        for schema in (getattr(mcp_manager, "tool_schemas", None) or {}).values():
            server_name = schema.get("server", "Unknown Server")
            if external_names and server_name not in external_names:
                continue
            schemas.append({
                "type": schema.get("type", "function"),
                "function": schema.get("function", {}),
            })
            mcp.append(_tool_name(schema))

    always: list = []
    from src.core.agent.runtime import _ALWAYS_TOOLS

    media_open = (
        MEDIA_GENERATION_TOOLS_ENABLED if media_enabled is None else bool(media_enabled)
    )
    always_keys = list(ALWAYS_TOOL_KEYS)
    if media_open:
        always_keys.extend(MEDIA_TOOL_KEYS)

    for key in always_keys:
        schema = _ALWAYS_TOOLS.get(key)
        if schema is not None:
            schemas.append(schema)
            always.append(key)

    if skill_mgr is not None:
        present = set(_tool_name(schema) for schema in schemas)
        for key in DEFAULT_TOOL_KEYS:
            schema = (getattr(skill_mgr, "academic_schemas", None) or {}).get(key)
            if schema is not None and key not in present:
                schemas.append(schema)
                always.append(key)

    pool = ToolPool(schemas=schemas, academic=academic, skills=skills,
                    mcp=mcp, always=always)
    logger.debug(
        "Tool pool assembled: academic=%d skills=%d mcp=%d always=%d total=%d "
        "(academic tags=%s, external=%s, mcp gateway=%s)",
        len(academic), len(skills), len(mcp), len(always), len(schemas),
        academic_tags or "all", use_external, gateway_open,
    )
    return pool
