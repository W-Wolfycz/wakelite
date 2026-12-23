# WakeLite 项目上下文（交接文档）

> 本文档是 wakelite 的会话交接与长期上下文。新 session 接手前先读：工作区 `AGENTS.md`（规则权威）→ 本文件（插件现状与语义决策）→ `main.py` / 测试文件。
> 最近更新：2026-12-23。维护方式：语义决策、部署状态、守卫边界变化时更新对应章节，过时内容删除。

## 一、当前状态快照（2026-12-23 实测）

| 项 | 状态 |
|---|---|
| 工作区版本 | **1.5.0**（metadata.yaml），**已提交（本地 HEAD）、未 push、未打 tag** |
| git HEAD | 1.5.0 单笔提交（窗口概率与热度避让、Bot 消息回显捕获、暂停 WakeLite 唤醒指令/工具、群最新消息距离衰减、窗口提示阶梯、追问豁免进窗口取消）；父提交为 1.4.3 |
| origin main / tags | GitHub 仍是 `10cda65` = v1.4.2（1.4.3、1.5.0 都只在本地）；tags v1.4.0 / v1.4.1 / v1.4.2 |
| 未提交批次 | 空 |
| 测试端（本机） | 已同步 1.5.0（含 2026-12-23 改动），AstrBot **4.30.4**（插件重载由用户在 WebUI 触发） |
| 部署端 laptop | 线上仍是 2026-12-17 的 1.5.0，本次并入 1.5.0 的改动未推部署端 |
| CHANGELOG 1.5.0 日期 | 2026-12-23，与提交日一致 |

## 二、已提交批次 1.4.3（`a102185`）的内容

1. **人格解析适配 AstrBot 4.30**（唯一破坏性改动：`resolve_selected_persona` 签名/返回值变化）
   - 新增 `astrbot_version.py`：`parse_version`（锚定正则）/ `read_host_version` / `HostVersion.at_least`
   - 新增 `persona_resolver.py`：版本分支选新旧 API；4.30 分支三条守卫（会话强制优先/一致不重查/已删除保持配置侧）；调用点只取前两项
   - **版本读取最简（用户明令 2026-12-12）**：`read_host_version` 直接 `parse_version(astrbot.__version__)`，不做 import/属性兜底——读不到让 AttributeError 抛出来；解析失败才 None → WARNING 按旧版走
   - 与工作区 AGENTS「代码简化：不为离谱操作兜底（2026-12-14）」同源：缺失宿主元信息只记 WARNING 走默认路径，不搭回退链
   - 方案全文：`AstrBot-Knowledge/upgrade-notes/4.30-plugin-tasklist.md`；参考实现：`time_awareness/integrations/`
   - **两端宿主已升到 4.30.4**（2026-12-14 实测，13 个自维护插件同批兼容完毕）：新 API 分支在真实环境跑通；旧 API 分支此后只有测试桩覆盖
2. **免打扰时段 `quiet_hours`**（scope：窗口+智能信号全压，用户选定）
3. 测试文件重构：同函数多用例合并、全部 docstring 三要素、乱码清理、激进精简（见第五节）

另：黑名单 template+ids 列表格式已在 1.4.2 发布；4.30 卡点的修复本体是 `main.py:550` 的 `resolve_persona(...)` 调用（返回 3/4 元组都只取前两项，会话人格由调用方用 `conversation_persona_id` 二次覆盖）。

## 三、唤醒状态机与语义决策（用户明令，勿重新发明）

### 窗口闸（request / response 二选一，`follow_up.gate`）

- 窗口内信号未命中 → **窗口闸直接放行**（不掷骰），带 `wakelite_wake_source="window"` 进入 LLM 候选
- `request`（默认）：LLM 请求前按「时间 × 消息距离」终判，未过 `stop_event` 丢弃
- `response`：照常请求，发送前过滤（未过丢弃；**持续流式不生效**）
- **信号唤醒带标记，两个阶段都不重判**（信号与时间无关）
- 黑名单按 source 拦截：window 源可单独屏蔽；无标记的 LLM 请求不受影响

