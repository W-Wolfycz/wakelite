# wakelite 全量消息状态机与时间节点

> 对应 1.5.0（2026-12-23，含追问豁免走窗口取消、Bot 消息回显捕获、群最新消息距离衰减、暂停 WakeLite 唤醒指令/工具、阶梯提示）。权威实现：`main.py`；测试：`test/test_wakelite.py`。
> 本文按「消息生命周期状态」「窗口状态」「追问标记状态」三个层次描述；图中省略的微小语句级分支以本表为准。

## 一、实体与状态变量

| 变量 | 作用域 | 含义 |
| --- | --- | --- |
| `event.extra["wakelite_msg_ts"]` | 单条消息 | `on_message` 记账时写入的到达时间 `t_arrive`；所有追问资格判定都用它 |
| `event.extra["wakelite_msg_seq"]` | 单条消息 | `on_message` 记账时写入的本条消息序号，用于判断时刻计算「最新消息序号 - 本条序号」 |
| `event.extra["wakelite_wake_source"]` | 单条消息 | 唤醒来源：7 个信号源 / `"window"` / `None`（核心 @、指令等未走 `_wake`） |
| `_follow_up_start[umo]` | 会话 (UMO) | 活跃窗口起点；存在且 `now - start < window` 即窗口内 |
| `_window_bot_msgs[umo]` | 会话 (UMO) | 当前窗口内 Bot 实际发出的消息条数（平台回显每段 +1；回显不可用时每条回复按 1 条暂记），保留用于窗口消息统计 |
| `_pending_wake_tasks[umo]` | 会话 (UMO) | `{id(event): 开始时间}`：已由 WakeLite 唤醒但请求/回复尚未完成的待处理任务；数量用于 1/3/6 档阶梯提示 |
| `_window_cancel_until[umo]` | 会话 (UMO) | WakeLite 全部唤醒源暂停截止时间；`now < until` 时本插件不唤醒该群任何消息，在途请求/回复也丢弃 |
| `_last_bot_reply[umo]` | 会话 (UMO) | `(ts_reply, sender)`：Bot 最近一次发出回复时写入的追问标记；每条回复都会覆盖 |
| `_session_msg_seq[umo]` | 会话 (UMO) | 消息序号；每条通过白名单/免打扰检查的群消息 +1，每条 Bot 实际发出的消息（含分段）通过 `message_sent` 回显 +1 |
| `_last_wake[(umo, uid)]` | 会话+用户 | 最近一次唤醒该用户消息的时间，用于 `wake_cd` |
| `_recent_msgs[umo]` | 会话 (UMO) | 最近 `window` 秒内的发言样本（时间、发送者、权重），供热度 `H` 统计 |
| `_follow_up_active(now, umo)` | 方法 | 窗口状态查询；过期时 `pop(_follow_up_start[umo])` 并返回 false |

## 二、消息生命周期状态机

### 2.1 状态定义

| 状态 | 含义 |
| --- | --- |
| `M0 Entry` | `on_message` 收到消息，尚未通过入口守卫 |
| `M1 Recorded` | 已通过守卫并写入 `t_arrive`、`seq`、热度样本、`in_window` |
| `M2 Screened` | 已通过目标过滤、核心唤醒检查、空消息检查，进入分流/资格计算 |
| `M3 SignalEval` | 正在按固定顺序评估 7 个信号 |
| `M4 Woken` | `is_at_or_wake_command == True`，等待 LLM 请求钩子；附带 `source` |
| `M5 LLMRunning` | 请求已通过请求闸，等待/正在由 LLM 生成 |
| `M6 SendGate` | 到达发送前钩子 `block_declined_reply`，可能被过滤、拒绝或发送 |
| `M7 Sent` | 回复实际发出，已写 `_last_bot_reply`；平台每条实际发出的消息（含分段）随后经 `message_sent` 回显推进 `seq` / `_window_bot_msgs` |
| `M8 Dropped` | 未唤醒 / 主动忽略 / 过滤 / 丢弃（终态） |
| `M9 CoreOwned` | 核心 @ / 指令唤醒：插件侧 `on_message` 已返回，不参与窗口闸；核心继续走 LLM（后续钩子见 source=None） |

