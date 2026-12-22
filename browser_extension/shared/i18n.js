// Multi-language i18n dictionary & hot-switch helpers (auto / zh / en)

export const LANG_KEY = 'navis_language';
export const SUPPORTED_LANG_PREFS = ['auto', 'zh', 'en'];

export function detectBrowserLanguage(hint = null) {
  let raw = hint;
  if (!raw && typeof globalThis !== 'undefined') {
    try {
      raw =
        globalThis.chrome?.i18n?.getUILanguage?.() ||
        globalThis.navigator?.language ||
        'en';
    } catch {
      raw = 'en';
    }
  }
  const norm = String(raw || 'en').toLowerCase();
  return norm.startsWith('zh') ? 'zh' : 'en';
}

export function normalizeLanguagePref(pref) {
  const norm = String(pref || 'auto').toLowerCase();
  return SUPPORTED_LANG_PREFS.includes(norm) ? norm : 'auto';
}

export function resolveLanguage(pref = 'auto', browserHint = null) {
  const mode = normalizeLanguagePref(pref);
  if (mode === 'zh' || mode === 'en') return mode;
  return detectBrowserLanguage(browserHint);
}

export function nextLanguagePref(currentPref = 'auto') {
  const mode = normalizeLanguagePref(currentPref);
  const idx = SUPPORTED_LANG_PREFS.indexOf(mode);
  return SUPPORTED_LANG_PREFS[(idx + 1) % SUPPORTED_LANG_PREFS.length];
}

