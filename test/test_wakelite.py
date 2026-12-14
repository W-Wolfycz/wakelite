import dataclasses
import json
import sys
import time
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import jieba

def _install_astrbot_stubs() -> None:
    if "astrbot.api" in sys.modules:
        return

    class Logger:
        def debug(self, *args, **kwargs):
            pass

        def info(self, *args, **kwargs):
            pass

        def warning(self, *args, **kwargs):
            pass

    class Filter:
        class EventMessageType:
            ALL = "all"

        @staticmethod
        def event_message_type(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

        @staticmethod
        def on_llm_request(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

        @staticmethod
        def on_decorating_result(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

    class Star:
        def __init__(self, context):
            self.context = context

    class Plain:
        def __init__(self, text=""):
            self.text = text

    class At:
        def __init__(self, qq=""):
            self.qq = qq

    class Reply:
        def __init__(self, sender_id=0):
            self.sender_id = sender_id

    _astrbot = types.ModuleType("astrbot")
    _astrbot.__version__ = "4.29.3"  # 桩宿主固定为 4.29：人格解析走旧 API 分支
    modules = {
        "astrbot": _astrbot,
        "astrbot.api": types.ModuleType("astrbot.api"),
        "astrbot.api.event": types.ModuleType("astrbot.api.event"),
        "astrbot.api.provider": types.ModuleType("astrbot.api.provider"),
        "astrbot.api.star": types.ModuleType("astrbot.api.star"),
        "astrbot.core": types.ModuleType("astrbot.core"),
        "astrbot.core.agent": types.ModuleType("astrbot.core.agent"),
        "astrbot.core.agent.message": types.ModuleType("astrbot.core.agent.message"),
        "astrbot.core.message": types.ModuleType("astrbot.core.message"),
        "astrbot.core.message.components": types.ModuleType(
            "astrbot.core.message.components"
        ),
    }
    modules["astrbot.api"].logger = Logger()
    modules["astrbot.api"].AstrBotConfig = dict
    modules["astrbot.api.event"].filter = Filter()
    modules["astrbot.api.event"].AstrMessageEvent = object
    modules["astrbot.api.provider"].ProviderRequest = object
    modules["astrbot.api.star"].Context = object
    modules["astrbot.api.star"].Star = Star

    @dataclasses.dataclass
    class FunctionTool:
        name: str
        description: str = ""
        parameters: dict = dataclasses.field(default_factory=dict)
        handler: object = None
        active: bool = True

    class ToolSet:
        def __init__(self):
            self.tools = []

        def add_tool(self, tool):
            self.tools.append(tool)

        def names(self):
            return [tool.name for tool in self.tools]

        def __bool__(self):
            return bool(self.tools)

    modules["astrbot.api"].FunctionTool = FunctionTool
    modules["astrbot.api"].ToolSet = ToolSet

    class TextPart:
        def __init__(self, text=""):
            self.text = text
            self._no_save = False

        def mark_as_temp(self):
            self._no_save = True
            return self

    modules["astrbot.core.agent.message"].TextPart = TextPart
    modules["astrbot.core.message.components"].Plain = Plain
    modules["astrbot.core.message.components"].At = At
    modules["astrbot.core.message.components"].Reply = Reply
    sys.modules.update(modules)

_install_astrbot_stubs()

from astrbot.api import FunctionTool, ToolSet
from astrbot.core.message.components import At
from wakelite import main as plugin_main
from wakelite import persona_resolver
from wakelite.astrbot_version import HostVersion, parse_version
from wakelite.main import WakeLitePlugin
from wakelite.persona_resolver import (
    _call_new_api,
    _call_old_api,
    _is_new_persona_api,
)
from wakelite.sentiment import sentiment
from wakelite.similarity import Similarity

class Conversation:
    persona_id = "persona_conversation"
    history = "[]"

class ConversationManager:
    async def get_curr_conversation_id(self, umo):
        return "conversation_demo"

    async def get_conversation(self, umo, conversation_id):
        return Conversation()

class PersonaManager:
    def __init__(self):
        self.resolve_kwargs = None
        self.resolve_count = 0
        # 默认按 4.29 形态返回 4 元组；新 API 测试用 set_new_api_result 覆盖
        self.resolve_result = ("persona_conversation", {"name": "会话人格"}, None, False)
        self.personas_v3 = [
            {"name": "persona_conversation"},
            {"name": "persona_other"},
        ]
        self.session_override = None

    def set_new_api_result(self, persona_id, persona):
        self.resolve_result = (persona_id, persona, False)

    @property
    def acm(self):
        if self.session_override is None:
            return None

        async def get_overrides(umo):
            return {
                "overrides": {"agent.config.persona.persona_id": self.session_override}
            }

        return types.SimpleNamespace(get_overrides=get_overrides)

    async def resolve_selected_persona(self, **kwargs):
        self.resolve_kwargs = kwargs
        self.resolve_count += 1
        return self.resolve_result

    def get_persona_v3_by_id(self, persona_id):
        return {"name": persona_id}

    async def get_default_persona_v3(self, umo):
        return {"name": "默认人格"}

class QueryRecorder:
    def __init__(self):
        self.args = None
        self.calls = []
        self.records = []
        # 按 user_filter 返回不同记录（None = 全量查询）
        self.records_by_user = {}

    async def query_history(self, *args, **kwargs):
        self.args = (args, kwargs)
        self.calls.append((args, kwargs))
        user_filter = args[2] if len(args) > 2 else kwargs.get("user_filter")
        if self.records_by_user:
            return self.records_by_user.get(user_filter, [])
        return self.records

class ProviderRequest:
    def __init__(self):
        self.extra_user_content_parts = []
        self.func_tool = None

class Context:
    def __init__(self):
        self.persona_manager = PersonaManager()
        self.conversation_manager = ConversationManager()
        self.query_recorder = QueryRecorder()

    def get_config(self, umo=None):
        return {"provider_settings": {"default_personality": "persona_default"}}

    def get_registered_star(self, name):
        if name != "chat_memory":
            return None
        return types.SimpleNamespace(star_cls=self.query_recorder)

class Event:
    unified_msg_origin = "platform_demo:GroupMessage:group_demo"
    is_at_or_wake_command = False

    def __init__(self):
        self._extras = {}
        self._result = None
        self._force_stopped = False
        self.message_str = "用户消息"
        self.message_obj = types.SimpleNamespace(message_str=self.message_str)
        self.messages = []
        self.group_id = "group_demo"
        self.sender_id = "10002"
        self.self_id = "10001"

    def get_platform_name(self):
        return "aiocqhttp"

    def get_platform_id(self):
        return "BOT1"

    def get_self_id(self):
        return self.self_id

    def get_sender_id(self):
        return self.sender_id

    def get_group_id(self):
        return self.group_id

    def get_messages(self):
        return self.messages

    def set_extra(self, key, value):
        self._extras[key] = value

    def get_extra(self, key=None, default=None):
        if key is None:
            return self._extras
        return self._extras.get(key, default)

    def set_result(self, result):
        self._result = result

    def get_result(self):
        return self._result

    def clear_result(self):
        self._result = None

    def stop_event(self):
        self._force_stopped = True

    def is_stopped(self):
        return self._force_stopped

def make_plugin(**overrides):
    config = {
        "whitelist_groups": ["group_demo"],
        "interest_words": [],
        **overrides,
    }
    return WakeLitePlugin(Context(), config)

class DomainTests(unittest.TestCase):

    def test_negation_reduces_bored_score(self):
        """sentiment.bored：否定词不衰减计分会让误唤醒变多。覆盖：否定句/陈述句对照。"""
        self.assertLess(sentiment.bored("我不无聊"), sentiment.bored("我好无聊"))

    def test_similarity_prefers_related_message(self):
        """Similarity.similarity：相关排序反了会让相似信号把无关消息当相关。覆盖：相关/无关候选对照。"""
        similarity = Similarity(bot_template_threshold=0)
        related = similarity.similarity(
            "group_demo",
            "咖啡怎么手冲",
            ["手冲咖啡需要控制水温与研磨度"],
        )
        unrelated = similarity.similarity(
            "group_demo",
            "咖啡怎么手冲",
            ["今天上海天气晴朗适合散步"],
        )
        self.assertGreater(related, unrelated)

    def test_created_at_utc_is_timezone_safe(self):
        """_parse_created_at：naive 时间按本地时区解释会让时间衰减整体偏移。覆盖：ISO Z 与 naive UTC 两形态。"""
        expected = datetime(2026, 7, 17, 12, tzinfo=timezone.utc).timestamp()
        self.assertEqual(
            WakeLitePlugin._parse_created_at("2026-07-17T12:00:00Z"), expected
        )
        # chat_memory 的数据库时间为 UTC naive：必须按 UTC 解释
        self.assertEqual(
            WakeLitePlugin._parse_created_at("2026-07-17 12:00:00"), expected
        )

class FollowUpTests(unittest.IsolatedAsyncioTestCase):
    """跟随窗口机制：概率曲线 × 开窗/刷新/过期 × 闸门位置 × 黑名单与分流的豁免关系。"""

    UMO = "platform_demo:GroupMessage:group_demo"

    @staticmethod
    def _plugin(**overrides):
        base = {"enabled": True, "window": 120}
        flat = {}
        for key in list(overrides):
            if key.startswith("follow_up_") and key != "follow_up_block_ids":
                flat[key[len("follow_up_"):]] = overrides.pop(key)
        explicit = overrides.get("follow_up")
        if isinstance(explicit, dict):
            merged = {**base, **explicit}
        else:
            merged = dict(base)
        merged.update(flat)
        if merged.get("window", 0) > 0 and "enabled" not in merged:
            merged["enabled"] = True
        overrides["follow_up"] = merged
        defaults = dict(
            prob=0,
            persona_name_prob=0,
            ask_threshold=1,
            bored_threshold=1,
            interest_threshold=1,
            similar_threshold=1,
            wake_cd=0,
        )
        defaults.update(overrides)
        return make_plugin(**defaults)

    def test_follow_up_hit_prob(self):
        """测 ``_follow_up_hit_prob``：曲线/因子算错 → 窗口概率静默偏离（不报错）。

        覆盖：linear/constant/power/exponential/smooth 时间因子、gap 距离因子、锚点缺失豁免。
        """

        def make(curve, prob=1.0, **extra):
            p = self._plugin(
                follow_up_window=100, follow_up_prob=prob, follow_up_curve=curve,
                **extra,
            )
            p._follow_up_start[self.UMO] = 1000.0
            return p

        def hit(p, seq=1, now=1000.0):
            return p._follow_up_hit_prob(self.UMO, seq, now)

        # linear：匀速 1 → 0
        linear = make("linear")
        self.assertAlmostEqual(hit(linear), 1.0)
        self.assertAlmostEqual(hit(linear, now=1050.0), 0.5)
        self.assertAlmostEqual(hit(linear, now=1100.0), 0.0)
        # constant：恒为起点概率
        self.assertAlmostEqual(hit(make("constant", prob=0.5), now=1099.0), 0.5)
        # power：先慢后快（中点 0.75）
        self.assertAlmostEqual(hit(make("power"), now=1050.0), 0.75)
        self.assertAlmostEqual(hit(make("power"), now=1100.0), 0.0)
        # exponential：先快后慢（中点约 0.18，明显低于 linear 的 0.5）
        exp_p = make("exponential")
        mid = hit(exp_p, now=1050.0)
        self.assertGreater(mid, 0.0)
        self.assertLess(mid, 0.3)
        self.assertAlmostEqual(hit(exp_p, now=1100.0), 0.0)
        # smooth：两端平缓中段最陡（中点 0.5）
        smooth_p = make("smooth")
        self.assertAlmostEqual(hit(smooth_p, now=1050.0), 0.5)
        self.assertAlmostEqual(hit(smooth_p, now=1100.0), 0.0)

        # gap 距离因子：越远越低，达到上限归零
        gap_p = make("linear", follow_up_gap=10)
        gap_p._last_bot_seq[self.UMO] = 5
        self.assertAlmostEqual(hit(gap_p, seq=5), 1.0)
        self.assertAlmostEqual(hit(gap_p, seq=10), 0.5)
        self.assertAlmostEqual(hit(gap_p, seq=15), 0.0)
        # 锚点缺失：清掉自己回复的序号记录后距离因子不惩罚
        gap_p._last_bot_seq.pop(self.UMO)
        self.assertAlmostEqual(hit(gap_p, seq=999), 1.0)

    async def test_window_signals_and_probability_both_participate(self):
        """on_message 窗口信号链：信号被跳过会漏唤醒，窗口闸不放行会僵死。覆盖：keyword 命中唤醒、闸门放行带 window 标记。"""
        plugin = self._plugin(
            follow_up_window=120,
            follow_up_prob=0.5,
            keyword_prob=1.0,
            keyword_words=["咖啡"],
        )
        plugin._follow_up_start[self.UMO] = time.time()

        # 1) 窗口内关键词命中 → 直接唤醒（信号参与判定）
        event = Event()
        event.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)

        # 2) 窗口内无信号命中，概率兜底命中 → 唤醒
        plugin._follow_up_start[self.UMO] = time.time()  # 关键词唤醒已刷新起点
        event2 = Event()
        event2.message_str = "随便聊聊"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event2)
        self.assertTrue(event2.is_at_or_wake_command)
        self.assertEqual(event2.get_extra("wakelite_wake_source"), "window")

    async def test_follow_up_disabled_ignores_window(self):
        """on_message 总开关：enabled=False 时窗口必须完全不生效。覆盖：不唤醒、_follow_up_active False。"""
        plugin = self._plugin(follow_up={"enabled": False, "window": 120, "prob": 1.0})
        plugin._follow_up_start[self.UMO] = time.time()
        event = Event()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertFalse(event.is_at_or_wake_command)  # 窗口不生效
        self.assertFalse(plugin._follow_up_active(time.time(), self.UMO))

    async def test_window_signal_hit_refreshes_start(self):
        """on_message 信号唤醒：命中后不刷新窗口会让续期失效。覆盖：keyword 命中后起点前移。"""
        plugin = self._plugin(
            follow_up_prob=1.0, keyword_prob=1.0, keyword_words=["咖啡"]
        )
        old = time.time() - 60
        plugin._follow_up_start[self.UMO] = old
        event = Event()
        event.message_str = "今天咖啡豆到了"

        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)

        self.assertTrue(event.is_at_or_wake_command)
        self.assertGreater(plugin._follow_up_start[self.UMO], old)

    async def test_window_opens_on_trigger(self):
        """on_message 开窗：窗口外首次信号唤醒不开窗会进不了跟随态。覆盖：keyword 触发后 _follow_up_start 存在。"""
        plugin = self._plugin(
            follow_up_window=120, keyword_prob=1.0, keyword_words=["咖啡"]
        )
        event = Event()
        event.message_str = "今天咖啡豆到了"

        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)

        self.assertTrue(event.is_at_or_wake_command)
        self.assertIn(self.UMO, plugin._follow_up_start)  # keyword 唤醒已开窗

    async def test_window_at_self_refreshes_start(self):
        """on_message 核心唤醒：@ 自己不续窗会让被点名后窗口过期。覆盖：起点前移。"""
        plugin = self._plugin(follow_up_window=120)
        event = Event()
        event.is_at_or_wake_command = True
        event.messages = [At(qq="10001")]
        old = time.time() - 60
        plugin._follow_up_start[self.UMO] = old

        await plugin.on_message(event)

        self.assertGreater(plugin._follow_up_start[self.UMO], old)

    async def test_window_wake_can_be_rejected(self):
        """inject_wake_hint：window 无 intro 路径漏注/错注拒绝工具会破坏主动放弃。覆盖：勾选注入、未勾选不注入。"""
        plugin = self._plugin(
            follow_up_prob=1.0,
            enable_reject_tool=True,
            reject_tool_scopes=["window"],
        )
        plugin._follow_up_start[self.UMO] = time.time()
        event = Event()
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)

        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.inject_wake_hint(event, req)
        self.assertIsNotNone(req.func_tool)  # 窗口兜底可拒绝

        plain = self._plugin(
            follow_up_prob=1.0,
            enable_reject_tool=True,
            reject_tool_scopes=["keyword"],
        )
        plain._follow_up_start[self.UMO] = time.time()
        event2 = Event()
        await plain.on_message(event2)
        req2 = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plain.inject_wake_hint(event2, req2)
        self.assertIsNone(req2.func_tool)  # 未勾选 window 时不注入

    async def test_window_gate_defers_probability_to_llm(self):
        """inject_wake_hint 请求闸：排队过期消息不做终判会照常请求 LLM。覆盖：闸门放行不刷新、终判未过丢弃且不刷新、通过刷新。"""
        plugin = self._plugin(follow_up_prob=0.5)
        start = time.time() - 10
        plugin._follow_up_start[self.UMO] = start
        event = Event()
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)  # 闸门直接放行
        self.assertEqual(plugin._follow_up_start[self.UMO], start)  # 闸门不刷新

        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.inject_wake_hint(event, req)
        self.assertTrue(event.is_stopped())  # 终判未过 → 丢弃
        self.assertEqual(plugin._follow_up_start[self.UMO], start)  # 未过不刷新

        ok = self._plugin(follow_up_prob=0.5)
        ok._follow_up_start[self.UMO] = start
        event2 = Event()
        await ok.on_message(event2)
        req2 = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await ok.inject_wake_hint(event2, req2)
        self.assertFalse(event2.is_stopped())  # 终判通过 → 正常请求
        self.assertGreater(ok._follow_up_start[self.UMO], start)  # 通过才刷新

    async def test_signal_wake_not_rejudged_before_llm(self):
        """inject_wake_hint：信号唤醒被窗口概率重判会误杀正常回复。覆盖：keyword 标记下高随机值不 stop。"""
        plugin = self._plugin(keyword_prob=1.0, keyword_words=["咖啡"])
        event = Event()
        event.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)

        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.inject_wake_hint(event, req)
        self.assertFalse(event.is_stopped())  # 信号唤醒不重判

    async def test_response_gate_filters_before_send(self):
        """block_declined_reply 发送闸：过期回复照发会刷屏，通过被误丢会漏接。覆盖：未过丢弃且不记锚点、通过保留并记锚点。"""
        plugin = self._plugin(
            follow_up={
                "enabled": True, "window": 120, "prob": 0.5, "gate": "response"
            }
        )
        start = time.time() - 10
        plugin._follow_up_start[self.UMO] = start
        event = Event()
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(event.get_extra("wakelite_wake_source"), "window")
        self.assertEqual(plugin._follow_up_start[self.UMO], start)  # 闸门不刷新

        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.inject_wake_hint(event, req)
        self.assertFalse(event.is_stopped())  # 请求闸关闭，不拦截

        event.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.block_declined_reply(event)
        self.assertTrue(event.is_stopped())  # 发送前过滤丢弃
        self.assertIsNone(event.get_result())
        self.assertNotIn(self.UMO, plugin._last_bot_seq)  # 丢弃的回复不记锚点
        self.assertEqual(plugin._follow_up_start[self.UMO], start)  # 丢弃不刷新

        # 概率通过 → 正常发送并记录锚点
        ok = self._plugin(
            follow_up={
                "enabled": True, "window": 120, "prob": 0.5, "gate": "response"
            }
        )
        ok._follow_up_start[self.UMO] = start
        event2 = Event()
        await ok.on_message(event2)
        event2.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.0):
            await ok.block_declined_reply(event2)
        self.assertFalse(event2.is_stopped())
        self.assertIsNotNone(event2.get_result())
        self.assertIn(self.UMO, ok._last_bot_seq)
        self.assertGreater(ok._follow_up_start[self.UMO], start)  # 发送通过才刷新

    async def test_request_gate_skips_response_filter(self):
        """block_declined_reply：默认 request 模式发送前又过滤会让回复率被双重削减。覆盖：发送闸关闭时结果原样。"""
        plugin = self._plugin(
            follow_up={"enabled": True, "window": 120, "prob": 0.5}
        )
        plugin._follow_up_start[self.UMO] = time.time()
        event = Event()
        await plugin.on_message(event)
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.inject_wake_hint(event, req)  # 请求闸通过
        event.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.block_declined_reply(event)
        self.assertFalse(event.is_stopped())  # 发送闸关闭
        self.assertIsNotNone(event.get_result())

    def test_maintain_runtime_state_bounds_growth(self):
        """_maintain_runtime_state：惰性清理失效会让会话状态无限增长。覆盖：256 门控、过期清理、孤儿 seq 跟随 seen。"""
        plugin = self._plugin()
        now = time.time()
        stale = now - 400
        fresh = now - 10
        plugin._runtime_ops = 255  # 下一轮 256 命中清理门控
        plugin._last_wake = {("u_stale", "1"): stale, ("u_fresh", "1"): fresh}
        plugin._follow_up_start = {
            self.UMO: fresh,
            "platform_demo:GroupMessage:gone": stale,
        }
        plugin._session_seq_seen = {
            self.UMO: fresh,
            "platform_demo:GroupMessage:gone": stale,
        }
        plugin._session_msg_seq = {
            self.UMO: 5,
            "platform_demo:GroupMessage:gone": 9,
        }
        plugin._last_bot_seq = {
            self.UMO: 5,
            "platform_demo:GroupMessage:gone": 9,
        }

        plugin._maintain_runtime_state(now)

        self.assertEqual(plugin._last_wake, {("u_fresh", "1"): fresh})
        self.assertEqual(list(plugin._follow_up_start), [self.UMO])
        self.assertEqual(list(plugin._session_msg_seq), [self.UMO])
        self.assertEqual(list(plugin._last_bot_seq), [self.UMO])

    def test_quiet_hours_config_parsed(self):
        """测 ``__init__`` 免打扰时段解析：坏格式静默跳过会让免打扰形同虚设。

        覆盖：普通段、跨午夜段、坏格式、数值越界、起止相同、非列表回空。
        """
        plugin = make_plugin(quiet_hours=["23:00-07:30", "13:00-14:00"])
        self.assertEqual(plugin._quiet_ranges, [(1380, 450), (780, 840)])

        plugin = make_plugin(
            quiet_hours=["bad", "08:00-08:00", "25:00-26:00", "12:70-13:00", 123]
        )
        self.assertEqual(plugin._quiet_ranges, [])
        self.assertFalse(plugin._in_quiet_hours(0))

    def test_in_quiet_hours_ranges(self):
        """测 ``_in_quiet_hours``：边界判错会让免打扰全天静默或完全失效。

        覆盖：起点含、终点不含、跨午夜两翼、第二段、段外、空配置。
        """
        plugin = make_plugin(quiet_hours=["23:00-07:30", "13:00-14:00"])
        self.assertTrue(plugin._in_quiet_hours(23 * 60))  # 起点含
        self.assertTrue(plugin._in_quiet_hours(6 * 60 + 29))  # 跨午夜后翼
        self.assertFalse(plugin._in_quiet_hours(7 * 60 + 30))  # 终点不含
        self.assertTrue(plugin._in_quiet_hours(13 * 60))  # 第二段起点
        self.assertFalse(plugin._in_quiet_hours(14 * 60))  # 第二段终点不含
        self.assertFalse(plugin._in_quiet_hours(12 * 60))  # 段外
        self.assertFalse(make_plugin(quiet_hours=[])._in_quiet_hours(0))

    async def test_quiet_hours_blocks_all_plugin_wakes(self):
        # 守静默失效：免打扰时段仍唤醒（免打扰形同虚设）
        plugin = self._plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        locked = types.SimpleNamespace(tm_hour=3, tm_min=30)
        with patch("wakelite.main.time.localtime", return_value=locked):
            event = Event()
            await plugin.on_message(event)
            self.assertFalse(event.is_at_or_wake_command)  # 概率信号被压

            event2 = Event()
            event2.is_at_or_wake_command = True
            event2.messages = [At(qq="10001")]
            await plugin.on_message(event2)
            self.assertNotIn(self.UMO, plugin._follow_up_start)  # @ 也不开窗

        # 时段外：概率照常唤醒
        awake = self._plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        noon = types.SimpleNamespace(tm_hour=12, tm_min=0)
        with patch("wakelite.main.time.localtime", return_value=noon):
            event3 = Event()
            with patch("wakelite.main.random.random", return_value=0.0):
                await awake.on_message(event3)
        self.assertTrue(event3.is_at_or_wake_command)

    async def test_quiet_hours_drops_wake_before_llm(self):
        # 守静默失效：判定跨入免打扰时段后 LLM 照常请求；非 wakelite 请求被误拦
        plugin = self._plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        event = Event()
        plugin._wake(event, "10002", time.time(), "概率唤醒", source="probability")
        req = ProviderRequest()
        locked = types.SimpleNamespace(tm_hour=3, tm_min=30)
        with patch("wakelite.main.time.localtime", return_value=locked):
            await plugin.inject_wake_hint(event, req)
        self.assertTrue(event.is_stopped())  # 免打扰 → 请求放弃

        other = self._plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        plain_event = Event()  # 无唤醒标记：指令/其他插件触发的 LLM 请求不受影响
        req2 = ProviderRequest()
        with patch("wakelite.main.time.localtime", return_value=locked):
            await other.inject_wake_hint(plain_event, req2)
        self.assertFalse(plain_event.is_stopped())

    async def test_quiet_hours_drops_reply_before_send(self):
        # 守静默失效：判定跨入免打扰时段后已生成的回复照发
        plugin = self._plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        event = Event()
        plugin._wake(event, "10002", time.time(), "概率唤醒", source="probability")
        event.set_result(object())
        locked = types.SimpleNamespace(tm_hour=3, tm_min=30)
        with patch("wakelite.main.time.localtime", return_value=locked):
            await plugin.block_declined_reply(event)
        self.assertTrue(event.is_stopped())  # 发送前丢弃
        self.assertIsNone(event.get_result())

        # 非 wakelite 回复不受影响
        other = self._plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        event2 = Event()
        event2.set_result("dummy")
        with patch("wakelite.main.time.localtime", return_value=locked):
            await other.block_declined_reply(event2)
        self.assertFalse(event2.is_stopped())
        self.assertEqual(event2.get_result(), "dummy")


    async def test_anchor_recorded_on_result(self):
        """block_declined_reply：回复后锚点不记录会让距离因子永远按旧锚点算。覆盖：结果存在时记录当前 seq。"""
        plugin = self._plugin(follow_up_window=120)
        event = Event()
        event._result = object()
        plugin._session_msg_seq[self.UMO] = 7

        await plugin.block_declined_reply(event)

        self.assertEqual(plugin._last_bot_seq.get(self.UMO), 7)