### 2.2 `on_message` 转移表（按顺序执行）

`on_message` 是一条消息进入插件后的第一道完整闸门：先过滤无关消息，再做会话记账，接着判断是核心唤醒、窗口内接话还是普通信号唤醒。下表按代码真实执行顺序列出所有分支；任何一行的 `return` 都表示插件对这条消息的处理到此结束，后面列出的步骤不会再跑（但这不妨碍 AstrBot 核心按自己的逻辑处理 @ 或指令）。

| 阶段 | 触发条件（中文说明 + 关键变量） | 具体动作（白话） | 结果 |
| --- | --- | --- | --- |
| 入口 `M0` | 消息发送者就是 Bot 自己（`uid == bid`） | 直接返回，不记序号、不记热度、不记 `t_arrive` | `M8 Dropped` |
| 入口 `M0` | 消息不在白名单群（群号为空，或 `group_id` 不在 `whitelist_groups`） | 直接返回，插件不处理非白名单群 | `M8 Dropped` |
| 入口 `M0` | 当前处于免打扰时段（`_in_quiet_hours()` 为真） | 记日志并返回；此时不写会话序号 `seq`、不写到达时间 `t_arrive`、不记热度样本，插件侧全部唤醒停止；@ 和指令仍由框架核心处理 | `M8 Dropped` |
| 入口 `M0` | 本群 WakeLite 唤醒暂停中（`_window_cancel_remaining(umo, now) > 0`，来自 `/wakelite stop` 或 `wakelite_stop_wake`） | 记日志并返回；本插件全部唤醒源关闭，不记账/不开窗/不刷新窗口；核心 @/指令仍由 AstrBot 处理 | `M8 Dropped` |
| 记账 `M1` | 通过入口守卫 | 取 `t_arrive = now` 写入事件 `wakelite_msg_ts`，写入 `wakelite_msg_seq = seq`；会话消息序号 `seq` 加 1；登记 `_session_seq_seen`；惰性清理过期状态；计算 `plain = _get_plain(event)`；把本条消息记入最近发言样本（有文本权重 1.0，纯表情/图片权重 0.5）；顺手检查窗口是否已过期（`in_window = _follow_up_active(t_arrive, umo)`，过期就清掉 `_follow_up_start[umo]` 与 `_window_bot_msgs[umo]`） | `M1 Recorded` |
| 目标过滤 `M1` | 消息只指向别人（例如 @ 他人或引用他人），且不满足「窗口内 + 配置允许回应 @ 他人」这个例外 | 记日志并返回，不进入唤醒判定；也就是说窗口外永远不响应明确对别人的消息，窗口内只有 `allow_other_at` 打开时才放行 | `M8 Dropped` |
| 核心检查 `M2` | 通过目标过滤，且框架已把 `event.is_at_or_wake_command` 置为真（核心识别到 @、指令或引用 Bot） | 只记日志并返回，不进入插件信号链；不刷新窗口 | `M9 CoreOwned` |
| 核心检查 `M2` | 框架没有标核心唤醒，且消息没有有效文本（`plain` 为空） | 记日志并返回，空消息不参与后续判定 | `M8 Dropped` |
| 窗口/分流 `M2` | 有文本，且当前窗口活跃（`in_window == True`） | 记 `is_my_turn = True`（窗口内不参与多 bot 分流）；随后继续检查唤醒 CD、历史与信号 | 进入 CD 检查 |
| 窗口/分流 `M2` | 有文本，且当前不在窗口内（`in_window == False`） | 按多 bot 分流规则算 `is_my_turn`；窗口外没有追问救援，同用户补话也按普通信号链判定 | 进入 CD 检查 |
| 唤醒 CD | 不在窗口内，且配置了 `wake_cd > 0`，距该用户上次唤醒还不到 `wake_cd` 秒 | 记日志并返回，避免同一用户短时间内反复触发；窗口内不受此限制 | `M8 Dropped` |
| 历史/复读 | 未被 CD 拦下 | 读取 Bot 近期回复（`reread_msgs` 用于复读比对，`similarity_msgs + ages` 用于相关性，都受 `bot_msgs_maxlen` 限制）；如果当前文本被判定为复读，直接记日志返回 | `M8 Dropped` 或继续 |
| 信号评估 `M3` | 进入信号链，按固定顺序依次检查人格名、关键词、概率、答疑、无聊、兴趣、相关性 | 每个信号命中/超过阈值后调用 `_wake(source=对应信号)`：写入 `wakelite_wake_source`、刷新 `_last_wake`；`_wake` 成功后调用方立即返回。特别地，人格名对所有 bot 都检查，其余信号要求 `is_my_turn` 为真 | `M4 Woken(source=信号源)` |
| 信号评估 `M3` | 某个信号本来命中，但 `_wake` 被唤醒源黑名单拦下 | `_wake` 不设置唤醒并直接返回；调用方仍按「已处理」返回，所以本消息不会继续尝试后面的信号 | `M8 Dropped` |
| 信号评估 `M3` | 人格名检查之后发现 `!is_my_turn`（多 bot 分流没轮到本 bot） | 记日志并返回，后续关键词、概率等信号不评估 | `M8 Dropped` |
| 信号评估 `M3` | 所有信号都未命中，但仍在窗口内（`in_window == True`） | 调 `_wake(source="window", reason="跟随窗口闸放行")` 让消息进入 LLM 管线。`source="window"` 的 `_wake` 只记来源和 `_last_wake`，**不会**刷新窗口起点；概率判定在后面的请求闸或发送闸 | `M4 Woken(source="window")` |
| 信号评估 `M3` | 所有信号都未命中，且不在窗口内 | 插件放弃这条消息，不唤醒 | `M8 Dropped` |
| 已唤醒 `M4` | 以上任一分支成功把消息标为唤醒 | 后续进入 LLM 请求钩子（见第三节）；带 `source="window"` 的消息要在 `inject_wake_hint` 或 `block_declined_reply` 再过一次窗口概率闸 | `M5` / `M6` / `M8` |

