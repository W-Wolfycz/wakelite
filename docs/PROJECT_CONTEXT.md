# WakeLite 项目上下文（交接文档）

> 本文档是 wakelite 的会话交接与长期上下文。新 session 接手前先读：工作区 `AGENTS.md`（规则权威）→ 本文件（插件现状与语义决策）→ `main.py` / 测试文件。
> 最近更新：2026-12-14。维护方式：语义决策、部署状态、守卫边界变化时更新对应章节，过时内容删除。

## 一、当前状态快照（2026-12-14 13:20 实测）

| 项 | 状态 |
|---|---|
| 工作区版本 | **1.4.3**（metadata.yaml），**未提交、未发布** |
| git HEAD / origin main | `10cda65` = v1.4.2 |
| tags | v1.4.0 / v1.4.1 / v1.4.2；v1.3.6、v1.3.7 已下架 |
| 未提交批次 | 6 修改（CHANGELOG/README/_conf_schema/main.py/metadata.yaml/test）+ 3 未跟踪（`astrbot_version.py`、`persona_resolver.py`、`docs/`）；代码最新改动 2026-12-12 13:22 → **3 天确认线 2026-12-15 13:22** |
| 测试端（本机） | 已同步（main.py/schema/metadata/两个新模块字节与时间完全一致），AstrBot **4.30.4** |
| 部署端 laptop | 已部署 1.4.3，AstrBot **4.30.4**，**已在线上跑**（2026-12-14 日志有 wakelite INFO、零 ERROR、无 wakelite Traceback）→ reload 验收通过 |
| CHANGELOG 1.4.3 日期 | 写的是 2026-12-11；**提交时必须改成实际提交日** |

## 二、未提交批次（= 未来 1.4.3）的内容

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

### 窗口续期（只认有效接话）

- 刷新：信号命中 / @ / 指令（勾选 `command`）/ **request 判定通过** / **response 发送过滤通过**
- 不刷新：窗口闸放行；判定未过、发送被丢弃（也不记锚点）
- 语义：窗口长度 = 活跃超时；活跃期间时间因子≈1，实际概率 ≈ `prob × 距离因子`

### 免打扰时段（`quiet_hours`，scope 全压）

- 多段 `HH:MM-HH:MM`，支持跨午夜；按宿主机本地时间
- 时段内 `on_message` 早退：全部信号 + 窗口都不生效（@ 也不开窗）
- 三个防跨时段点：on_message 早退 / `inject_wake_hint` 放弃排队请求（仅限带唤醒标记的事件，指令与其他插件的 LLM 请求不受影响）/ `block_declined_reply` 丢弃已生成回复（不记锚点）
- @ 与指令由 AstrBot 核心处理，插件无法压制——这是边界不是缺陷

### 黑名单（`blacklist_users`，template + ids 列表）

- 每条 `{"__template_key": "entry", "ids": [...], "sources": [...]}`；`__template_key` 必须带（缺了 UI 报「未命名条目」）
- sources 留空 = 全部 8 源；@/指令不归黑名单管
- 迁移：1.3.5 旧列表（合并进一个 ids）、1.3.6/1.3.7 跟随黑名单（scopes 的 at/command 丢弃）、1.4.0 id 单数条目 → 全部自动转 ids 列表，幂等

### 日志与测试哲学（用户明令）

- **未启用/跳过类不打日志**；DEBUG 判定链记录每次「通过/不通过」（人格名未命中、概率未过阈值、CD、复读、黑名单拦截等）；INFO 只记结果事件（唤醒原因/拒绝/加载）
- **激进精简**：失效即用户可见的行为测试不守卫（两问判留），只留静默失效类；已删 13 条清单及理由见 git 历史（1.4.3 批次的 test diff）

## 四、测试现状（49 项，2026-12-14 复跑全绿 0.77s）

运行：`& 'C:\Users\Administrator\AppData\Local\AstrBot\backend\python\python.exe' -m pytest wakelite/test -q`（cwd 在插件父目录）

- 分布：跟随窗口闸门 16、人格 4.30 兼容 6、消息入口分支 8、黑名单解析迁移 6、免打扰 5、其余（曲线/衰减/提示注入/拒绝工具/分流）8
- 全部 57→44→49 的演进：合并同函数用例 → 激进删除可见失效类 → 免打扰 +5
- **守卫空白（激进精简的已知代价，失效=用户可见+DEBUG 可定位）**：指向过滤（`_targets_only_others`）、黑名单运行时屏蔽、短句复读豁免——这三块没有任何测试，回归靠用户反馈
- 测试桩：`_install_astrbot_stubs()` 注入假 astrbot 模块；桩 `astrbot.__version__ = "4.29.3"` 固定走旧 API 分支；`PersonaManager` 桩支持 3/4 元组、`personas_v3`、`acm` 会话覆盖
- 变异：仅兼容模块写测试时跑过 3 条基准（正则锚定/阈值/对话补齐）+ 免打扰 4 条 + 删除后抽查 7 条；不维护登记表