class BlockMigrationTests(unittest.TestCase):
    """唤醒源黑名单迁移：旧「群号:QQ」列表 / 1.3.7 跟随黑名单都要无损转换。"""

    def test_legacy_list_normalizes_to_entries(self):
        """_normalize_blacklist_entries：旧列表迁移丢失/源为空会让黑名单失效。覆盖：字符串行、空行忽略、全部源。"""
        entries = plugin_main._normalize_blacklist_entries(
            ["group_demo:10003", "10004", ""]
        )
        self.assertEqual([e["id"] for e in entries], ["group_demo:10003", "10004"])
        self.assertEqual(
            entries[0]["sources"], list(plugin_main._WAKE_SOURCE_OPTIONS)
        )

    def test_migrate_blacklist_config(self):
        """测 ``_migrate_blacklist_config``：任一旧来源丢失/格式残留都是配置迁移静默失效。

        覆盖：旧列表写回、1.3.7 两处来源、双源合并、同源 QQ 合并、1.4.0 template 转 ids。
        """
        # 旧「群号:QQ」列表 → 写回 template 行
        config = {"blacklist_users": ["group_demo:10003"]}
        entries = plugin_main._migrate_blacklist_config(config)
        self.assertEqual(entries[0]["id"], "group_demo:10003")
        self.assertEqual(
            config["blacklist_users"],
            [{"__template_key": "entry", "ids": ["group_demo:10003"], "sources": sorted(
                plugin_main._WAKE_SOURCE_OPTIONS
            )}],
        )

    def test_migrate_flat_follow_up_config(self):
        """_migrate_follow_up_config：平铺迁移丢失或误覆盖会让窗口配置/启用状态错。覆盖：非默认值迁移+自动启用+清空平铺键、显式设置不覆盖。"""
        config = {
            "follow_up": {"enabled": False, "window": 0.0},
            "follow_up_window": 180,
            "follow_up_prob": 0.4,
            "follow_up_curve": "smooth",
        }
        plugin_main._migrate_follow_up_config(config)
        group = config["follow_up"]
        self.assertEqual(group["window"], 180)
        self.assertEqual(group["prob"], 0.4)
        self.assertEqual(group["curve"], "smooth")
        self.assertTrue(group["enabled"])  # window>0 自动启用
        self.assertEqual(config["follow_up_window"], 0.0)  # 平铺键清空

        # 分组里已显式设置时不被平铺键覆盖
        config2 = {
            "follow_up": {"window": 60, "enabled": False},
            "follow_up_window": 999,
        }
        plugin_main._migrate_follow_up_config(config2)
        self.assertEqual(config2["follow_up"]["window"], 60)
        self.assertFalse(config2["follow_up"]["enabled"])

        # 1.3.7 两处跟随黑名单（scopes 里的 at 丢弃）
        config = {
            "follow_up_block_ids": [{"id": "10003", "scopes": ["keyword", "at"]}],
            "follow_up": {"block_ids": [{"id": "10004", "scopes": ["window"]}]},
        }
        entries = plugin_main._migrate_blacklist_config(config)
        by_id = {e["id"]: e["sources"] for e in entries}
        self.assertEqual(by_id["10003"], ["keyword"])  # at 不归黑名单管
        self.assertEqual(by_id["10004"], ["window"])
        self.assertEqual(config["follow_up_block_ids"], [])

        # 旧列表与 1.3.6 顶层列表双源合并
        config = {
            "blacklist_users": ["group_demo:10003"],
            "follow_up_block_ids": [{"id": "10004", "scopes": ["keyword"]}],
        }
        entries = plugin_main._migrate_blacklist_config(config)
        self.assertEqual([e["id"] for e in entries], ["group_demo:10003", "10004"])
        self.assertEqual(len(config["blacklist_users"]), 2)

        # 同源多个 QQ 合并进一个 ids 列表
        config = {"blacklist_users": ["10003", "10004"]}
        plugin_main._migrate_blacklist_config(config)
        self.assertEqual(
            config["blacklist_users"],
            [{"__template_key": "entry", "ids": ["10003", "10004"], "sources": sorted(
                plugin_main._WAKE_SOURCE_OPTIONS
            )}],
        )

        # 1.4.0 template 条目（id 单数）→ 新 ids 列表
        config = {
            "blacklist_users": [{"id": "10003", "sources": ["keyword"]}]
        }
        entries = plugin_main._migrate_blacklist_config(config)
        self.assertEqual(entries[0]["sources"], ["keyword"])
        self.assertEqual(
            config["blacklist_users"],
            [{"__template_key": "entry", "ids": ["10003"], "sources": ["keyword"]}],
        )

    def test_parse_blacklist_line(self):
        """测 ``_parse_blacklist_line``：行格式解析失败会让旧迁移/手写条目静默失效。

        覆盖：纯 ID、逗号合并、中文源名、未知源忽略、注释行、空行。
        """
        all_sources = frozenset(plugin_main._WAKE_SOURCE_OPTIONS)
        groups = [
            ("10001", [("10001", all_sources)]),
            ("10002,10003 keyword,probability",
             [("10002", frozenset({"keyword", "probability"})),
              ("10003", frozenset({"keyword", "probability"}))]),
            ("group_demo:10004 人格名 跟随窗口",
             [("group_demo:10004", frozenset({"persona_name", "window"}))]),
            ("10005 不存在的源", [("10005", all_sources)]),
        ]
        for line, expected in groups:
            entries = plugin_main._parse_blacklist_line(line)
            self.assertEqual([e["id"] for e in entries],
                             [sid for sid, _ in expected], line)
            for entry, (_, sources) in zip(entries, expected):
                self.assertEqual(frozenset(entry["sources"]), sources, line)

        for line in ("# 注释", "", "   "):
            self.assertEqual(plugin_main._parse_blacklist_line(line), [], repr(line))