一句话串起来：**先过滤（自己、非白名单、免打扰、唤醒暂停）→ 记账并判断窗口 → 窗口内直接跳过分流、窗口外按分流 → 过 CD 与复读 → 跑信号链 → 信号都没中就由窗口闸放行 → 最后在 LLM 请求前或发送前做窗口概率判定；窗口起点只在 Bot 普通回复实际发出时刷新**。

### 2.3 信号链（S9 内部顺序）

1. **人格名**：所有 bot 都执行（不受多 bot 分流影响）。`persona_name_prob > 0` 时取当前会话人格名；若名字出现在 `plain` 中且 `random < persona_name_prob` → `_wake(source="persona_name")` → 返回；否则记录并继续。
2. `if !is_my_turn` → 返回（非本 bot 分流轮次；窗口内 `is_my_turn` 恒为 true）。
3. **关键词**：命中任一关键词且 `random < keyword_prob` → `_wake(source="keyword")`；命中但概率未过则继续。
4. **概率信号**：`random < prob` → `_wake(source="probability")`。
5. **答疑**：`ask_threshold < 1` 时 `sentiment.ask(plain)`；`score > ask_threshold` → `_wake(source="ask")`。
6. **无聊**：`bored_threshold < 1` 时 `sentiment.bored(plain)`；`score > bored_threshold` → `_wake(source="bored")`。
7. **兴趣**：`interest_threshold < 1` 且配置了兴趣词时 `interest.calc_interest(plain)`；`score > interest_threshold` → `_wake(source="interest")`。
8. **相关性**：`similar_threshold < 1` 且存在 `similarity_msgs` 时计算相似度（带 `ages` 时间衰减）；`sim > similar_threshold` → `_wake(source="similarity")`。
9. 全部未命中：若 `in_window`，执行窗口闸放行 `_wake(source="window")`；否则结束。