### 窗口刷新（固定：只认普通回复发出）

- 窗口只在 Bot 普通回复实际发出时刷新（`block_declined_reply` 正常发送路径，白名单群、`follow_up.enabled`、`window > 0`、存在 `wakelite_msg_ts`，且不是指令回复）
- 不刷新：指令回复、@/引用 Bot、7 个信号命中、追问豁免命中、窗口闸放行、请求/发送闸通过、判定未过、回复被拒绝/被过滤、入口被免打扰跳过的消息（无 `wakelite_msg_ts`）
- **消息序号/窗口 Bot 消息数**：`on_message` 收到白名单群消息 +1；Bot 实际发出的每条消息（含分段、指令回复、工具直接发送，只要平台回显到）通过 `message_sent` 回显各 +1，并计入当前窗口的 `_window_bot_msgs`。每条插件回复发出时先按 1 条暂记（推进 seq、窗口活跃时计窗口 Bot 消息数），平台第一条回显在 10 秒内到达时替换该暂记、后续分段叠加；回显不可用时暂记保留，即每条回复计 1 条。依赖 NapCat 上报自身消息（与 chat_memory 同通道）；工具直接发送且回显不可用时无法计数。
- **距离因子**：`gx = clamp(max(0, 判断时刻最新群消息序号 - 本条消息到达时序号) / gap, 0, 1)`；最新序号包含 Bot 发出的消息；本条就是最新消息时距离 0、不衰减。时间因子仍用窗口起点（最近刷新时间）。
- 追问只在窗口内生效，窗口过期后不再有追问救援（`rescue` 已移除）；追问豁免只跳过概率判断，仍是窗口消息：注入窗口取消/拒绝工具与阶梯/热聊提示，受 WakeLite 唤醒暂停约束。
- 语义：窗口长度 = 活跃超时；活跃期间时间因子≈1，实际概率 ≈ `prob × 距离因子`
- 要屏蔽某唤醒源用 `blacklist_users` 的 sources

### 免打扰时段（`quiet_hours`，scope 全压）

- 多段 `HH:MM-HH:MM`，支持跨午夜；按宿主机本地时间
- 时段内 `on_message` 早退：全部信号 + 窗口都不生效（@ 也不开窗）
- **只在插件入口判断**（2026-12-17 用户明令）：`inject_wake_hint` / `block_declined_reply` 不再判免打扰；时段开始前已排队/已生成的回复照常完成（延迟几秒可接受）；入口被跳过的消息没有 `wakelite_msg_ts`，回复发出时不会开启/刷新窗口
- @ 与指令由 AstrBot 核心处理，插件无法压制——这是边界不是缺陷

### 窗口概率动力学（1.5.0，curve 五档 + 热度避让独立开关）

用户要解决的两件事：LLM 在窗口唤醒里容易插入别人的激烈交锋；用户问完 Bot 后马上补一句（无 @）却没人接。方案由 GPT 构思；用户 2026-12-15 多轮追令后定形：智能不是衰减形状（从 curve 撤出），改为**独立的热度避让开关**，与任意曲线正交相乘。