class SimilarityTimeDecayTests(unittest.TestCase):
    MSG = "咖啡怎么手冲"
    CAND = ["手冲咖啡需要控制水温与研磨度"]

    def test_decay_lowers_older_candidate_score(self):
        """Similarity.similarity：时间衰减失效会让旧候选与新鲜候选同权重。覆盖：新/旧年龄对照。"""
        s = Similarity(bot_template_threshold=0)
        fresh = s.similarity("k", self.MSG, self.CAND, ages=[0.0])
        old = s.similarity("k", self.MSG, self.CAND, ages=[600.0])
        self.assertGreater(fresh, old)

    def test_unknown_age_not_decayed(self):
        """Similarity.similarity：未知年龄被当 0 秒会误降权。覆盖：None 年龄与 0 年龄等值。"""
        s = Similarity(bot_template_threshold=0)
        a = s.similarity("k", self.MSG, self.CAND, ages=[None])
        b = s.similarity("k", self.MSG, self.CAND, ages=[0.0])
        self.assertAlmostEqual(a, b)

    def test_token_cache_is_bounded(self):
        """Similarity 分词缓存：无上限会让长运行内存持续增长。覆盖：30 次写入后缓存 ≤8。"""
        s = Similarity(bot_template_threshold=0, token_cache_size=8)
        for i in range(30):
            s.similarity("k", f"用户消息{i}", [f"候选回复内容{i}"])
        self.assertLessEqual(len(s._token_cache), 8)