### 2.4 `_wake()` 公共动作

```
_window_cancel_remaining(umo, now) > 0 -> 记日志并 return（本群唤醒暂停，所有源）
_is_wake_blocked(uid, source) 为真 -> 记日志并 return（不设置唤醒）
event.is_at_or_wake_command = True
event.extra["wakelite_wake_source"] = source
_last_wake[(umo, uid)] = now
log(reason)
```

- 7 个信号源：`persona_name`、`keyword`、`probability`、`ask`、`bored`、`interest`、`similarity`。
- `_wake` 只负责唤醒，不刷新窗口起点。
- 核心 @/指令不走 `_wake`，因此没有 `wakelite_wake_source`；后续 `inject_wake_hint` 不会把它当 `source="window"` 做窗口闸判定。

## 三、LLM 请求与发送前 Hook 状态机

### 3.1 `inject_wake_hint`（`@filter.on_llm_request`，请求前）

```
t_req = time.time()
arrival = event.get_extra("wakelite_msg_ts", t_req)
```

按顺序：

| 条件 | 动作 | 结果 |
| --- | --- | --- |
| 取消暂停 | `source != None && _window_cancel_remaining(umo,t_req)>0` | 记日志，`stop_event()` 丢弃本插件唤醒请求（含信号/窗口/追问；核心 source=None 不拦） | `M8 Dropped` |
| `source == "window" && gate == "request"` | 计算 `p = _follow_up_hit_prob(umo, event.extra["wakelite_msg_seq"], t_req, uid, arrival)`；若 `p <= 0 || random >= p`：记日志，`stop_event()` | `M8 Dropped` |
| 同上 | 若通过：继续（不刷新窗口） | 进入提示注入判断 |
| `gate == "response"` 或 `source != "window"` | 跳过请求前概率判定 | 进入提示注入判断 |
| `reject_allowed = enable_reject_tool && source in reject_tool_scopes`；`cancel_wake_allowed = enable_cancel_wake_tool && source != None`；`dense_hint = dense_hint && heat_yield && reject_allowed && source=="window" && H>=0.5`；`escalation_hint` 仅 `source=="window" && reject_allowed`，按 `_pending_wake_tasks[umo]` 数量 1/3/6 档生成 | 全部为空 → `return`（LLM 请求照常继续） | `M5 LLMRunning` |
| 有任一提示/工具 | 追加临时 `TextPart <WAKELITE_WAKE_HINT>`（`_no_save`）；按需在 `req.func_tool` 注入 `wakelite_decline_reply` / `wakelite_stop_wake`（保留已有工具） | `M5 LLMRunning` |

`_follow_up_hit_prob` 内部顺序（S15）：

```
若 _follow_up_start 不存在 或 window <= 0 -> return 0.0
若 !follow_up_enabled 或 now < start 或 now - start >= window -> return 0.0  # 窗口过期即作废，追问也必须在窗口内
若 uid 非空 且 _is_direct_followup(umo, uid, arrival):
    pop(_last_bot_reply[umo]); return 1.0      # 先于概率公式，一次性消费
x  = clamp((t_gate - start)/window, 0, 1)
latest = _session_msg_seq.get(umo, msg_seq)  # 包含 Bot 发出的每条消息（平台回显分段各 +1）
gx = clamp(max(0, latest - msg_seq) / gap, 0, 1)  # gap>0 才乘；本条就是最新时 gx=0
P  = prob × shape(curve, x) × shape(curve, gx) × 让路系数(H)
```

- `t_gate` 在 request 闸为 `t_req`，在 response 闸为 `t_resp`；`arrival` 始终是消息到达时间。
- 让路系数：`H <= 0.5` 时为 1；`H > 0.5` 时为 `1 - yield × (H - 0.5) / 0.5`；关闭 `heat_yield` 时恒为 1。
- 热度：`H = 1 - exp(-S / (heat_count / ln2))`，`S = Σ_i min(m_i, heat_count/2)`，`m_i = Σ_j w_j × exp(-Δt_j / (window/2))`，`w_j = 1`（有文本）/ `0.5`（纯表情/图片）；Bot 自己的消息不计，其他 Bot 计入。