- **curve 五档**：`constant/linear/exponential/smooth/power`（默认 linear），纯衰减形状，时间/距离共用
- **统一公式**：`P = prob × shape(时间) × shape(距离) × 让路系数`；`让路系数`：`s = 热度 H`（用户 2026-12-16 明令：只判断 H，轮转度 R 再说），`H ≤ 0.5` 时为 1（概率不变），`H > 0.5` 时 `1 − yield × (H − 0.5) / 0.5`，最活跃（H=1）时 `1 − yield`。合成用**乘积**（smart 时代的 min 已废）——避让关闭时即 1.4.x 老公式
- **热度避让 `heat_yield`**（bool，默认开）：独立开关；关闭时无场面判断，heat_count/yield/dense_hint 一并失效
- **窗口距离上限 `gap`**（默认 8，0-100，0 = 不启用）：只管距离因子——判断窗口消息时，本条消息与当前群聊最新消息之间的序号差达到该值时距离因子归零、窗口概率归零；Bot 实际发出的每条消息（含分段）推进最新消息序号；旧平铺 `follow_up_gap` 恢复迁移
- **热度触发条数 `heat_count`**（int，默认 8，1-100）：窗口期内群聊合计约发满这么多条就触发（单个发言人最多记一半条数，表情/图片按半条计；Bot 自己的消息在 on_message 入口早退、不记，其他 Bot 包括分流 Bot 照常计入）
- **热度统计时长与窗口长度绑定（用户 2026-12-16 明令）**：回看最近 window 秒内的群聊消息，衰减时间常数 = window/2；不再单独设 heat_window 键；窗口长度 window 同时管跟随窗口与热度统计
- **热度 H** = `1 − exp(−Σ min(单人质量, heat_count/2) / (heat_count/ln2))`：样本 `(时间戳, 发送者, 权重)`，按 `exp(−Δt/(window/2))` 衰减，纯表情/图片权重 0.5；总质量到 heat_count 时 H 恰 0.5（活跃阈值 = dense_hint 触发线；让路系数在阈值处从 1 开始线性下降）。每会话样本上限 `_RECENT_SAMPLES_MAX=64`
- **轮转度 R**：已从判定中撤出（用户 2026-12-16：改成只判断 H，R 再说）；`_rotation` 与对调用已删，后续若恢复需另定组合方式（旧方案为 `s = max(H,R)`，已废）。热度本身是指数饱和曲线，不是条数的线性函数
- **避让只压不抬**：不计算冷清加成（用户 2026-12-15 问询后确认维持）——冷清时让路系数为 1，想更主动调 `prob`
- **条件显隐**：让路三键（heat_count/yield/dense_hint）带 `"condition": {"heat_yield": true}`，关闭避让时 WebUI 不展示——语法已对核心 `default.py` 核对（嵌套 object 内引用同级 key、多 key AND、仅 UI 隐藏且配置值保留）；hint 是静态文本无独立 condition（渲染器 `ce`/`ue` 核对，结论已进 `plugin_config/schema.md`）
- **top-level 顺序（用户 2026-12-15 明令）**：`quiet_hours` 移到 `blacklist_users` 下方
- **让路只作用于窗口概率**：信号命中照常唤醒；明确 @/引用他人的消息在入口硬跳过
- **追问豁免**：`_last_bot_reply[umo]=(时间, 触发者)`——触发者 = Bot 最近一次回复所回应的那个用户（`on_decorating_result` 记 `event.get_sender_id()`），Bot 上一次回复的是别人时不算，中间别人的发言不影响（用户 2026-12-16 确认保持现状）；该用户在 `direct_followup` 秒内再发且窗口仍活跃 → gate 概率 1.0，一次兑现后 `pop`；**只在窗口内生效**，窗口过期后没有救援（2026-12-17 用户明令移除 `rescue`）；**资格按消息到达时间（`on_message` 记录 `wakelite_msg_ts`）判定，不能用 request/response Hook 执行时刻**（2026-12-16 用户报放闸偏高后修）；**超过 `window` 的部分在加载时钳制到窗口长度（DEBUG 留痕 + schema hint 说明，用户明令）**；追问不刷新窗口；**豁免只跳过概率判断，仍是窗口消息**（取消/拒绝工具、窗口提示阶梯、WakeLite 唤醒暂停都照常作用于追问）；复读过滤/多 bot 分流/黑名单仍生效
- **热聊提示**（`dense_hint`）：热度避让开启、热度 H ≥ 0.5，**且同时启用窗口的拒绝回复（cancel：enable_reject_tool 开启且 reject_tool_scopes 含 window）**时才注入「群里正聊得热，先判断是不是在对你说话」；追问豁免轮次也注入；未启用窗口 cancel 时不注入
- **暂停 WakeLite 唤醒**：管理员指令 `/wakelite stop <秒>`（省略秒数默认固定 300，显式秒数不设上限；当前群生效，默认管理员）与 LLM 工具 `wakelite_stop_wake(seconds, reason)`（`enable_cancel_wake_tool` 默认 true，对所有 wakelite 唤醒轮次注入，核心 @/指令不注入）设置当前群暂停截止时间；暂停期间关闭本插件全部唤醒源（人格名/关键词/概率/答疑/无聊/兴趣/相关性/跟随窗口/追问豁免），入口直接跳过，在途的本插件请求/回复在请求前/发送前丢弃；核心 @/指令仍由 AstrBot 处理；暂停工具调用后允许本轮发一句简短收尾，收尾轮 `wakelite_stop_wake_finish` 不被暂停丢弃且不刷新窗口
- **工具提示词分区**：拒绝/取消工具 description 只说明能力；启用后额外注入 `<WAKELITE_TOOL_HINT>` 这个 `extra_user_content_part` 说明使用条件。暂停工具 `wakelite_stop_wake` 不需要额外引导，description 直接承载何时调用与收尾说明；`<WAKELITE_WAKE_HINT>` 只放来源说明、热聊提示与窗口阶梯。拒绝工具 handler 返回 `None` 结束工具循环，发送前清空结果并 `stop_event()` 丢弃整个本轮事件，提示词不再要求调用后不输出
- **窗口提示阶梯**：按当前群 WakeLite 待处理任务数（`_pending_wake_tasks[umo]`，已由 WakeLite 唤醒但请求/回复尚未完成的消息）分 ≥1/≥3/≥6 三档逐步增强提示（默认沉默/优先取消）；唤醒时登记、请求/回复被丢弃或正常发送完成（`after_message_sent`）时释放。**`on_agent_done` 在 Agent 运行结束（含流式与异常）时兜底释放**，避免发送 Hook 不触发时 pending 计数残留。三档及工具/热聊提示文案经 Gemini 润色；**阶梯与热聊仅在 `reject_allowed`（enable_reject_tool 开启且当前 source 在 reject_tool_scopes）时注入**；未注入拒绝工具时不注入，模型没有放弃工具最终必须回复
- **拒绝回复工具提示词**：改为偏向取消——只有能明确确认消息在对自己说话且需要回应才正常回复，拿不准选择放弃
- 图表：`assets/followup-behavior.png`（时间—概率、热度—概率、交锋与追问时间轴）+ `assets/smart-formula.png`（完整公式，matplotlib mathtext 渲染）；旧 curve/surface/密度曲面图已删除
- **文案（用户 2026-12-16 明令）**：热度相关 hint（window/heat_yield/heat_count/yield/dense_hint）统一措辞（活跃度 = 热度 H；活跃阈值 0.5；让路系数/让路力度 Max）并统一以「详见 README『热度避让』」收尾；README 增 `### 热度避让` 专节（公式、统计范围、阈值例子、默认值、调参）与 `### 窗口何时刷新` 节；hint 只放概要，细节留 README
- **全量消息状态机与时间节点文档**：`docs/MESSAGE_STATE_MACHINE.md`（2026-12-16；状态定义/转移表、窗口与追问标记状态机、时间节点、长耗时场景、边界与不变量）