class CandidateWindowTests(unittest.IsolatedAsyncioTestCase):
    async def test_reread_uses_current_user_scope(self):
        """_get_bot_msgs：group 模式复读拿全群回复会让用户说别人的话被拦。覆盖：复读仅当前用户、相关性仍全量。"""
        plugin = make_plugin(history_scope="group")
        plugin.context.query_recorder.records_by_user = {
            None: [
                {"role": "assistant", "content": "对别人的回复内容",
                 "llm_status": "llm_success"},
                {"role": "assistant", "content": "对当前用户的回复",
                 "llm_status": "llm_success"},
            ],
            "10002": [
                {"role": "assistant", "content": "对当前用户的回复",
                 "llm_status": "llm_success"},
            ],
        }

        reread, sims, ages = await plugin._get_bot_msgs("umo_demo", "10002")

        self.assertEqual(reread, ["对当前用户的回复"])  # 复读只看当前用户触发
        self.assertEqual(len(sims), 2)  # 相关性仍按 group 范围

    async def test_candidates_capped_by_history_limit(self):
        """_get_bot_msgs：候选条数上限失效会让比对量无限增长。覆盖：截断条数、旧到新年龄递减。"""
        now = time.time()
        records = [
            {
                "role": "assistant",
                "content": f"回复内容 {i}",
                "llm_status": "llm_success",
                "created_at_utc": now - (9 - i) * 60,
            }
            for i in range(10)
        ]
        plugin = make_plugin(bot_msgs_maxlen=3)
        plugin.context.query_recorder.records = records

        reread, sims, ages = await plugin._get_bot_msgs("umo_demo", "10002")

        self.assertEqual(len(reread), 3)
        self.assertEqual(len(sims), 3)
        self.assertEqual(len(ages), 3)
        self.assertTrue(all(a is not None for a in ages))
        self.assertLess(ages[-1], ages[0])  # 旧→新，年龄递减

    async def test_no_ttl_hard_drop_old_records_kept_within_limit(self):
        """_get_bot_msgs：旧 TTL 硬丢弃回归会让超时候选被静默删掉。覆盖：超 1 小时候选仍保留、年龄 ≥3600。"""
        now = time.time()
        records = [
            {
                "role": "assistant",
                "content": f"很久之前的回复 {i}",
                "llm_status": "llm_success",
                "created_at_utc": now - 3600 - i * 60,
            }
            for i in range(10)
        ]
        plugin = make_plugin(bot_msgs_maxlen=10)
        plugin.context.query_recorder.records = records

        reread, sims, ages = await plugin._get_bot_msgs("umo_demo", "10002")

        # 取消过期时间后，超过旧 TTL（10 分钟）的记录不再被硬丢弃，
        # 只受条数上限约束，旧记录靠时间衰减压低权重。
        self.assertEqual(len(sims), 10)
        # 用 >=：年龄按「测试取时」与「实现取时」两次 clock 之差算，可能相等
        self.assertTrue(all(a is not None and a >= 3600 for a in ages))