### 3.2 `block_declined_reply`（`@filter.on_decorating_result(priority=100)`，发送前）

| 顺序 | 条件 | 动作 | 结果 |
| --- | --- | --- | --- |
| 1 | `wakelite_declined` 为真 | `stop_event(); clear_result(); log`；释放 pending task | `M8 Dropped`（LLM 已拒绝） |
| 1.5 | `source != None && result != None && !wakelite_stop_wake_finish && _window_cancel_remaining(umo,now)>0` | 记日志，`clear_result(); stop_event()`；释放 pending task（本插件全部唤醒的在途回复丢弃；核心无 source 不拦） | `M8 Dropped` |
| 2 | `follow_up_enabled && gate=="response" && source=="window" && result != None && !wakelite_stop_wake_finish` | `t_resp=time.time(); arrival=event.get_extra("wakelite_msg_ts", t_resp); seq=event.get_extra("wakelite_msg_seq", _session_msg_seq.get(umo,0)); p=_follow_up_hit_prob(umo, seq, t_resp, sender, arrival)`；若 `p<=0 || random>=p`：`clear_result(); stop_event(); log; return`；释放 pending task | `M8 Dropped` |
| 2 通过 | 同上且 `p` 通过 | 继续（不刷新窗口） | 进入 3 |
| 3 | `follow_up_enabled && window > 0 && result != None` 且白名单群 | 回复实际发出：`sent_at = time.time()`；若存在 `wakelite_msg_ts` 且不是指令回复且暂停未生效：`_follow_up_start[umo] = sent_at`；`_last_bot_reply[umo] = (sent_at, event.get_sender_id())`；正常发送（暂停期间的收尾轮也走这里但不刷新窗口） | `M7 Sent`（记录已发回复） |
| 4 | 其他情况 | 不记录锚点/标记、不刷新窗口 | 正常发送或由其他插件处理 |

- `_decline_reply_handler(reason)` 独立路径：`event.extra["wakelite_declined"]=True`、`clear_result()`、返回 `None`；工具循环据此结束（DONE），随后本 Hook 第 1 行清空并 `stop_event()` 丢弃整个本轮事件，无需模型自行停止输出。
- `gate="response"` 时 `inject_wake_hint` 不计算窗口概率；只有第 3 步在发送前判定。流式回复不经过 `on_decorating_result`，所以 response 闸对持续流式不生效。
- 被拒绝、response 闸未过、结果为空时，第 3 步不会执行，因此不写 `_last_bot_reply`，也不刷新窗口。
- 窗口起点只在第 3 步写：Bot 普通回复实际发出时，且消息必须经过插件入口（存在 `wakelite_msg_ts`）；指令回复不刷新窗口（仍写追问标记）。`@`/引用、信号命中、追问豁免、请求/发送闸通过、窗口闸放行都不刷新。
- `_stop_wake_handler`：设置暂停时间与 `event.extra["wakelite_stop_wake_finish"]=True`，返回一句收尾提示字符串（由工具循环回传模型），不清理 result；模型随后输出一句简短收尾，本 Hook 1.5/2 对其豁免并跳过窗口刷新。
- **待处理任务（pending task）**：`_wake` 成功时把当前事件登记进 `_pending_wake_tasks[umo]`；`inject_wake_hint` 暂停/请求闸丢弃、`block_declined_reply` 暂停/响应闸/拒绝丢弃时释放；正常发送完成后 `@filter.after_message_sent` 的 `release_pending_after_sent` 释放；**`@filter.on_agent_done` 的 `release_pending_on_agent_done` 在 Agent 运行结束（含流式与异常）时兜底释放**；无结果时在发送前释放。阶梯按该数量排 1/3/6 档，且仅在 `reject_allowed` 时注入。
- **Bot 消息回显**：平台 `message_sent` 每条实际发出的消息（含分段、工具直接发送）由插件后台订阅捕获；`_handle_bot_echo` 在窗口活跃时推进 `_session_msg_seq[umo]` 与 `_window_bot_msgs[umo]`。回复发送时先暂记 1 条并登记 `_pending_echo_replies[umo]`（10 秒宽限）；宽限内第一条回显只替换该暂记，后续分段再各 +1；回显不可用时暂记保留为 1 条（用于重开窗口后的统计，不用于阶梯）。
- 免打扰只在 `on_message` 入口判断，`inject_wake_hint` / `block_declined_reply` 不再重复判断；时段开始前已排队或已生成的回复照常完成。