## 五、部署状态与流程

- **测试端**（本机 `C:\Users\Administrator\.astrbot`）：AstrBot **4.30.4**；随时 robocopy 同步，排除清单见 AGENTS
- **部署端 laptop**（`C:\Users\Wolfycz\.astrbot`，用户 wolfy）：AstrBot **4.30.4**；2026-12-12 按 zip+scp+解压+ACL 流程部署 1.4.3，2026-12-14 日志确认已在线上运行且无异常——**验收已完成，不需再冒烟**
- **4.29.3 已不在任何一端**：旧 API 分支今后只由测试桩（`astrbot.__version__ = "4.29.3"`）覆盖，真实环境不再回归它
- GitHub 仍是 1.4.2（`10cda65`）；README 图片走 jsDelivr CDN（`@main` 分支），提交后自动生效

## 六、待办与决策点

1. **提交 1.4.3**：单笔提交（含 4.30 适配 + 免打扰 + 测试重构 + 本 docs）；提交日 ≠ 2026-12-11 时改 CHANGELOG 标题日期；是否 push / 发 Release 由用户决定
2. ~~laptop reload 验收~~ 已于 2026-12-14 完成（线上日志正常，见第五节）
3. 头脑风暴候选（市场调研后筛过，未做）：精力节流（滑窗 bot 发言占比→概率乘数）、唤醒原因透传给 LLM、决策环形日志+查询指令、正则关键词、手动持续跟随指令（须 `@filter.command` 注册）、冷场救场、闭嘴状态机、gate 第三档 `llm`（小模型判定）
4. 明确不做（别的模组领地）：消息合并防抖（本地 debounce/continuous_message/message_merger 三件套已覆盖）、主动发言/冷场主动话题（灵犀 AIF / proactive_chat）、情绪/TTS/独立 WebUI

## 七、竞品速查（2026-12-12 调研）

- [灵犀 smart_wakeup](https://github.com/MagicalYuYu/astrbot_plugin_smart_wakeup)：功能最全的节律引擎（AIF 主动发言/五路退却/静默时段/精力/心流/冷场救场）；其静默时段只管主动发言、被点名仍应答——wakelite 免打扰选了更严格的全压
- [smart_wake](https://github.com/Mikachiyo/astrbot_plugin_smart_wake)：关键词抽签 + Jev 模型两级漏斗；闭嘴状态机；决策日志
- [wake_enhance](https://github.com/Soulter/astrbot_plugin_wake_enhance)：正则唤醒 + 持续唤醒指令
- [group_chat_plus](https://github.com/Him666233/astrbot_plugin_group_chat_plus)：factor 概率乘数 + 拟人状态机
- 防抖类（本地参考：debounce / continuous_message / message_merger）：与 wakelite 互补不冲突

## 八、已知边界

- response 闸对持续流式回复不生效（流式不经过 `on_decorating_result`）
- 免打扰期间 @ 不开窗；时段结束后需要新的唤醒才能进入跟随态
- request 闸判定通过即续期（即使 LLM 最终生成失败）
- 1.3.7 分组结构升级后「启用跟随窗口」需手动勾选（无法区分用户显式关闭，有意保留）
- 旧 API（4.29.x）分支已无真实宿主可验：将来若回到 4.29 环境，先跑测试桩 + 部署端导入验证再上
- 本 session 之外接手时注意：wakelite 代码修复归插件自己的 session，工作区 AGENTS 明令其它 session 只记录不动代码

## 九、接手最短路径

1. 读工作区 `AGENTS.md`（规则权威：提问机制、goal、未提交改动 3 天确认、测试哲学、部署授权边界）
2. 读本文件到第八节，再 `git -C wakelite status --short` + `git log --oneline -3` 核对版本与批次是否仍如第一节
3. 跑基线（cwd = `D:\AI\dsh\plugin`）：`& 'C:\Users\Administrator\AppData\Local\AstrBot\backend\python\python.exe' -m pytest wakelite\test -q` → 期望 **49 passed**
4. 改代码前确认：是否已被授权动这个插件、是否要升版本（未升过才升）、CHANGELOG 标题日期按**实际提交日**
5. 同步：测试端随意 robocopy；**部署端 laptop 必须等用户明确指令**，走 zip+scp+解压+`icacls` 流程