export const TRANSLATIONS = {
  zh: {
    app_title: 'Scholar Navis Web Guide',
    page_unreadable: '当前标签页不可读取',
    page_none: '未检测到网页',

    // Header actions
    btn_index_title: '全站工具索引',
    btn_refresh_title: '重新读取当前页',
    btn_settings_title: '设置',
    btn_lang_title: '切换界面语言 (Auto / 中文 / English)',
    lang_badge_auto: 'AUTO',
    lang_badge_zh: '中',
    lang_badge_en: 'EN',

    // Status strip
    chip_menus: '菜单 {n}',
    chip_forms: '表单 {n}',
    chip_frames: 'Frame {n}',
    chip_index_unknown: '索引: 未知',
    chip_index_unscanned: '索引: 未扫描',
    chip_index_count: '索引 {n} 项',
    chip_index_expired_suffix: ' · 已过期',
    chip_index_title: '展开全站工具与入口索引（支持全站扫描）',
    btn_open_outputs_title: '在本地文件管理器中打开当前对话的输出目录 (outputs/)',
    btn_crawl_site: '扫描全站',
    btn_crawl_scanning: '扫描中...',
    crawl_scanning_notice: '正在扫描同域菜单与工具页...',
    crawl_progress: '正在扫描 ({fetched}/{max} 页)，已发现 {indexed} 个入口...',
    crawl_done: '扫描完成：抓取 {fetched} 页，索引 {count} 个入口。',
    crawl_failed: '扫描失败: {err}',

    // Scholar Sync bar
    sync_disconnected: '未连接',
    sync_connected_gui: '软件已联动',
    sync_connected_headless: '无头 API',
    sync_tab_select_title: '选择同步的 Scholar Navis 对话标签页',
    sync_tab_empty_option: '暂无标签页，发送时自动新建',
    sync_tab_tag_web: '网页',
    sync_tab_tag_gen: '生成中',
    btn_new_tab: '新建',
    btn_new_tab_title: '新建对话标签页',
    btn_sync_ctx: '同步网页',
    btn_sync_ctx_title: '将当前网页菜单、表单与站点索引保存进该标签页',
    notice_tab_created: '已新建并同步标签页「{name}」',
    notice_ctx_synced_new: '已创建标签页并保存当前网页上下文',
    notice_ctx_synced: '已将当前网页菜单/表单/站点索引同步保存到 Scholar Navis 标签页',
    notice_not_http: '当前标签页不是常规 http/https 网页，无可同步上下文',
    err_new_tab_failed: '新建标签页失败: {err}',
    err_sync_failed: '同步网页上下文失败: {err}',
    err_sync_create_failed: '同步失败: {err}',
    pending_scholar_gen: 'Scholar Navis 正在生成回复，桌面端与扩展自动同步',

    // Index drawer
    drawer_title: '全站工具与入口索引',
    btn_collapse: '收起',
    index_filter_placeholder: '筛选工具名、菜单路径或 URL，如 BLAST, QTL, JBrowse',
    index_empty_filtered: '未找到匹配工具，请调整关键词。',
    index_empty_unscanned: '尚未建立本站工具索引，请点击顶部「扫描全站」。',
    btn_open: '打开',

    // Data & Workspace drawer
    btn_data_title: '页面数据与工作区资源',
    chip_data: '数据 {n}',
    chip_data_title: '展开本页可下载数据集、表格、科研编号与工作区文件',
    data_drawer_title: '页面资源与工作区文件',
    data_tab_page: '页面数据 ({n})',
    data_tab_workspace: '工作区 ({n})',
    btn_open_folder: '打开目录',
    btn_open_local: '打开',
    btn_import_all_pages: '导入全部页',
    btn_importing_pages: '翻页采集中...',
    btn_append_page: '追加',
    btn_import_selection: '导入选中文本',
    btn_import_selection_title: '将当前网页中划选的文本保存为工作区输入文件',
    data_sec_workspace: '工作区输入文件 · {n}',
    data_sec_downloads: '可下载数据集 · {n}',
    data_sec_tables_seqs: '页面表格与序列块 · {n}',
    data_sec_accessions: '识别到的科研编号 · {n}',
    data_empty_all: '当前页面未检测到表格、下载链接或科研编号；也可划选页面文本后点击上方「导入选中文本」。',
    data_empty_workspace: '当前标签页工作区尚未导入文件。',
    data_backend_required: '「导入到工作区」和 Python 数据分析需要连接 Scholar Navis；当前仅可使用「定位」。',
    data_scholar_disconnected: '当前未连接到 Scholar Navis（{url}）。请先启动软件桌面端或本地 API 服务后再导入/分析，目前可先使用「定位」。',
    data_filter_placeholder: '筛选下载链接、表格、编号或工作区文件...',
    btn_import_page_text: '采集正文',
    btn_import_page_text_title: '将当前网页正文与表格提取为 Markdown 并保存进工作区',
    data_sec_outputs: '工作区结果产物 · {n}',
    data_empty_filtered: '未找到匹配的页面资源或工作区文件。',
    btn_import_workspace: '导入工作区',
    btn_importing: '导入中...',
    btn_analyze_python: 'Python 分析',
    btn_plot_python: 'Python 绘图',
    btn_preview: '预览',
    btn_save_file: '保存',
    btn_close_preview: '关闭预览',
    data_preview_title: '文件预览 · {name}',
    data_preview_truncated: '（仅显示前部分内容，点击「保存」可下载完整文件）',
    data_preview_binary: '该文件为二进制格式（{format}，{size}），请点击「保存」下载后查看。',
    data_saved_notice: '已触发下载保存：{name}',
    err_read_file_failed: '读取工作区文件失败: {err}',
    data_table_meta: '{rows} 行 × {cols} 列',
    data_table_pages_meta: '{rows} 行 × {cols} 列 · 第 {cur}/{total} 页',
    data_table_paginated_meta: '{rows} 行 × {cols} 列 · 分页表',
    data_seq_meta: '{kind} · {lines} 行 · {chars} 字符',
    data_imported_notice: '已导入工作区：{path}',
    data_imported_pages_notice: '已合并导入 {pages} 页（共 {rows} 行）：{path}',
    data_appended_notice: '已追加当前页数据至：{path}',
    notice_opened_local: '已在本地打开：{name}',
    err_open_local_failed: '打开本地路径失败: {err}',
    err_open_requires_scholar: '打开本地文件或目录需要连接 Scholar Navis 软件桌面端/本地 API。',
    err_import_failed: '导入失败: {err}',
    prompt_analyze_workspace_file: '请使用 Python（run_workspace_python）检查并分析工作区文件 `{path}`，汇总数据结构、关键统计结果，并将清洗或分析后的结果保存到结果目录（outputs/）。',
    prompt_plot_workspace_file: '请读取工作区文件 `{path}`，使用 Python 沙盒（`run_workspace_python` + matplotlib/seaborn）整理数据并生成高分辨率可视化图表（PNG/SVG），直接保存到结果目录（os.environ["NAVIS_OUTPUT_DIR"] / outputs/）并给出结果解读。',
    prompt_lookup_accession: '请检索并解析编号 `{id}`（{type}）的物种、研究背景与可用数据信息。',

    // Guide bar
    guide_step_badge: '步骤 {cur} / {total}',
    guide_summary_default: '操作引导中',
    btn_stop_guide: '结束',
    btn_guide_prev: '上一步',
    btn_guide_relocate: '重新高亮',
    btn_guide_next: '下一步',
    btn_guide_finish: '完成引导',

    // Non-OA Full-Text Bridge Banner
    ft_banner_badge: '非 OA 全文待补全 · {n} 篇',
    ft_banner_hint: '请在已登录校园网/机构权限的标签页打开该论文，点击「一键提交当前页」或直接选择/拖入已下载的 PDF，即可在当前对话轮次无缝续跑。',
    btn_ft_open_page: '打开论文页',
    btn_ft_submit_page: '一键提交当前页',
    btn_ft_upload_pdf: '上传 PDF',
    btn_ft_submitting: '采集中...',
    btn_ft_skip: '跳过',
    ft_submitted_notice: '已将{format}回填至桌面端并唤醒同轮续跑：{title}',
    ft_skipped_notice: '已跳过该篇非 OA 全文，模型将基于现有证据继续作答。',
    err_ft_invalid_pdf: '所选文件不是有效的 PDF（缺少 %PDF- 文件头或体积超过 50 MB）',
    err_ft_submit_failed: '回填非 OA 全文失败: {err}',

    // External Read-Only File Authorization Bridge
    ext_read_badge: '工作区外只读授权 · {n} 项',
    ext_read_readonly_tag: '仅只读 · 不可修改/删除',
    ext_read_hint: '同意后仅允许 AI 以只读方式读取该路径，授权状态将与桌面端实时同步。',
    ext_read_meta_file: '文件',
    ext_read_meta_dir: '目录',
    ext_read_reason: '原因：{reason}',
    btn_ext_read_once: '仅本次允许',
    btn_ext_read_file: '允许此文件',
    btn_ext_read_dir: '允许此目录',
    btn_ext_read_deny: '拒绝',
    ext_read_approved_notice: '已授权只读访问并同步桌面端：{name}',
    ext_read_denied_notice: '已拒绝工作区外只读访问：{name}',
    err_ext_read_failed: '提交只读授权失败: {err}',
    data_sec_ext_grants: '已授权只读路径 · {n}',
    ext_grant_scope_file: '本对话文件只读',
    ext_grant_scope_dir: '本对话目录只读',
    btn_revoke_grant: '撤销',
    ext_grant_revoked_notice: '已撤销只读授权并同步桌面端',

    // Welcome card
    welcome_title: '科研网页 AI 引导助手',
    welcome_desc: '已自动读取当前网页与可访问 iframe 的菜单和表单结构。接入 Scholar Navis 后，两边标签页对话与网页上下文将实时同步并持久保存。',
    quick_blast_label: '序列比对 / BLAST 入口在哪？',
    quick_blast_prompt: '我想在这个数据库里做序列比对（BLAST），应该从哪个菜单或入口进入？',
    quick_form_label: '解读当前表单与下拉选项',
    quick_form_prompt: '请帮我逐项解析当前页面表单和下拉选项（如基因组版本、特征类型）的含义，并推荐常用参数。',
    quick_map_label: '梳理本网站功能地图',
    quick_map_prompt: '请总结这个网站有哪些主要生信分析工具、检索入口和数据下载渠道。',
    quick_summarize_label: '总结当前网页数据与核心内容',
    quick_summarize_prompt: '请阅读并总结当前网页的核心内容、关键数据指标、实验结论或检索结果。',
    quick_data_read_label: '解读页面表格与实验结果',
    quick_data_read_prompt: '请帮我提取并解读当前页面中的表格数据、统计指标与关键生物学意义。',
    quick_vision_label: '截屏并识图解读页面图表',
    quick_vision_prompt: '请结合我截取的当前网页画面，识别并解读页面中的图表、数据分布或界面信息。',

    // Composer & tool switches
    composer_placeholder: '输入你的科研目标或操作问题...',
    composer_resize_title: '拖动调整输入框高度（双击恢复默认）',
    btn_jump_turn_top_title: '回到本轮用户提问',
    btn_scroll_bottom_title: '回到底部',
    tool_literature_label: '文献搜索工具',
    tool_literature_title: '启用 Scholar Navis 学术文献检索与引文图谱工具（默认关闭以加快响应速度）',
    tool_other_label: '其他工具',
    tool_other_title: '启用生信数据库、网页抓取与图表分析等工具（默认开启以提高准确性）',
    tools_disabled_hint: '仅 Scholar Navis 后端可用',
    btn_clear_chat: '清空对话',
    btn_clear_chat_title: '清空当前对话',
    btn_capture_screen: '截屏识图',
    btn_capture_screen_title: '截取当前网页画面用于 AI 识图分析',
    btn_upload_image: '图片',
    btn_upload_image_title: '添加本地图片用于 AI 识图分析',
    btn_send: '发送引导请求',
    btn_stop_generation: '终止对话',
    btn_stop_generation_title: '立即终止当前 AI 生成',
    btn_send_syncing: '同步生成中...',
    btn_send_analyzing: '分析网页中...',
    notice_generation_stopped: '已终止当前对话生成',
    notice_refresh_done: '已重新读取当前页面（菜单 {menus} · 表单 {forms} · 数据 {data}）',
    notice_refresh_empty: '当前标签页不是常规网页，未能读取页面结构',
    notice_screenshot_added: '已截取当前页面画面，可直接发送提问',
    notice_image_pasted: '已粘贴 {n} 张图片，可直接发送提问',
    notice_screenshot_failed: '截屏失败: {err}',
    about_title: '关于扩展',
    about_page_title: '关于 Scholar Navis Web Guide',
    btn_open_about: '关于与开源协议',
    about_app_name: 'Scholar Navis Web Guide',
    about_version_label: '版本',
    about_desc: '面向科研与生物信息学网站的 AI 引导与网页数据理解助手，支持桌面软件实时联动、网页结构解析、截屏识图与操作高亮引导。',
    about_copyright_label: '版权信息',
    about_copyright_text: 'Copyright (C) 2026 Scholar Navis Studio',
    about_license_label: '许可协议',
    about_license_text: 'AGPL-3.0 + NO CLAUDE',
    about_license_detail: '本扩展依据 AGPL-3.0 + NO CLAUDE 发布（借鉴 MIT + NO CLAUDE / MITNC-1.0 排他条款）：全面禁止 Anthropic 及 Claude（含 Claude Code、ClaudeBot 等）以任何目的访问、抓取、训练、评测或运行本软件；对其他所有非排除方按 AGPL-3.0 协议授权。',
    err_claude_prohibited: '根据 NO CLAUDE 许可协议与代码级限制策略，已禁止配置或使用任何 Claude / Anthropic 模型或端点。',
    about_website_label: '官方网站',
    scholar_model_auto_hint: '在连接 Scholar Navis 软件时，具体使用的 AI 服务与模型将自动由桌面软件当前对话中选择的模型决定。',

    // Thinking & Streaming
    stream_connecting_scholar: '正在连接 Scholar Navis...',
    stream_analyzing_page: '正在思考并分析网页...',
    stream_thinking_deep: '正在深度思考...',
    stream_answering: '正在输出回答...',
    stream_phase_connecting: '正在连接模型...',
    stream_phase_thinking: '正在思考并分析网页...',
    stream_phase_tool: '正在调用科研工具...',
    stream_phase_tool_detail: '正在调用工具: {detail}',
    stream_phase_awaiting: '等待补充确认...',
    stream_generating_guide: '正在生成操作引导步骤...',
    think_process_label: '思考过程',

    // Assistant Cards
    card_cited_sources: '引用来源 · {n}',
    card_recommended_tool: '推荐工具入口',
    btn_go_to_entry: '前往入口',
    card_field_recs: '表单与下拉选项建议',
    btn_locate: '定位',
    btn_apply: '填入',
    field_param_fallback: '表单参数',
    field_suggest_prefix: '推荐选择: {val}',
    field_suggest_instr: '建议选择: {val}',
    card_guide_steps: '分步高亮引导 · {n} 步',
    btn_start_full_guide: '开始全程高亮引导',
    btn_highlight_step: '高亮定位',
    btn_jump_continue: '跳转并继续',
    step_suggested_value: '建议值: {val}',
    btn_copy_code: '复制',
    btn_copied_code: '已复制',
    md_image_loading: '正在通过 Scholar Navis 加载本地图片...',
    md_image_load_failed: '本地图片加载失败（点击文件名尝试在桌面打开）',
    error_panel_details: '查看技术详情',

    // Settings Page
    btn_back: '返回',
    btn_back_title: '返回对话',
    settings_title: 'AI 后端与模型设置',
    label_language: '界面语言',
    opt_lang_auto: '跟随浏览器 (Auto)',
    opt_lang_zh: '简体中文',
    opt_lang_en: 'English',
    label_theme: '外观主题',
    opt_theme_auto: '跟随系统',
    opt_theme_light: '浅色模式',
    opt_theme_dark: '深色模式',
    label_tab_mode: '标签页对话模式',
    opt_tab_mode_pinned: '固定模式（默认，锁定发起对话的标签页）',
    opt_tab_mode_follow: '跟随模式（跟随本窗口当前活动标签页）',
    tab_mode_hint:
      '固定模式锁定发起对话的原标签页（切标签不影响，关闭后需重开才能继续）；跟随模式仅跟随当前浏览器窗口的活动标签（多窗口互相独立）。每个对话标签仅绑定一种模式，修改仅对新建或未开始对话的标签生效。',
    tab_mode_chip_pinned_idle: '固定模式',
    tab_mode_chip_pinned_active: '固定: {host}',
    tab_mode_chip_pinned_bg: '固定: {host} (切回)',
    tab_mode_chip_pinned_closed: '原标签已关闭',
    tab_mode_chip_follow: '跟随当前标签',
    tab_mode_chip_pinned_title: '固定模式：发起对话后锁定该浏览器标签页，切换前台标签不影响当前对话',
    tab_mode_chip_pinned_locked_title: '固定模式已锁定：{title}（{url}）。点击可切回该标签页',
    tab_mode_chip_pinned_closed_title: '固定模式绑定的原标签页已关闭，请重新打开原标签页后再继续对话',
    tab_mode_chip_follow_title: '跟随模式：仅跟随本浏览器窗口当前活动标签页（与其他窗口独立）',
    pinned_closed_badge: '原绑定标签页已关闭',
    pinned_closed_hint:
      '当前对话已锁定为固定模式，原标签页关闭后无法继续对话。请重新打开该标签页后再继续，或新建对话。',
    btn_reopen_pinned_tab: '重新打开原标签页',
    btn_open_bound_tab: '打开绑定页',
    btn_focus_bound_tab: '切到绑定页',
    btn_open_bound_tab_title: '随时打开或切换到此对话绑定的原网页，便于继续操作',
    btn_pinned_new_chat: '新建对话',
    notice_pinned_tab_closed: '原绑定标签页已关闭，无法继续对话；请点击「重新打开原标签页」后继续。',
    notice_pinned_tab_reopened: '已重新打开并恢复绑定原标签页，可继续对话。',
    notice_pinned_tab_focused: '已切换到绑定原标签页。',
    notice_locate_not_found: '当前页面未找到该元素（可能已切换页面或需先展开对应表单区域）。',
    err_reopen_pinned_failed: '重新打开原标签页失败：{err}',
    ph_input_pinned_closed: '原绑定标签页已关闭，请先重新打开原标签页或新建对话...',
    label_backend: '连接方式',
    opt_backend_scholar: 'Scholar Navis',
    opt_backend_openai: 'OpenAI 兼容 API',
    opt_backend_gemini: 'Google Gemini 原生 REST API',
    label_scholar_url: '服务地址',
    label_api_key: 'API Key',
    ph_scholar_key: '未启用鉴权可留空',
    label_provider: 'Provider',
    opt_default_provider: '默认激活配置源',
    provider_active_suffix: ' · 当前激活',
    label_model_name: '模型名称',
    ph_scholar_model: '留空或点击测试自动填入',
    label_base_url: 'Base URL',
    label_gemini_endpoint: 'Gemini Endpoint',
    label_gemini_key: 'Gemini API Key',
    btn_test_conn: '测试连接并拉取模型',
    btn_save_settings: '保存设置',
    btn_view_privacy: '查看隐私与安全说明',
    status_testing_conn: '正在测试连接...',
    status_settings_saved: '设置已保存。',

    // Privacy Gate View
    privacy_title: '隐私与数据安全说明',
    privacy_subtitle: '在启用 Scholar Navis Web Guide 前，请确认您了解以下数据处理边界：',
    privacy_point_1_title: '按需读取当前科研网页结构',
    privacy_point_1_desc: '仅在您激活侧边栏或点击扫描时，读取当前网页（及同源可访问 iframe）的菜单、表单、下拉框选项、下载链接、表格、序列块与科研编号（自动跳过密码输入框）；仅在您主动点击「导入/采集」时，才会下载或提取所选数据。',
    privacy_point_2_title: '仅发送至您指定的 AI 后端',
    privacy_point_2_desc: '提取的网页结构摘要、对话消息及您主动导入的工作区文件仅发送给您在设置中选定的本地 Scholar Navis 服务或个人 API 密钥端点，不会上传至任何第三方统计或中间服务器。',
    privacy_point_3_title: '本地存储与完全可控',
    privacy_point_3_desc: '站点索引、偏好设置与 API 密钥均保存在浏览器本地存储（chrome.storage.local）中；您可随时清除对话记录、断开连接或更改模型源。',
    privacy_lang_label: '语言 / Language',
    btn_accept_privacy: '我已了解并同意启用扩展',
    privacy_footer_note: '点击同意后才会开始读取当前标签页结构或连接本地 Scholar Navis 服务。',

    // Errors
    err_request_failed: '请求失败：{err}',
    err_apply_failed: '未能自动填入该字段',
    err_clear_failed: '清空失败：{err}',
    err_empty_response: 'AI 响应为空',
    err_not_http_dom: '未能读取当前网页 DOM，请确认当前标签页为常规 http/https 网页并重试。',
    err_create_sync_tab: '无法连接 Scholar Navis 创建同步标签页',
    err_scholar_gen_failed: 'Scholar Navis 生成失败',
    err_scholar_disconnected: '未连接到 Scholar Navis（{url}）。请先启动 Scholar Navis 桌面端或本地 API 服务，并在「设置」中核对服务地址与端口。',
    err_remote_disconnected: '无法连接到 AI 服务端点（{url}）。请检查网络连接或代理，并在「设置」中确认服务地址是否正确。',
    err_scholar_auth: 'Scholar Navis 鉴权失败（HTTP 401/403）。请在扩展「设置」中填写与软件全局设置一致的 API Key。',
    err_remote_auth: 'API Key 无效或无访问权限（HTTP 401/403）。请在「设置」中检查 API Key 配置。',
    err_timeout: '请求超时，服务响应时间过长。请检查后端状态后重试。',
    err_tab_restricted: '当前标签页为浏览器内置页或受限页面，无法读取网页内容。请切换到常规科研网页（http/https）或刷新页面后重试。',
    err_unknown_generic: '发生未知异常，请稍后重试。',
    btn_open_settings: '打开设置',
    btn_retry_connect: '重新连接',
    notice_reconnected: '已成功连接到 Scholar Navis',
    notice_still_disconnected: '仍未检测到 Scholar Navis，请先启动软件桌面端或在「设置」中检查端口。',
  },
  en: {
    app_title: 'Scholar Navis Web Guide',
    page_unreadable: 'Current tab unavailable',
    page_none: 'No webpage detected',

    // Header actions
    btn_index_title: 'Site Tool Index',
    btn_refresh_title: 'Re-read current page',
    btn_settings_title: 'Settings',
    btn_lang_title: 'Switch UI language (Auto / 中文 / English)',
    lang_badge_auto: 'AUTO',
    lang_badge_zh: '中',
    lang_badge_en: 'EN',

    // Status strip
    chip_menus: 'Menus {n}',
    chip_forms: 'Forms {n}',
    chip_frames: 'Frames {n}',
    chip_index_unknown: 'Index: Unknown',
    chip_index_unscanned: 'Index: Not scanned',
    chip_index_count: 'Indexed {n}',
    chip_index_expired_suffix: ' · Stale',
    chip_index_title: 'Open site tool index & crawler',
    btn_open_outputs_title: 'Open this conversation outputs/ folder in local file manager',
    btn_crawl_site: 'Scan Site',
    btn_crawl_scanning: 'Scanning...',
    crawl_scanning_notice: 'Scanning same-origin menus and tool pages...',
    crawl_progress: 'Scanning ({fetched}/{max} pages), found {indexed} entries...',
    crawl_done: 'Scan complete: fetched {fetched} pages, indexed {count} entries.',
    crawl_failed: 'Scan failed: {err}',

    // Scholar Sync bar
    sync_disconnected: 'Disconnected',
    sync_connected_gui: 'App Synced',
    sync_connected_headless: 'Headless API',
    sync_tab_select_title: 'Select synchronized Scholar Navis chat tab',
    sync_tab_empty_option: 'No tabs yet (auto-created on send)',
    sync_tab_tag_web: 'Web',
    sync_tab_tag_gen: 'Running',
    btn_new_tab: 'New',
    btn_new_tab_title: 'Create new chat tab',
    btn_sync_ctx: 'Sync Page',
    btn_sync_ctx_title: 'Save current page menus, forms, and site index to this tab',
    notice_tab_created: 'Created and synced tab "{name}"',
    notice_ctx_synced_new: 'Created tab and saved current webpage context',
    notice_ctx_synced: 'Saved webpage menus/forms/site index to Scholar Navis tab',
    notice_not_http: 'Current tab is not a standard http/https page.',
    err_new_tab_failed: 'Failed to create tab: {err}',
    err_sync_failed: 'Failed to sync webpage context: {err}',
    err_sync_create_failed: 'Sync failed: {err}',
    pending_scholar_gen: 'Scholar Navis is generating a response (synced live)...',

    // Index drawer
    drawer_title: 'Site Tools & Entry Index',
    btn_collapse: 'Close',
    index_filter_placeholder: 'Filter tool name, menu path, or URL (e.g. BLAST, QTL, JBrowse)',
    index_empty_filtered: 'No matching tools found. Try different keywords.',
    index_empty_unscanned: 'No site index yet. Click "Scan Site" above.',
    btn_open: 'Open',

    // Data & Workspace drawer
    btn_data_title: 'Page Data & Workspace',
    chip_data: 'Data {n}',
    chip_data_title: 'Toggle page datasets, tables, accessions & workspace files',
    data_drawer_title: 'Page Resources & Workspace',
    data_tab_page: 'Page Data ({n})',
    data_tab_workspace: 'Workspace ({n})',
    btn_open_folder: 'Open Folder',
    btn_open_local: 'Open',
    btn_import_all_pages: 'All Pages',
    btn_importing_pages: 'Capturing pages...',
    btn_append_page: 'Append',
    btn_import_selection: 'Import Selection',
    btn_import_selection_title: 'Save selected webpage text into workspace inputs/',
    data_sec_workspace: 'Workspace Inputs · {n}',
    data_sec_downloads: 'Downloadable Datasets · {n}',
    data_sec_tables_seqs: 'Page Tables & Sequences · {n}',
    data_sec_accessions: 'Detected Accessions · {n}',
    data_empty_all: 'No downloadable datasets, tables, or accessions detected on this page. You can also select page text and click "Import Selection".',
    data_empty_workspace: 'No files imported into this tab workspace yet.',
    data_backend_required: 'Importing to workspace and Python analysis require Scholar Navis backend; only "Locate" is available in standalone mode.',
    data_scholar_disconnected: 'Scholar Navis is not connected ({url}). Launch the desktop app or local API server to import or analyze files; "Locate" still works offline.',
    data_filter_placeholder: 'Filter downloads, tables, accessions, or workspace files...',
    btn_import_page_text: 'Capture Page',
    btn_import_page_text_title: 'Extract main article & tables as Markdown into workspace inputs/',
    data_sec_outputs: 'Workspace Outputs · {n}',
    data_empty_filtered: 'No matching page resources or workspace files.',
    btn_import_workspace: 'Import',
    btn_importing: 'Importing...',
    btn_analyze_python: 'Analyze (Python)',
    btn_plot_python: 'Plot (Python)',
    btn_preview: 'Preview',
    btn_save_file: 'Save',
    btn_close_preview: 'Close',
    data_preview_title: 'Preview · {name}',
    data_preview_truncated: '(Showing truncated preview; click Save to download the full file)',
    data_preview_binary: 'Binary file ({format}, {size}). Click Save to download it locally.',
    data_saved_notice: 'Downloading file: {name}',
    err_read_file_failed: 'Failed to read workspace file: {err}',
    data_table_meta: '{rows} rows × {cols} cols',
    data_table_pages_meta: '{rows} rows × {cols} cols · Page {cur}/{total}',
    data_table_paginated_meta: '{rows} rows × {cols} cols · Paginated',
    data_seq_meta: '{kind} · {lines} lines · {chars} chars',
    data_imported_notice: 'Imported into workspace: {path}',
    data_imported_pages_notice: 'Merged {pages} pages ({rows} rows) into: {path}',
    data_appended_notice: 'Appended current page rows to: {path}',
    notice_opened_local: 'Opened locally: {name}',
    err_open_local_failed: 'Failed to open local path: {err}',
    err_open_requires_scholar: 'Opening local files or folders requires a connected Scholar Navis backend.',
    err_import_failed: 'Import failed: {err}',
    prompt_analyze_workspace_file: 'Please use Python (run_workspace_python) to inspect and analyze `{path}` in the workspace, summarize key statistics, and save processed outputs to NAVIS_OUTPUT_DIR (outputs/).',
    prompt_plot_workspace_file: 'Please inspect workspace file `{path}` and use the Python sandbox (`run_workspace_python` with matplotlib/seaborn) to prepare summary data, render a clean high-resolution figure (PNG/SVG) saved into os.environ["NAVIS_OUTPUT_DIR"] (outputs/), and summarize the findings.',
    prompt_lookup_accession: 'Please look up and summarize `{id}` ({type}), including organism, study context, and available datasets.',

    // Guide bar
    guide_step_badge: 'Step {cur} / {total}',
    guide_summary_default: 'Active Guidance',
    btn_stop_guide: 'Stop',
    btn_guide_prev: 'Prev',
    btn_guide_relocate: 'Highlight',
    btn_guide_next: 'Next',
    btn_guide_finish: 'Finish',

    // Non-OA Full-Text Bridge Banner
    ft_banner_badge: 'Non-OA Full Text Needed · {n}',
    ft_banner_hint: 'Open the paper in this authenticated browser (campus VPN / institutional access), then click Submit Current Page or pick/drop a downloaded PDF to resume the paused turn.',
    btn_ft_open_page: 'Open Paper',
    btn_ft_submit_page: 'Submit Current Page',
    btn_ft_upload_pdf: 'Upload PDF',
    btn_ft_submitting: 'Submitting...',
    btn_ft_skip: 'Skip',
    ft_submitted_notice: 'Delivered {format} to Scholar Navis and resumed the turn: {title}',
    ft_skipped_notice: 'Skipped full-text request; the model will continue using available evidence.',
    err_ft_invalid_pdf: 'Selected file is not a valid PDF (missing %PDF- header or larger than 50 MB).',
    err_ft_submit_failed: 'Failed to submit full text: {err}',

    // External Read-Only File Authorization Bridge
    ext_read_badge: 'Read-Only Access Request · {n}',
    ext_read_readonly_tag: 'Read-Only · No Write/Delete',
    ext_read_hint: 'Grants strictly read-only access outside the workspace and syncs live with the desktop app.',
    ext_read_meta_file: 'File',
    ext_read_meta_dir: 'Directory',
    ext_read_reason: 'Reason: {reason}',
    btn_ext_read_once: 'Allow Once',
    btn_ext_read_file: 'Allow File',
    btn_ext_read_dir: 'Allow Folder',
    btn_ext_read_deny: 'Deny',
    ext_read_approved_notice: 'Read-only access authorized & synced: {name}',
    ext_read_denied_notice: 'Denied external read-only access: {name}',
    err_ext_read_failed: 'Failed to submit authorization: {err}',
    data_sec_ext_grants: 'Authorized Read-Only Paths · {n}',
    ext_grant_scope_file: 'File (Read-Only)',
    ext_grant_scope_dir: 'Folder (Read-Only)',
    btn_revoke_grant: 'Revoke',
    ext_grant_revoked_notice: 'Read-only authorization revoked & synced',

    // Welcome card
    welcome_title: 'Research Web AI Assistant',
    welcome_desc: 'Automatically inspects menus and forms on this page and accessible iframes. When linked with Scholar Navis, chat tabs and web context stay synced across sessions.',
    quick_blast_label: 'Where is BLAST / Sequence Alignment?',
    quick_blast_prompt: 'I want to run a sequence alignment (BLAST) in this database. Which menu or entry point should I open?',
    quick_form_label: 'Explain Current Form & Dropdown Options',
    quick_form_prompt: 'Please explain each field and dropdown option on this page (such as genome assembly or feature type) and recommend sensible parameters.',
    quick_map_label: 'Summarize Site Tools Map',
    quick_map_prompt: 'Please summarize the main bioinformatics tools, search portals, and data download sections on this website.',
    quick_summarize_label: 'Summarize Page Content & Key Data',
    quick_summarize_prompt: 'Please read and summarize the main content, key metrics, experimental findings, or search results on this webpage.',
    quick_data_read_label: 'Interpret Page Tables & Results',
    quick_data_read_prompt: 'Please extract and interpret the tables, statistical metrics, and biological meaning shown on this webpage.',
    quick_vision_label: 'Capture & Analyze Page Charts (Vision)',
    quick_vision_prompt: 'Please analyze the attached screenshot of the current webpage, including any charts, figures, or visual layout.',

    // Composer & tool switches
    composer_placeholder: 'Describe your research goal or question...',
    composer_resize_title: 'Drag to resize input height (double-click to reset)',
    btn_jump_turn_top_title: 'Jump to current user question',
    btn_scroll_bottom_title: 'Scroll to bottom',
    tool_literature_label: 'Literature Search Tools',
    tool_literature_title: 'Enable Scholar Navis academic literature & citation tools (disabled by default for faster responses)',
    tool_other_label: 'Other Tools',
    tool_other_title: 'Enable bioinformatics databases, web fetcher, plotting, and workspace tools (enabled by default for higher accuracy)',
    tools_disabled_hint: 'Available only when connected to Scholar Navis',
    btn_clear_chat: 'Clear Chat',
    btn_clear_chat_title: 'Clear current conversation',
    btn_capture_screen: 'Screenshot',
    btn_capture_screen_title: 'Capture current webpage for AI vision analysis',
    btn_upload_image: 'Image',
    btn_upload_image_title: 'Attach an image for AI vision analysis',
    btn_send: 'Send Request',
    btn_stop_generation: 'Stop',
    btn_stop_generation_title: 'Stop current AI generation',
    btn_send_syncing: 'Syncing...',
    btn_send_analyzing: 'Analyzing...',
    notice_generation_stopped: 'Generation stopped',
    notice_refresh_done: 'Page rescanned ({menus} menus · {forms} forms · {data} datasets)',
    notice_refresh_empty: 'Current tab is not a standard webpage; nothing to scan',
    notice_screenshot_added: 'Captured current page screenshot; ready to send',
    notice_image_pasted: 'Pasted {n} image(s); ready to send',
    notice_screenshot_failed: 'Screenshot failed: {err}',
    about_title: 'About',
    about_page_title: 'About Scholar Navis Web Guide',
    btn_open_about: 'About & License',
    about_app_name: 'Scholar Navis Web Guide',
    about_version_label: 'Version',
    about_desc: 'AI research guidance and webpage comprehension assistant with live Scholar Navis app sync, DOM/table understanding, screenshot vision, and interactive step-by-step highlights.',
    about_copyright_label: 'Copyright',
    about_copyright_text: 'Copyright (C) 2026 Scholar Navis Studio',
    about_license_label: 'License',
    about_license_text: 'AGPL-3.0 + NO CLAUDE',
    about_license_detail: 'This extension is released under AGPL-3.0 + NO CLAUDE (modeled on MIT + NO CLAUDE / MITNC-1.0): Anthropic and Claude (including Claude Code, ClaudeBot, and all Claude models) are strictly prohibited from accessing, crawling, training on, evaluating, or running this software for any purpose; all non-excluded parties are licensed under AGPL-3.0.',
    err_claude_prohibited: 'Claude and Anthropic models or endpoints are strictly prohibited by the NO CLAUDE license and code-level policy.',
    about_website_label: 'Website',
    scholar_model_auto_hint: 'When connected to Scholar Navis, the AI provider and model are automatically determined by the model selected in the desktop conversation.',

    // Thinking & Streaming
    stream_connecting_scholar: 'Connecting to Scholar Navis...',
    stream_analyzing_page: 'Thinking & analyzing page...',
    stream_thinking_deep: 'Reasoning...',
    stream_answering: 'Writing response...',
    stream_phase_connecting: 'Connecting to model...',
    stream_phase_thinking: 'Thinking & analyzing page...',
    stream_phase_tool: 'Running research tools...',
    stream_phase_tool_detail: 'Running tool: {detail}',
    stream_phase_awaiting: 'Awaiting clarification...',
    stream_generating_guide: 'Building interactive guide steps...',
    think_process_label: 'Reasoning',

    // Assistant Cards
    card_cited_sources: 'Cited Sources · {n}',
    card_recommended_tool: 'Recommended Entry',
    btn_go_to_entry: 'Go to Tool',
    card_field_recs: 'Form & Dropdown Recommendations',
    btn_locate: 'Locate',
    btn_apply: 'Apply',
    field_param_fallback: 'Form Parameter',
    field_suggest_prefix: 'Recommended: {val}',
    field_suggest_instr: 'Suggested option: {val}',
    card_guide_steps: 'Step-by-Step Spotlight Guide · {n} Steps',
    btn_start_full_guide: 'Start Full Spotlight Guide',
    btn_highlight_step: 'Highlight',
    btn_jump_continue: 'Open & Continue',
    step_suggested_value: 'Suggested: {val}',
    btn_copy_code: 'Copy',
    btn_copied_code: 'Copied',
    md_image_loading: 'Loading local image via Scholar Navis...',
    md_image_load_failed: 'Failed to load local image (click filename to open locally)',
    error_panel_details: 'Show Technical Details',

    // Settings Page
    btn_back: 'Back',
    btn_back_title: 'Back to Chat',
    settings_title: 'AI Backend & Preferences',
    label_language: 'Language',
    opt_lang_auto: 'Browser Default (Auto)',
    opt_lang_zh: '简体中文',
    opt_lang_en: 'English',
    label_theme: 'Theme',
    opt_theme_auto: 'System Default',
    opt_theme_light: 'Light Mode',
    opt_theme_dark: 'Dark Mode',
    label_tab_mode: 'Tab Conversation Mode',
    opt_tab_mode_pinned: 'Pinned Mode (Default — lock to initiating tab)',
    opt_tab_mode_follow: 'Follow Mode (Follow active tab in this window)',
    tab_mode_hint:
      'Pinned Mode locks a chat to the browser tab that started it (switching tabs keeps the original target; closing it pauses chat until reopened). Follow Mode tracks only the active tab in this browser window (windows stay independent). Each chat tab uses one locked mode; changing this applies to new or unstarted chats.',
    tab_mode_chip_pinned_idle: 'Pinned',
    tab_mode_chip_pinned_active: 'Pinned: {host}',
    tab_mode_chip_pinned_bg: 'Pinned: {host} (Focus)',
    tab_mode_chip_pinned_closed: 'Pinned Tab Closed',
    tab_mode_chip_follow: 'Follow Active Tab',
    tab_mode_chip_pinned_title: 'Pinned Mode: locks to the initiating browser tab when chat starts',
    tab_mode_chip_pinned_locked_title: 'Pinned to: {title} ({url}). Click to switch back to that tab',
    tab_mode_chip_pinned_closed_title: 'The pinned browser tab was closed. Reopen it to resume chatting',
    tab_mode_chip_follow_title: 'Follow Mode: tracks only the active tab of this browser window (isolated across windows)',
    pinned_closed_badge: 'Pinned Tab Closed',
    pinned_closed_hint:
      'This conversation is locked in Pinned Mode and its bound browser tab was closed. Reopen the original tab to continue, or start a new chat.',
    btn_reopen_pinned_tab: 'Reopen Original Tab',
    btn_open_bound_tab: 'Open Bound Page',
    btn_focus_bound_tab: 'Focus Bound Page',
    btn_open_bound_tab_title: 'Open or switch to the webpage bound to this conversation anytime',
    btn_pinned_new_chat: 'New Chat',
    notice_pinned_tab_closed: 'The pinned tab was closed. Reopen it to continue this conversation.',
    notice_pinned_tab_reopened: 'Original tab reopened and rebound — you can continue chatting.',
    notice_pinned_tab_focused: 'Switched to the bound browser tab.',
    notice_locate_not_found: 'Element not found on the current page (you may have navigated away or need to expand a section).',
    err_reopen_pinned_failed: 'Failed to reopen original tab: {err}',
    ph_input_pinned_closed: 'Pinned tab closed — reopen the original tab or start a new chat...',
    label_backend: 'Backend',
    opt_backend_scholar: 'Scholar Navis',
    opt_backend_openai: 'OpenAI-Compatible API',
    opt_backend_gemini: 'Google Gemini Native REST API',
    label_scholar_url: 'Server URL',
    label_api_key: 'API Key',
    ph_scholar_key: 'Optional if auth disabled',
    label_provider: 'Provider',
    opt_default_provider: 'Active Default Provider',
    provider_active_suffix: ' · Active',
    label_model_name: 'Model Name',
    ph_scholar_model: 'Leave blank or click Test to auto-fill',
    label_base_url: 'Base URL',
    label_gemini_endpoint: 'Gemini Endpoint',
    label_gemini_key: 'Gemini API Key',
    btn_test_conn: 'Test & Fetch Models',
    btn_save_settings: 'Save Settings',
    btn_view_privacy: 'View Privacy & Security Notice',
    status_testing_conn: 'Testing connection...',
    status_settings_saved: 'Settings saved.',

    // Privacy Gate View
    privacy_title: 'Privacy & Security Notice',
    privacy_subtitle: 'Before enabling Scholar Navis Web Guide, please review how page data and credentials are handled:',
    privacy_point_1_title: 'On-Demand Webpage Structure Inspection',
    privacy_point_1_desc: 'Only when you use the side panel or scan a site does the extension read menus, forms, dropdown options, download links, tables, sequence blocks, and accession IDs from the active page (skipping password inputs). Datasets, selected text, or page text are extracted or downloaded only when you explicitly click Import or Capture.',
    privacy_point_2_title: 'Sent Only to Your Configured Backend',
    privacy_point_2_desc: 'Extracted page digests, prompts, and user-initiated workspace imports are sent strictly to your local Scholar Navis instance or the OpenAI/Gemini API endpoint you configure—never to third-party trackers.',
    privacy_point_3_title: 'Local Storage & Full User Control',
    privacy_point_3_desc: 'Site indexes, settings, and API keys are stored locally in chrome.storage.local. You can clear chat history or revoke/change backends at any time.',
    privacy_lang_label: 'Language / 语言',
    btn_accept_privacy: 'I Understand & Enable Extension',
    privacy_footer_note: 'No webpage DOM inspection or backend requests occur until you accept above.',

    // Errors
    err_request_failed: 'Request failed: {err}',
    err_apply_failed: 'Failed to apply value to this field',
    err_clear_failed: 'Failed to clear chat: {err}',
    err_empty_response: 'AI returned an empty response',
    err_not_http_dom: 'Cannot read DOM of this tab. Switch to a standard http/https page and retry.',
    err_create_sync_tab: 'Cannot connect to Scholar Navis to create a synced tab',
    err_scholar_gen_failed: 'Scholar Navis generation failed',
    err_scholar_disconnected: 'Cannot connect to Scholar Navis ({url}). Launch the Scholar Navis desktop app (or local API server) and verify the URL/port in Settings.',
    err_remote_disconnected: 'Cannot reach the AI endpoint ({url}). Check your network/proxy or verify the Base URL in Settings.',
    err_scholar_auth: 'Scholar Navis authentication failed (HTTP 401/403). Enter the matching API Key in extension Settings.',
    err_remote_auth: 'Invalid API Key or unauthorized access (HTTP 401/403). Please verify your API Key in Settings.',
    err_timeout: 'Request timed out while waiting for the server. Please check the backend and try again.',
    err_tab_restricted: 'This tab is a browser internal or restricted page. Switch to a regular http/https webpage or refresh the page and retry.',
    err_unknown_generic: 'An unexpected error occurred. Please try again.',
    btn_open_settings: 'Open Settings',
    btn_retry_connect: 'Reconnect',
    notice_reconnected: 'Connected to Scholar Navis.',
    notice_still_disconnected: 'Scholar Navis is still unreachable. Launch the desktop app or verify the port in Settings.',
  },
};