## 四、窗口状态机（每个 UMO 独立）

| 状态 | 判定 | 进入条件（时间） |
| --- | --- | --- |
| `W_CLOSED` | `_follow_up_start` 不存在，或已过期被清除 | 初始；或窗口过期后下一次 `on_message` 调用 `_follow_up_active` 时清除 |
| `W_OPEN(start)` | `start` 存在且 `t_arrive - start < window` | 仅普通回复实际发出时写 `start` |

写入 / 刷新 `_follow_up_start[umo]` 的唯一节点：

| 来源 | 节点 | 时间值 | 条件 |
| --- | --- | --- | --- |
| Bot 普通回复发出 | `block_declined_reply` 正常发送路径 | `sent_at` | 非指令回复；`follow_up_enabled && window>0 && result != None`；白名单群；存在 `wakelite_msg_ts` |

- 指令回复、@/引用、7 个信号命中、追问豁免、闸门通过、窗口闸放行、判定未过、回复被拒绝/被过滤、入口被免打扰跳过的消息都不刷新。
- **过期**：没有后台定时器；只有 `on_message` 开头的 `_follow_up_active(t_arrive, umo)` 检查并 `pop`，以及 `_follow_up_hit_prob` 发现 `now` 已超出窗口时直接返回 0。
- 窗口内 (`W_OPEN`)：`in_window=true`；`is_my_turn` 强制为 true（不参与多 bot 分流）；`wake_cd` 不检查；允许 `allow_other_at` 控制指向他人的消息；无信号命中时走 `_wake(source="window")` 进入请求管线。
- 窗口外 (`W_CLOSED`)：正常 `_compute_my_turn` 分流、检查 `wake_cd`；没有追问救援，同用户补话也按普通信号链判定。
- `source="window"` 的 `_wake` 不写 `start`；窗口闸放行不续期。

## 五、追问豁免标记状态机（每个 UMO 独立）

| 状态 | 判定 | 进入 / 转移 |
| --- | --- | --- |
| `R_NONE` | `_last_bot_reply.get(umo)` 不存在 | 初始；或命中豁免时被 `pop` |
| `R_ACTIVE(sender, ts_reply)` | 最近一次回复发送时写入 | 每次 `block_declined_reply` 正常发送（`window>0 && result != None`）都覆盖；发送者取 `event.get_sender_id()` |
| 逻辑过期 | `arrived_at - ts_reply` 不在 `[0, direct_followup]` 或发送者不同 | 无自动清除；下一次判定/覆盖时失效；`_maintain_runtime_state` 按 `ts_reply` 清理 |

资格与消费规则：

1. `_is_direct_followup(umo, uid, arrived_at)` 为真当且仅当：`direct_followup > 0`、`uid` 非空、标记存在、`sender == uid`、`0 <= arrived_at - ts_reply <= direct_followup`。
2. `direct_followup` 在加载时被钳制到 `<= window`（`window > 0` 时）。
3. `_follow_up_hit_prob` 先检查 `_follow_up_start` 存在、`follow_up_enabled` 且窗口在 `now` 时仍活跃（`now - start < window`）；否则返回 0.0。再在公式之前检查豁免；命中则 `pop` 标记并返回 `1.0`（跳过 `prob × time × distance × 让路系数`）。
4. 资格用 `arrived_at`（消息到达时间），不是 `t_req` / `t_resp`。`arrived_at < ts_reply`（回复前已发出）永远不算；`ts_reply <= arrived_at <= ts_reply + direct_followup` 即使排队/生成很久仍算，但闸门判定时窗口必须仍然活跃。
5. 每条回复都会重新写标记；所以同一用户持续在每个回复后 `direct_followup` 秒内接话时，可连续获得 1.0 豁免（当前语义，未改变）。
6. 窗口过期后没有救援：`on_message` 不再为追问唤醒/开窗，`_follow_up_hit_prob` 在窗口过期时返回 0；同用户补话按普通信号链判定。
7. 信号唤醒（`source=keyword` 等）不消费豁免标记；但如果随后回复正常发送，会覆盖写新标记。