### 黑名单（`blacklist_users`，template + ids 列表）

- 每条 `{"__template_key": "entry", "ids": [...], "sources": [...]}`；`__template_key` 必须带（缺了 UI 报「未命名条目」）
- sources 留空 = 全部 8 源；@/指令不归黑名单管
- 迁移：1.3.5 旧列表（合并进一个 ids）、1.3.6/1.3.7 跟随黑名单（scopes 的 at/command 丢弃）、1.4.0 id 单数条目 → 全部自动转 ids 列表，幂等

### 日志与测试哲学（用户明令）

- **未启用/跳过类不打日志**；DEBUG 判定链记录每次「通过/不通过」（人格名未命中、概率未过阈值、CD、复读、黑名单拦截等）；INFO 只记结果事件（唤醒原因/拒绝/加载）
- **激进精简**：失效即用户可见的行为测试不守卫（两问判留），只留静默失效类；已删 13 条清单及理由见 git 历史（1.4.3 批次的 test diff）

## 四、测试现状（39 项，2026-12-23 复跑全绿）

运行：`& 'C:\Users\Administrator\AppData\Local\AstrBot\backend\python\python.exe' -m pytest wakelite/test -q`（cwd 在插件父目录）

- 分布（2026-12-17 按 AGENTS 新规「一个函数一个测试」归并原 56 项）：Domain 5（`sentiment.bored`、`Similarity.similarity`、`_parse_created_at`、`parse_version`、`HostVersion.at_least`）、FollowUpMath 9（`_follow_up_shape`、`_follow_up_hit_prob`、`_is_direct_followup`、`_heat`、`_yield_factor`、`_situation`、`_record_recent`、`_maintain_runtime_state`、`_in_quiet_hours`）、ConfigMigration 5（`__init__`、`_parse_blacklist_line`、`_normalize_blacklist_entries`、`_migrate_blacklist_config`、`_migrate_follow_up_config`）、AdapterCompat 4（`_get_persona_name`、`_get_bot_msgs`、`_query_chat_memory`、`_compute_my_turn`）、PersonaCompat 3（`_is_new_persona_api`、`_call_old_api`、`_call_new_api`）、Hook 4（`inject_wake_hint`、`block_declined_reply`、`_decline_reply_handler`、`on_message`）
- 全部 57→44→49→54→56→57→56→29→30→37→38→39 的演进：合并同函数用例 → 激进删除可见失效类 → 免打扰 +5 → 智能窗口 +7 → 只判断 H 时撤掉轮转度用例 → 一函数一测收紧到 29 项 → 追问到达时间修复 +`_is_direct_followup` 直测 1 项 → 唤醒暂停/距离/回显捕获/阶梯提示 +7 项 → 回显不可用兜底 +1 项 → 阶梯改按待处理任务 +1 项
- **变异抽查（2026-12-16 测试整理后做过一次，已丢弃）**：把 `_follow_up_hit_prob` 里 `prob *= _yield_factor(heat, self.yield_strength)` 换成 `pass`，只有 `test_follow_up_hit_prob` 失败（其余 28 绿）——让路乘数接线仍被守卫
- **docstring / 字符卫生（2026-12-17 过完）**：`docstring_fmt.py wakelite` 全库 0 违例（含测试文件）；`gremlins.py wakelite --exclude logo-assets` 0 命中
- **守卫空白（激进精简的已知代价，失效=用户可见+DEBUG 可定位）**：指向过滤（`_targets_only_others`）、黑名单运行时屏蔽、短句复读豁免——这三块没有任何测试，回归靠用户反馈
- 测试桩：`_install_astrbot_stubs()` 注入假 astrbot 模块；桩 `astrbot.__version__ = "4.29.3"` 固定走旧 API 分支；`PersonaManager` 桩支持 3/4 元组、`personas_v3`、`acm` 会话覆盖
- 变异：仅兼容模块写测试时跑过 3 条基准（正则锚定/阈值/对话补齐）+ 免打扰 4 条 + 删除后抽查 7 条；不维护登记表