class WakeHintTests(unittest.IsolatedAsyncioTestCase):
    async def test_hint_only_injected_on_wake_and_not_saved_to_history(self):
        """inject_wake_hint：未唤醒轮注入提示会污染模型输入，提示未标记临时会写入历史。覆盖：7 唤醒源注入+临时标记、未唤醒不注入。"""
        plugin = make_plugin()
        sources = ("persona_name", "keyword", "probability", "ask", "bored",
                   "interest", "similarity")
        for source in sources:
            event = Event()
            plugin._wake(event, "10002", 123.0, source, source=source)
            req = ProviderRequest()

            await plugin.inject_wake_hint(event, req)

            self.assertEqual(len(req.extra_user_content_parts), 1, source)
            self.assertTrue(req.extra_user_content_parts[0]._no_save, source)

        req = ProviderRequest()
        await plugin.inject_wake_hint(Event(), req)
        self.assertEqual(req.extra_user_content_parts, [])

    async def test_hint_keeps_existing_extra_parts(self):
        """inject_wake_hint：覆盖其他插件已写入的 extra parts 会让下游注入静默消失。覆盖：已有 part 保留、追加在后。"""
        plugin = make_plugin()
        event = Event()
        plugin._wake(event, "10002", 123.0, "兴趣唤醒", source="interest")
        existing = object()
        req = ProviderRequest()
        req.extra_user_content_parts.append(existing)

        await plugin.inject_wake_hint(event, req)

        self.assertIs(req.extra_user_content_parts[0], existing)
        self.assertEqual(len(req.extra_user_content_parts), 2)