## 六、时间节点（全部来自 `time.time()`）

| 符号 | 采集位置 | 用途 |
| --- | --- | --- |
| `t_arrive` | `on_message` 通过白名单与免打扰守卫后；写入 `wakelite_msg_ts` | `_follow_up_active` 过期检查、`_is_direct_followup` 资格、`_wake` 的 `now`、`_last_wake`；热度样本时间戳 |
| `t_req` | `inject_wake_hint` 开头 | request 闸的 `now`：时间进度 `x`、热度衰减；不刷新窗口 |
| `t_resp` | `block_declined_reply` 的 response 闸分支 | response 闸的 `now`；不刷新窗口 |
| `sent_at` | `block_declined_reply` 正常发送路径的 `time.time()` | 写 `_last_bot_reply=(sent_at, sender)`；非指令回复且存在 `wakelite_msg_ts` 时刷新窗口起点 |
| `t_queue` | `t_req - t_arrive` | 事件调度/排队延迟；不影响资格，只影响公式中的 `now` |
| `t_gen` | `t_resp - t_req` | LLM 生成耗时；不刷新窗口，不修改标记 |
| `start` | 最新一次回复发送时写入的 `_follow_up_start[umo]` | 窗口区间 `[start, start + window)` |

## 七、典型长耗时场景

### A. request 闸（默认）

1. 回复发送时刻 `T0`：写 `marker=(T0, U)`；`_last_bot_reply=(T0,U)`，窗口起点刷新为 `T0`。
2. 用户 `U` 消息在 `T0+10s` 到达：`t_arrive=T0+10s` 在 `[T0, T0+direct_followup]` 内；若队列延迟 `T_req=T0+60s` 才到 request 闸（窗口 120s 内仍活跃），`_follow_up_hit_prob` 仍用 `arrival` 命中并在 `pop` 后返回 1.0；通过不续期，随后普通回复发出时再刷新为发送时刻。
3. 旧消息在 `T0-2s` 到达、`T0+3s` 才到 request 闸：`arrival < T0` 为负，不合格，按普通 `p` 判定。不会因为 `t_req` 靠近 `T0` 而白拿豁免。

### B. response 闸

1. 旧 `marker=(T0,U)`；`M1` 到达 `T0+5s`，`M2` 到达 `T0+8s`；两条都在窗口内进入 LLM。
2. `M1` 在 `t3` 到达发送前闸：`arrival(M1)=T0+5s` 满足资格且窗口仍活跃 → 通过（1.0）；回复实际发出时刷新窗口起点为 `t3`（普通回复），并写新标记 `(t3,U)`。
3. `M2` 在 `t4` 到达发送前闸：`arrival(M2)=T0+8s`；若 `M2` 的到达早于 `t3`，即使 `t4 - t3` 很小也不命中新标记（负差），只能按普通概率判定。不会出现「一条回复的标记级联豁免所有在途消息」。
4. 注意：`M2` 先到达闸时谁消费旧标记由执行顺序决定；旧标记最多被消费一次。

### C. 长窗口

`window` 很大时，`in_window` 长期为 true，消息走 S9 窗口闸 → request/response 闸。窗口起点只在 Bot 普通回复实际发出时刷新，所以每次普通回复都会把 `start` 刷新到最新发送时间，窗口持续滚动；被回复用户在每次回复后 `direct_followup` 秒内接话且窗口仍活跃时可持续 1.0 豁免。若 `direct_followup=0` 则关闭豁免。当前实现保留「每次回复重新发放」语义。