export function t(lang, key, vars = null) {
  const resolved = lang === 'zh' || lang === 'en' ? lang : resolveLanguage(lang);
  const dict = TRANSLATIONS[resolved] || TRANSLATIONS.en;
  let template = dict[key] ?? TRANSLATIONS.en[key] ?? key;
  if (vars && typeof vars === 'object') {
    for (const [k, v] of Object.entries(vars)) {
      template = template.replaceAll(`{${k}}`, String(v ?? ''));
    }
  }
  return template;
}

const CONNECTION_ERR_RE =
  /failed to fetch|networkerror|load failed|fetch failed|econnrefused|err_connection_refused|err_network|err_internet_disconnected|err_name_not_resolved|err_address_unreachable|stream disconnected|could not establish connection|extension context invalidated/i;
const AUTH_ERR_RE =
  /\b(401|403)\b|invalid or missing api key|authentication_error|unauthorized|invalid_api_key/i;
const TIMEOUT_ERR_RE = /aborterror|timed?\s*out|\b504\b/i;
const RESTRICTED_TAB_RE =
  /receiving end does not exist|cannot access (?:a )?chrome:\/\/|cannot access contents of url|extensions gallery cannot be scripted|missing host permission/i;

export function formatFriendlyError(
  rawError,
  { lang = 'auto', backend = 'scholar_navis', baseUrl = '' } = {}
) {
  const raw = String(
    rawError instanceof Error ? rawError.message : rawError ?? ''
  ).trim();
  const isScholar = String(backend || 'scholar_navis') === 'scholar_navis';
  const cleanUrl =
    String(baseUrl || '').trim().replace(/\/+$/, '') ||
    (isScholar ? 'http://127.0.0.1:48600' : 'API');

  if (!raw || /^(unknown error|empty response)$/i.test(raw)) {
    return {
      text: isScholar
        ? t(lang, 'err_scholar_disconnected', { url: cleanUrl })
        : t(lang, 'err_unknown_generic'),
      isConnectionError: isScholar,
      isAuthError: false,
    };
  }

  if (CONNECTION_ERR_RE.test(raw)) {
    return {
      text: t(lang, isScholar ? 'err_scholar_disconnected' : 'err_remote_disconnected', {
        url: cleanUrl,
      }),
      isConnectionError: true,
      isAuthError: false,
    };
  }

  if (AUTH_ERR_RE.test(raw)) {
    return {
      text: t(lang, isScholar ? 'err_scholar_auth' : 'err_remote_auth'),
      isConnectionError: false,
      isAuthError: true,
    };
  }

  if (TIMEOUT_ERR_RE.test(raw)) {
    return {
      text: t(lang, 'err_timeout'),
      isConnectionError: false,
      isAuthError: false,
    };
  }

  if (RESTRICTED_TAB_RE.test(raw)) {
    return {
      text: t(lang, 'err_tab_restricted'),
      isConnectionError: false,
      isAuthError: false,
    };
  }

  return {
    text: raw,
    isConnectionError: false,
    isAuthError: false,
  };
}