class OnMessageTests(unittest.IsolatedAsyncioTestCase):
    """覆盖插件类入口 on_message 的事件分支（AGENTS.md：不能只测被调函数）。"""

    @staticmethod
    def _quiet_plugin(**overrides):
        defaults = dict(
            prob=0,
            persona_name_prob=0,
            ask_threshold=1,
            bored_threshold=1,
            interest_threshold=1,
            similar_threshold=1,
            wake_cd=0,
        )
        defaults.update(overrides)
        return make_plugin(**defaults)

    def test_blacklist_entries_parsed(self):
        """_wake_blacklist 解析：template 条目解析失败会让屏蔽静默失效。覆盖：ids 列表、群:QQ、同源合并、空源=全部。"""
        plugin = make_plugin(
            blacklist_users=[
                {"ids": ["10003"], "sources": ["keyword"]},
                {"ids": ["group_demo:10004"], "sources": ["window"]},
                {"ids": ["10005", "10006"], "sources": ["keyword", "probability"]},
                {"ids": ["10007"], "sources": []},
            ]
        )
        self.assertEqual(plugin._wake_blacklist["10003"], frozenset({"keyword"}))
        self.assertEqual(
            plugin._wake_blacklist["group_demo:10004"], frozenset({"window"})
        )
        self.assertEqual(
            plugin._wake_blacklist["10005"], frozenset({"keyword", "probability"})
        )
        self.assertEqual(
            plugin._wake_blacklist["10006"], frozenset({"keyword", "probability"})
        )
        self.assertEqual(
            plugin._wake_blacklist["10007"],
            frozenset(m for m in plugin_main._WAKE_SOURCE_OPTIONS),
        )

    async def test_persona_name_wake_sets_flag(self):
        """on_message 人格名链：命中后不标记来源会让下游（注入/拒绝）失效。覆盖：唤醒标记+source。"""
        plugin = self._quiet_plugin(persona_name_prob=1.0)
        event = Event()
        event.message_str = "会话人格你好"

        await plugin.on_message(event)

        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(event.get_extra("wakelite_wake_source"), "persona_name")

    async def test_keyword_wake_sets_flag(self):
        """on_message 关键词链：命中后不标记来源会让下游失效。覆盖：唤醒标记+source。"""
        plugin = self._quiet_plugin(keyword_prob=1.0, keyword_words=["咖啡", "摄影"])
        event = Event()
        event.message_str = "今天咖啡豆到了"

        await plugin.on_message(event)

        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(event.get_extra("wakelite_wake_source"), "keyword")