## 八、边界与不变量

- `follow_up.enabled=false` 或 `window<=0`：不打开/不刷新窗口；`_follow_up_hit_prob` 对缺少 `start` 或未启用返回 0；不写锚点/标记（`block_declined_reply` 要求 `window>0`）。
- `direct_followup=0`：豁免关闭；即使有标记也永远不命中；窗口过期后豁免不生效。
- 免打扰时段：只在 `on_message` 入口判断；入口直接返回（不写 `t_arrive`/`seq`/热度样本）；`inject_wake_hint`/`block_declined_reply` 不再判断免打扰，时段开始前已排队/已生成的回复照常完成；入口被跳过的消息没有 `wakelite_msg_ts`，回复发出时不刷新窗口。
- 黑名单：`_wake` 被拦不置唤醒并立即返回（普通信号路径不再评估后续信号）；`@`/指令不归黑名单管。
- 多 bot 分流：窗口内强制本 bot 接话；窗口外 `_compute_my_turn` 决定是否评估信号与概率类；人格名信号在所有 bot 上都评估（人格名之后仍检查 `is_my_turn`）。
- 复读：在所有信号之前执行；命中直接丢弃，不写标记。
- 拒绝工具：`reject_tool_scopes` 内的来源注入 `wakelite_decline_reply`；调用后标记 `wakelite_declined`，发送前清空并停止；提示词改为偏向取消。窗口消息（含追问豁免）仍按窗口取消/提示逻辑处理。
- 取消唤醒工具/指令：`wakelite_stop_wake`（所有 wakelite 唤醒轮次注入，配置开关默认开）与管理员 `/wakelite stop <秒>` 设置 `_window_cancel_until[umo]`；暂停期间关闭本插件全部唤醒源（人格名/关键词/概率/答疑/无聊/兴趣/相关性/跟随窗口/追问豁免），在 `on_message` 入口跳过，在途请求/回复在 request/send 丢弃；核心 @/指令无 source 不受影响；暂停工具调用后本轮可发一句收尾：handler 返回收尾提示字符串、设置 `wakelite_stop_wake_finish`，block 允许该轮通过且不刷新窗口。
- 阶梯提示：`_pending_wake_tasks[umo]` 记录 WakeLite 唤醒后未完成请求/回复的消息；数量 ≥1/≥3/≥6 三档增强；请求/回复完成或丢弃时释放。**仅在 `reject_allowed`（拒绝工具实际注入当前 source）时注入阶梯与热聊提示**；未注入拒绝工具时不注入。拒绝/取消工具 description 只说明能力，启用后的使用指导放在额外 `<WAKELITE_TOOL_HINT>` extra part；暂停工具 `wakelite_stop_wake` 直接用 description 引导、不注入该额外部分。`<WAKELITE_WAKE_HINT>` 只放来源说明、热聊提示与阶梯。
- 热度：只统计白名单群内最近 `window` 秒的他人消息（Bot 自己排除、其他 Bot 计入）；每个发言人封顶 `heat_count/2`；权重 1 / 0.5。
- 流式回复：response 闸不经过 `on_decorating_result`，对持续流式无效。
- 时间夹取：`_follow_up_hit_prob` 在窗口过期（`now - start >= window`、`now < start` 或未启用）时直接返回 0，因此 `constant` 曲线也不会在过期后通过；未过期时 `x` 夹到 `[0,1]`；`gap=0` 不乘距离因子；距离用 `max(0, 最新序号 - 本条序号)`。
- 清理：`_maintain_runtime_state` 每 256 次 `on_message` 触发；`cutoff = now - max(wake_cd*2, window, direct_followup, 300)`，清理 `_last_wake`、`_follow_up_start`、`_session_seq_seen`、`_window_cancel_until`（按到期）、`_pending_wake_tasks`（30 分钟兜底），再按剩余会话清理 `_session_msg_seq`、`_window_bot_msgs`、`_last_bot_reply`（按时间）与 `_recent_msgs`（按 `window`）。