## 五、部署状态与流程

- **测试端**（本机 `C:\Users\Administrator\.astrbot`）：AstrBot **4.30.4**；随时 robocopy 同步，排除清单见 AGENTS
- **部署端 laptop**（`C:\Users\Wolfycz\.astrbot`，用户 wolfy）：AstrBot **4.30.4**；2026-12-17 已同步旧 1.5.0，本次并入 1.5.0 的改动未推部署端；插件重载/后端重启仍由用户操作
- **4.29.3 已不在任何一端**：旧 API 分支今后只由测试桩（`astrbot.__version__ = "4.29.3"`）覆盖，真实环境不再回归它
- GitHub 仍是 1.4.2（`10cda65`）；README 图片走 jsDelivr CDN（`@main` 分支），提交后自动生效

## 六、待办与决策点

1. **1.4.3（`a102185`）+ 1.5.0（HEAD）都只在本地**：push / 打 tag / 发 Release 由用户决定，未下令前不改远端
2. ~~laptop reload 验收~~ 已于 2026-12-14 完成（线上日志正常，见第五节）
3. 用户现场验收点（1.5.0 需在真实群聊观察）：①群里多人热聊时 Bot 插话是否变少（不够就提 `yield`）；②用户问完就补一句是否被接住（没接住就加 `direct_followup`）；③是否过于主动或过于沉默（动 `prob`）；④窗口是否太短/太长（动 `window`）；⑤暂停唤醒指令/工具与阶梯提示是否减少无关接话
4. 头脑风暴候选（市场调研后筛过，未做）：决策环形日志+查询指令、正则关键词、手动持续跟随指令（须 `@filter.command` 注册）、冷场救场、闭嘴状态机、gate 第三档 `llm`（独立小模型判定；1.5.0 只做了「热聊提示」这层语义判断）
5. 明确不做（别的模组领地）：消息合并防抖（本地 debounce/continuous_message/message_merger 三件套已覆盖）、主动发言/冷场主动话题（灵犀 AIF / proactive_chat）、情绪/TTS/独立 WebUI