class RejectToolTests(unittest.IsolatedAsyncioTestCase):

    async def test_tool_injected_when_woken_and_enabled(self):
        """inject_wake_hint：开启且命中后不注入拒绝工具会让能力静默消失。覆盖：工具存在+名称。"""
        plugin = make_plugin(enable_reject_tool=True)
        event = Event()
        plugin._wake(event, "10002", 123.0, "概率唤醒", source="probability")
        req = ProviderRequest()

        await plugin.inject_wake_hint(event, req)

        self.assertIsNotNone(req.func_tool)
        self.assertIn("wakelite_decline_reply", req.func_tool.names())

    async def test_injection_preserves_existing_tools(self):
        """inject_wake_hint：覆盖已有工具集会吞掉其他能力。覆盖：原有工具与拒绝工具共存。"""
        plugin = make_plugin(enable_reject_tool=True)
        event = Event()
        plugin._wake(event, "10002", 123.0, "概率唤醒", source="probability")
        req = ProviderRequest()
        req.func_tool = ToolSet()
        req.func_tool.add_tool(
            FunctionTool(name="other_tool", parameters={"type": "object", "properties": {}})
        )

        await plugin.inject_wake_hint(event, req)

        names = req.func_tool.names()
        self.assertIn("other_tool", names)
        self.assertIn("wakelite_decline_reply", names)

    async def test_decline_handler_marks_event(self):
        """_decline_reply_handler：reason schema 缺失/返回字符串/不清结果会让拒绝失效或刷屏。

        覆盖：schema 含 reason、返回 None、标记+清结果。
        """
        plugin = make_plugin()
        props = plugin._reject_tool.parameters.get("properties") or {}
        self.assertIn("reason", props)
        event = Event()
        event.set_result("模型调用工具前先说了话")

        result = await plugin._decline_reply_handler(event, reason="用户在问别人")

        self.assertIsNone(result)
        self.assertTrue(event.get_extra("wakelite_declined", False))
        self.assertIsNone(event.get_result())

    async def test_block_clears_result_when_declined(self):
        """block_declined_reply：拒绝轮结果不清空会照常发送。覆盖：清结果+stop。"""
        plugin = make_plugin()
        event = Event()
        event.set_result("dummy")
        event.set_extra("wakelite_declined", True)

        await plugin.block_declined_reply(event)

        self.assertIsNone(event.get_result())
        self.assertTrue(event.is_stopped())

    async def test_block_untouched_when_not_declined(self):
        """block_declined_reply：未拒绝轮误清结果会吞掉正常回复。覆盖：结果与停止位原样。"""
        plugin = make_plugin()
        event = Event()
        event.set_result("dummy")

        await plugin.block_declined_reply(event)

        self.assertEqual(event.get_result(), "dummy")
        self.assertFalse(event.is_stopped())

class AdapterLogicTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_persona_name(self):
        """测 ``_get_persona_name``：版本分支传参错/加缓存 → 人格名回退默认或叫错。

        覆盖：宿主 4.29.3 走旧 API（kwargs 带对话 persona）、无插件缓存每次真实
        解析（改名立即生效）、4.30 新 API 补齐对话 persona。
        """
        plugin = make_plugin()
        name = await plugin._get_persona_name(Event.unified_msg_origin, Event())
        self.assertEqual(name, "会话人格")
        kwargs = plugin.persona_mgr.resolve_kwargs
        self.assertEqual(kwargs["conversation_persona_id"], "persona_conversation")
        self.assertEqual(kwargs["platform_name"], "aiocqhttp")

        # 无插件级缓存：多次调用都真实解析（人格改名立即生效）
        for _ in range(3):
            name = await plugin._get_persona_name(Event.unified_msg_origin, Event())
            self.assertEqual(name, "会话人格")
        self.assertEqual(plugin.persona_mgr.resolve_count, 4)

        # 4.30 新 API：kwargs 不带对话 persona，但补齐后人格名仍是对话 persona
        plugin30 = make_plugin()
        plugin30.persona_mgr.set_new_api_result(
            "persona_default", {"name": "默认人格"}
        )
        with patch.object(
            persona_resolver, "read_host_version", return_value=parse_version("4.30.3")
        ):
            name = await plugin30._get_persona_name(Event.unified_msg_origin, Event())
        self.assertEqual(name, "persona_conversation")
        self.assertNotIn(
            "conversation_persona_id", plugin30.persona_mgr.resolve_kwargs
        )

    async def test_query_chat_memory_scope(self):
        """测 ``_query_chat_memory``：scope 过滤丢失会放大/缩小候选 → 复读与相关性误判。

        覆盖：group → 无 user_filter；user → 带 user_filter。
        """
        plugin = make_plugin(history_scope="group")
        await plugin._query_chat_memory("umo_demo", "cid_demo", "10002")
        args, kwargs = plugin.context.query_recorder.args
        self.assertIsNone(args[2])
        self.assertEqual(kwargs["role_filter"], "assistant")

        plugin = make_plugin(history_scope="user")
        await plugin._query_chat_memory("umo_demo", "cid_demo", "10002")
        args, _ = plugin.context.query_recorder.args
        self.assertEqual(args[2], "10002")

    def test_compute_my_turn(self):
        """测 ``_compute_my_turn``：分流池算错 → 多 bot 同时接话或全部轮空。

        覆盖：bot 发送者排除、空池显式轮空、群 scoped 条目、全局条目。
        """
        plugin = make_plugin(group_bots=["10001", "10002"])
        event = Event()  # 本 bot 10001，消息来自池内 bot 10002
        # 池=[10001,10002]，排除发送者后只剩自己，hash % 1 == 0 → 轮到自己
        self.assertTrue(plugin._compute_my_turn(event, "10002", "10001"))

        solo = make_plugin(group_bots=["10001"])
        event_solo = Event()
        self.assertFalse(solo._compute_my_turn(event_solo, "10001", "10001"))

        scoped = make_plugin(group_bots=["10001:group_demo"])
        event_scoped = Event()  # gid=group_demo，用户消息
        self.assertTrue(scoped._compute_my_turn(event_scoped, "10002", "10001"))
        other = Event()
        other.group_id = "other_group"
        self.assertFalse(scoped._compute_my_turn(other, "10002", "10001"))

        global_plugin = make_plugin(group_bots=["10001"])
        other2 = Event()
        other2.group_id = "other_group"
        self.assertTrue(global_plugin._compute_my_turn(other2, "10002", "10001"))

