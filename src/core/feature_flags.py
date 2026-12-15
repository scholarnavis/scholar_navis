"""功能开关（**集中管理，唯一来源**）。

约定
----
* 每个开关只在本文件出现一次，并注明启用/停用的条件与影响范围；
* 关闭开关只隐藏**界面入口**，底层管线保持不动——恢复功能时把值改回
  即可，不要在业务代码里到处打补丁；
* 开关命名用大写下划线，表达"这件事的界面是否可用"，而不是"功能是否存在"。
"""

#: 设置页「AI Agent 与外部工具」区块的**界面入口**。
#:
#: 关闭时整个区块（MCP 服务表格、添加/导入/刷新按钮）不再创建，
#: MCPManager / SkillManager 管线不受影响，已有订阅仍会被加载。
EXTERNAL_TOOLS_SETTINGS_SECTION_ENABLED = False

#: 聊天输入区的"External Tools"开关。
#:
#: 关闭时该开关不进布局且强制置 False，避免"入口隐藏但功能仍在后台
#: 生效"的不可见状态。它只管**外部工具**（MCP 服务与自定义脚本），
#: 不决定工具过滤入口的存亡（见下一个开关）。
EXTERNAL_TOOLS_CHAT_TOGGLE_ENABLED = False

#: MCP 服务端工具是否允许进入模型工具池。
#:
#: 关闭时**后端**也拒绝：``ChatGenerationTask`` 不再把 ``MCPManager`` 收集到的
#: schema 放进 ``raw_tools``，无论调用方是界面还是 HTTP API。与上面两个只管界面
#: 入口的开关不同，这个开关是硬闸——API 请求里 ``use_external_tools=true`` 也
#: 不会让外部 MCP 工具出现在模型面前。
#:
#: 用户导入的本地 Skill 脚本不受影响：那是本机进程内执行、经过安全分析的代码，
#: 与"连接外部 MCP 服务器"是两件事，故仍由 ``use_external_tools`` 单独控制。
MCP_SERVER_TOOLS_ENABLED = False

#: 聊天输入区的工具过滤多选下拉（勾选本轮要用的内置学术工具）。
#:
#: 与 :data:`EXTERNAL_TOOLS_CHAT_TOGGLE_ENABLED` 解耦：内置学术工具是零延迟的
#: 原生能力，常年可用，筛选入口不该跟着外部工具一起消失。外部工具关闭时，
#: 菜单只列 ``[ACADEMIC]`` 标签——与后端实际加载的范围保持一致。
TOOLS_FILTER_CHAT_ENABLED = True

#: 通用 AI 生图 / 文生视频工具（``generate_image`` / ``generate_video``）是否进入模型工具池。
#:
#: 默认关闭：聚焦生命科学文献、生物数据库、工作区 Python 沙盒与证据链核心主线，
#: 避免通用多模态生成工具在每轮对话中占用工具池上下文并干扰科研工具路由。
#: 开启时恢复按需注入，底层媒体管线保持不动，一键可逆。
MEDIA_GENERATION_TOOLS_ENABLED = False