## 七、竞品速查（2026-12-12 调研）

- [灵犀 smart_wakeup](https://github.com/MagicalYuYu/astrbot_plugin_smart_wakeup)：功能最全的节律引擎（AIF 主动发言/五路退却/静默时段/精力/心流/冷场救场）；其静默时段只管主动发言、被点名仍应答——wakelite 免打扰选了更严格的全压
- [smart_wake](https://github.com/Mikachiyo/astrbot_plugin_smart_wake)：关键词抽签 + Jev 模型两级漏斗；闭嘴状态机；决策日志
- [wake_enhance](https://github.com/Soulter/astrbot_plugin_wake_enhance)：正则唤醒 + 持续唤醒指令
- [group_chat_plus](https://github.com/Him666233/astrbot_plugin_group_chat_plus)：factor 概率乘数 + 拟人状态机
- 防抖类（本地参考：debounce / continuous_message / message_merger）：与 wakelite 互补不冲突

## 八、已知边界

- response 闸对持续流式回复不生效（流式不经过 `on_decorating_result`）
- 免打扰期间 @ 不开窗（入口跳过，无 `wakelite_msg_ts`）；时段结束后需要新的回复才能进入跟随态
- 窗口刷新固定为 Bot 普通回复实际发出时；请求闸通过不再默认续期
- 窗口距离因子只适用于窗口源消息；直接信号唤醒不参与距离/概率判定
- 1.3.7 分组结构升级后「启用跟随窗口」需手动勾选（无法区分用户显式关闭，有意保留）
- 旧 API（4.29.x）分支已无真实宿主可验：将来若回到 4.29 环境，先跑测试桩 + 部署端导入验证再上
- 追问豁免依赖内存里的 `_last_bot_reply`：重启后丢失，重启后的第一条追问按正常窗口概率走；该机制只在 `follow_up` 开启且 `window > 0` 时生效
- 热度样本只在白名单群的正常消息路径上记录：免打扰时段不记录，时段结束后热度从零重新累积
- 热度时间常数固定为 `window/2`：`window` 调大时热度衰减变慢、统计范围更广；触发条数随 `heat_count` 走；`gap` 只管窗口期内消息上限
- 接手状态：2026-12-14 用户明确把 wakelite 交给当前 session（功能开发落本 session）；工作区 AGENTS 的「插件修复不归本 session」对本插件已由该指令让位，其它插件仍按 AGENTS 只记录不动代码

## 九、接手最短路径

1. 读工作区 `AGENTS.md`（规则权威：提问机制、goal、未提交改动 3 天确认、测试哲学、部署授权边界）
2. 读本文件到第八节，再 `git -C wakelite status --short` + `git log --oneline -3` 核对版本与批次是否仍如第一节
3. 跑基线（cwd = `D:\AI\dsh\plugin`）：`& 'C:\Users\Administrator\AppData\Local\AstrBot\backend\python\python.exe' -m pytest wakelite\test -q` → 期望 **30 passed**
4. 改代码前确认：是否已被授权动这个插件、是否要升版本（未升过才升）、CHANGELOG 标题日期按**实际提交日**
5. 同步：测试端随意 robocopy；**部署端 laptop 必须等用户明确指令**，走 zip+scp+解压+`icacls` 流程