class VersionParseTests(unittest.TestCase):
    def test_parse_version_variants(self):
        """测 ``parse_version``：宿主版本解析错会让 4.30 分支走错 API（TypeError 静默回退默认人格）。

        覆盖：正式版、预发布 beta/rc、dev 快照、v 前缀、本地构建、垃圾串、非字符串、超大 major。
        """
        groups = [
            ("4.29.4", (4, 29, 4)),
            ("4.30.3", (4, 30, 3)),
            ("4.30.0-beta.1", (4, 30, 0)),  # 预发布算该分支版本
            ("4.30.0-alpha.1", (4, 30, 0)),
            ("4.30.0-beta.2.dev3", (4, 30, 0)),
            ("4.31.0rc1", (4, 31, 0)),
            ("v4.30.3", (4, 30, 3)),
            ("4.29.3+local", (4, 29, 3)),
        ]
        for text, expected in groups:
            version = parse_version(text)
            self.assertIsNotNone(version, text)
            self.assertEqual(version.as_tuple, expected, text)

        for bad in ("abc", "abc4.30", "", "2024.1", "astrbot", None, 123, "x.y.z"):
            self.assertIsNone(parse_version(bad), repr(bad))

    def test_host_version_at_least_threshold(self):
        """测 ``HostVersion.at_least``：阈值闭区间判错会让 4.30.0 整机走旧 API。"""
        v430 = parse_version("4.30.0")
        v430b = parse_version("4.30.0-beta.1")  # 预发布取三段数字后即 4.30.0
        v429 = parse_version("4.29.9")
        self.assertTrue(v430.at_least(4, 30, 0))
        self.assertTrue(v430b.at_least(4, 30, 0))
        self.assertTrue(parse_version("4.31.0").at_least(4, 30, 0))
        self.assertFalse(v429.at_least(4, 30, 0))
        self.assertIsInstance(v430, HostVersion)

class PersonaCompatTests(unittest.IsolatedAsyncioTestCase):
    UMO = "platform_demo:GroupMessage:group_demo"

    def test_is_new_persona_api_branches(self):
        """测 ``_is_new_persona_api``：分支判错会让 4.29 传新参数 / 4.30 传旧参数（TypeError 被吞）。

        覆盖：明确新版、明确旧版、预发布算新版、版本不可知按旧版。
        """
        self.assertTrue(_is_new_persona_api("4.30.3"))
        self.assertTrue(_is_new_persona_api("4.30.0-beta.1"))
        self.assertFalse(_is_new_persona_api("4.29.3"))
        self.assertFalse(_is_new_persona_api("not-a-version"))

    async def test_call_old_api_returns_first_two(self):
        """测 ``_call_old_api``：4 元组解包残留会让 4.29 宿主拿不到人格名。"""
        manager = PersonaManager()
        persona_id, persona = await _call_old_api(
            manager,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_conversation",
        )
        self.assertEqual(persona_id, "persona_conversation")
        self.assertEqual(persona, {"name": "会话人格"})
        self.assertEqual(
            manager.resolve_kwargs,
            {
                "umo": self.UMO,
                "conversation_persona_id": "persona_conversation",
                "platform_name": "aiocqhttp",
            },
        )

    async def test_call_new_api_conversation_persona_guards(self):
        """测 ``_call_new_api``：对话级补齐三条守卫失效会顶掉会话级强制或静默丢人格。

        覆盖：结果已是对话 persona（不重查）、会话级强制存在（对话不覆盖）、
        结果不同且无强制（对话生效）、对话 persona 已删除（保持配置侧）。
        """
        # 守卫 a：resolve 结果已是对话 persona → 不做补齐
        same = PersonaManager()
        same.set_new_api_result("persona_conversation", {"name": "会话人格"})
        same.session_override = "persona_session"  # 即便有强制也不该被查询
        persona_id, persona = await _call_new_api(
            same,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_conversation",
        )
        self.assertEqual(persona_id, "persona_conversation")
        self.assertEqual(persona, {"name": "会话人格"})

        # 守卫 b：会话级强制存在 → 对话级不覆盖
        forced = PersonaManager()
        forced.set_new_api_result("persona_default", {"name": "默认人格"})
        forced.session_override = "persona_session"
        persona_id, persona = await _call_new_api(
            forced,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_conversation",
        )
        self.assertEqual(persona_id, "persona_default")
        self.assertEqual(persona, {"name": "默认人格"})

        # 守卫 c：结果不同且无会话强制 → 对话级生效
        applied = PersonaManager()
        applied.set_new_api_result("persona_default", {"name": "默认人格"})
        persona_id, persona = await _call_new_api(
            applied,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_conversation",
        )
        self.assertEqual(persona_id, "persona_conversation")
        self.assertEqual(persona, {"name": "persona_conversation"})

        # 守卫 d：对话 persona 已从人格库删除 → 保持配置侧结果
        deleted = PersonaManager()
        deleted.set_new_api_result("persona_default", {"name": "默认人格"})
        deleted.personas_v3 = [{"name": "persona_other"}]  # 对话 persona 不在库
        persona_id, persona = await _call_new_api(
            deleted,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_gone",
        )
        self.assertEqual(persona_id, "persona_default")
        self.assertEqual(persona, {"name": "默认人格"})

if __name__ == "__main__":
    unittest.main()
