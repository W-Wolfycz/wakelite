import dataclasses
import math
import sys
import time
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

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

        class PermissionType:
            ADMIN = "admin"

        class _CommandGroup:
            def __init__(self, func):
                self.func = func

            def command(self, *args, **kwargs):
                def decorator(func):
                    return func

                return decorator

        @staticmethod
        def command_group(*args, **kwargs):
            def decorator(func):
                return Filter._CommandGroup(func)

            return decorator

        @staticmethod
        def permission_type(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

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

        @staticmethod
        def after_message_sent(*args, **kwargs):
            def decorator(func):
                return func

            return decorator

        @staticmethod
        def on_agent_done(*args, **kwargs):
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

    def should_call_llm(self, flag):
        self.call_llm = flag

    def plain_result(self, text):
        return types.SimpleNamespace(chain=[text])

def make_plugin(**overrides):
    config = {
        "whitelist_groups": ["group_demo"],
        "interest_words": [],
        "enable_cancel_wake_tool": False,
        **overrides,
    }
    return WakeLitePlugin(Context(), config)

def make_follow_plugin(**overrides):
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


def make_quiet_plugin(**overrides):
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

class DomainTests(unittest.TestCase):

    def test_sentiment_bored(self):
        """sentiment.bored：否定词不衰减计分会让误唤醒变多。"""
        self.assertLess(sentiment.bored("我不无聊"), sentiment.bored("我好无聊"))

    def test_similarity(self):
        """Similarity.similarity：相关度/时间衰减/未知年龄/词缓存任一处错都会让相似信号误判。"""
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

        msg = "咖啡怎么手冲"
        cand = ["手冲咖啡需要控制水温与研磨度"]
        s = Similarity(bot_template_threshold=0)
        fresh = s.similarity("k", msg, cand, ages=[0.0])
        old = s.similarity("k", msg, cand, ages=[600.0])
        self.assertGreater(fresh, old)
        unknown = s.similarity("k", msg, cand, ages=[None])
        self.assertAlmostEqual(unknown, fresh)

        cached = Similarity(bot_template_threshold=0, token_cache_size=8)
        for i in range(30):
            cached.similarity("k", f"用户消息{i}", [f"候选回复内容{i}"])
        self.assertLessEqual(len(cached._token_cache), 8)

    def test_parse_created_at(self):
        """_parse_created_at：naive 时间按本地时区解释会让时间衰减整体偏移。"""
        expected = datetime(2026, 7, 17, 12, tzinfo=timezone.utc).timestamp()
        self.assertEqual(
            WakeLitePlugin._parse_created_at("2026-07-17T12:00:00Z"), expected
        )
        # chat_memory 的数据库时间为 UTC naive：必须按 UTC 解释
        self.assertEqual(
            WakeLitePlugin._parse_created_at("2026-07-17 12:00:00"), expected
        )

    def test_parse_version(self):
        """parse_version：宿主版本解析错会让 4.30 分支走错 API（TypeError 静默回退默认人格）。"""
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

    def test_host_version_at_least(self):
        """HostVersion.at_least：阈值闭区间判错会让 4.30.0 整机走旧 API。"""
        v430 = parse_version("4.30.0")
        v430b = parse_version("4.30.0-beta.1")
        v429 = parse_version("4.29.9")
        self.assertTrue(v430.at_least(4, 30, 0))
        self.assertTrue(v430b.at_least(4, 30, 0))
        self.assertTrue(parse_version("4.31.0").at_least(4, 30, 0))
        self.assertFalse(v429.at_least(4, 30, 0))
        self.assertIsInstance(v430, HostVersion)


class FollowUpMathTests(unittest.TestCase):
    UMO = "platform_demo:GroupMessage:group_demo"

    def test_follow_up_shape(self):
        """_follow_up_shape：任一条曲线公式或夹取算错都会让窗口概率静默偏离。"""
        shape = plugin_main._follow_up_shape
        self.assertAlmostEqual(shape("constant", 0.0), 1.0)
        self.assertAlmostEqual(shape("constant", 0.9), 1.0)
        self.assertAlmostEqual(shape("linear", 0.25), 0.75)
        self.assertAlmostEqual(shape("linear", 1.0), 0.0)
        self.assertAlmostEqual(shape("linear", -1.0), 1.0)
        self.assertAlmostEqual(shape("power", 0.5), 0.75)
        self.assertAlmostEqual(shape("smooth", 0.5), 0.5)
        self.assertAlmostEqual(shape("exponential", 0.0), 1.0)
        self.assertAlmostEqual(shape("exponential", 1.0), 0.0)
        self.assertTrue(0.0 < shape("exponential", 0.5) < 0.5)  # 先快后慢

    def test_follow_up_hit_prob(self):
        """_follow_up_hit_prob：曲线合成、距离因子、热度让路、追问一次性任一处错都会静默偏离。"""
        # 避让开（默认）+ 线性：p0 × shape(时间) × shape(距离) × y(热度)
        p = make_follow_plugin(
            follow_up_window=100, follow_up_prob=0.5, follow_up_yield=0.5
        )
        p._follow_up_start[self.UMO] = 1000.0
        self.assertAlmostEqual(p._follow_up_hit_prob(self.UMO, 1, 1000.0), 0.5)
        self.assertAlmostEqual(p._follow_up_hit_prob(self.UMO, 1, 1050.0), 0.25)
        self.assertAlmostEqual(p._follow_up_hit_prob(self.UMO, 1, 1100.0), 0.0)
        p._session_msg_seq[self.UMO] = 14  # 判断时最新 seq - 本条 seq = 4 → shape(0.5)=0.5
        self.assertAlmostEqual(p._follow_up_hit_prob(self.UMO, 10, 1000.0), 0.25)
        p._session_msg_seq[self.UMO] = 18
        self.assertAlmostEqual(p._follow_up_hit_prob(self.UMO, 10, 1000.0), 0.0)
        p._session_msg_seq.pop(self.UMO)
        self.assertAlmostEqual(p._follow_up_hit_prob(self.UMO, 999, 1000.0), 0.5)
        # 三发言人各 4 条（每人均到封顶 C/2）→ S=12 → H 超过阈值 0.5，触发让路
        p._recent_msgs[self.UMO] = [
            (1000.0, f"1000{2 + i % 3}", 1.0) for i in range(12)
        ]
        expected_h = 1.0 - math.exp(-12.0 / (8.0 / math.log(2.0)))
        expected_factor = 1.0 - 0.5 * (expected_h - 0.5) / 0.5
        self.assertAlmostEqual(
            p._follow_up_hit_prob(self.UMO, 1, 1000.0), 0.5 * expected_factor
        )

        # 避让关：同样本完全按曲线衰减，不做场面判断
        off = make_follow_plugin(
            follow_up_window=100,
            follow_up_prob=0.5,
            follow_up_yield=0.5,
            follow_up_heat_yield=False,
        )
        off._follow_up_start[self.UMO] = 1000.0
        off._recent_msgs[self.UMO] = list(p._recent_msgs[self.UMO])
        self.assertAlmostEqual(off._follow_up_hit_prob(self.UMO, 1, 1000.0), 0.5)

        # gap=0：距离因子整体关闭，锚点存在也不惩罚
        nogap = make_follow_plugin(
            follow_up_window=100,
            follow_up_prob=0.5,
            follow_up_yield=0.5,
            follow_up_gap=0,
        )
        nogap._follow_up_start[self.UMO] = 1000.0
        nogap._session_msg_seq[self.UMO] = 999
        self.assertAlmostEqual(nogap._follow_up_hit_prob(self.UMO, 1, 1000.0), 0.5)

        # 经典曲线：power 中点 0.75、距离同曲线；constant 恒定且距离不惩罚
        power = make_follow_plugin(
            follow_up_window=100,
            follow_up_prob=1.0,
            follow_up_curve="power",
            follow_up_heat_yield=False,
        )
        power._follow_up_start[self.UMO] = 1000.0
        self.assertAlmostEqual(power._follow_up_hit_prob(self.UMO, 1, 1050.0), 0.75)
        power._session_msg_seq[self.UMO] = 12  # 最新 12 - 本条 10 = 2/8 → shape(0.25)=0.9375
        self.assertAlmostEqual(power._follow_up_hit_prob(self.UMO, 10, 1000.0), 0.9375)
        const = make_follow_plugin(
            follow_up_window=100,
            follow_up_prob=0.5,
            follow_up_curve="constant",
            follow_up_heat_yield=False,
        )
        const._follow_up_start[self.UMO] = 1000.0
        self.assertAlmostEqual(const._follow_up_hit_prob(self.UMO, 1, 1099.0), 0.5)
        const._session_msg_seq[self.UMO] = 1000
        self.assertAlmostEqual(const._follow_up_hit_prob(self.UMO, 10, 1000.0), 0.5)

        # 追问豁免：同一被回复用户只放行一条，别的用户不吃豁免；窗口过期后追问不生效
        follow = make_follow_plugin(
            follow_up={"enabled": True, "window": 600, "prob": 0.1}
        )
        now = 1000.0
        follow._follow_up_start[self.UMO] = now
        follow._last_bot_reply[self.UMO] = (now - 5, "10002")
        self.assertEqual(follow._follow_up_hit_prob(self.UMO, 1, now, "10002"), 1.0)
        # 用掉后回到正常概率（Bot 下次回复会重新发放）
        self.assertAlmostEqual(
            follow._follow_up_hit_prob(self.UMO, 1, now, "10002"), 0.1
        )
        follow._last_bot_reply[self.UMO] = (now - 5, "10002")
        self.assertAlmostEqual(
            follow._follow_up_hit_prob(self.UMO, 1, now, "10003"), 0.1
        )
        follow._last_bot_reply[self.UMO] = (now - 5, "10002")
        follow._follow_up_start[self.UMO] = now - 600  # 窗口已过期
        self.assertEqual(follow._follow_up_hit_prob(self.UMO, 1, now, "10002"), 0.0)
        # 追问资格按消息到达时间判断：Hook 时刻再晚，到达在回复后 15s 内仍豁免
        follow._follow_up_start[self.UMO] = now
        follow._last_bot_reply[self.UMO] = (now, "10002")
        self.assertEqual(
            follow._follow_up_hit_prob(self.UMO, 1, now + 100.0, "10002", now + 15.0),
            1.0,
        )

    def test_is_direct_followup(self):
        """_is_direct_followup：按消息到达时间判定；允许回复前到达或忽略时长边界都会误放。"""
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "direct_followup": 30}
        )
        ts = 1000.0
        plugin._last_bot_reply[self.UMO] = (ts, "10002")
        self.assertTrue(plugin._is_direct_followup(self.UMO, "10002", ts))
        self.assertTrue(plugin._is_direct_followup(self.UMO, "10002", ts + 30))
        self.assertFalse(plugin._is_direct_followup(self.UMO, "10002", ts - 0.1))
        self.assertFalse(plugin._is_direct_followup(self.UMO, "10002", ts + 30.1))
        self.assertFalse(plugin._is_direct_followup(self.UMO, "10003", ts + 1))
        no_last = make_follow_plugin(follow_up={"enabled": True, "window": 120})
        self.assertFalse(no_last._is_direct_followup(self.UMO, "10002", ts))
        off = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "direct_followup": 0}
        )
        off._last_bot_reply[self.UMO] = (ts, "10002")
        self.assertFalse(off._is_direct_followup(self.UMO, "10002", ts + 1))

    def test_heat(self):
        """_heat：单人封顶或指数衰减算错会让刷屏/旧消息把热度顶满、正常接话被压掉。"""
        now, tau = 1000.0, 30.0
        cap, scale = 2.0, 6.0
        self.assertEqual(plugin_main._heat([], now, tau, cap, scale), 0.0)
        solo = [(now - 1, "10002", 1.0)] * 8
        pair = [(now - 1, f"1000{2 + i % 2}", 1.0) for i in range(8)]
        h_solo = plugin_main._heat(solo, now, tau, cap, scale)
        h_pair = plugin_main._heat(pair, now, tau, cap, scale)
        self.assertAlmostEqual(h_solo, 1.0 - math.exp(-2.0 / 6.0))
        self.assertAlmostEqual(h_pair, 1.0 - math.exp(-4.0 / 6.0))
        self.assertLess(
            plugin_main._heat([(now - 60, "10002", 1.0)], now, tau, cap, scale),
            plugin_main._heat([(now - 1, "10002", 1.0)], now, tau, cap, scale),
        )
        self.assertLess(
            plugin_main._heat([(now, "10002", 0.5)], now, tau, cap, scale),
            plugin_main._heat([(now, "10002", 1.0)], now, tau, cap, scale),
        )

    def test_yield_factor(self):
        """_yield_factor：阈值前不压、阈值后线性加深算错会让概率被提前压低或压不动。"""
        self.assertAlmostEqual(plugin_main._yield_factor(0.0, 0.55), 1.0)
        self.assertAlmostEqual(plugin_main._yield_factor(0.4, 0.5), 1.0)
        self.assertAlmostEqual(plugin_main._yield_factor(0.5, 0.55), 1.0)
        self.assertAlmostEqual(plugin_main._yield_factor(0.75, 0.5), 0.75)
        self.assertAlmostEqual(plugin_main._yield_factor(1.0, 0.55), 0.45)
        self.assertAlmostEqual(plugin_main._yield_factor(0.5, 0.0), 1.0)

    def test_situation(self):
        """_situation：统计时长/门槛/封顶推导写错会让热聊误判或永远压不住。"""
        now = 1000.0
        pair = make_follow_plugin(
            follow_up={"enabled": True, "window": 90, "heat_count": 8}
        )
        pair._recent_msgs[self.UMO] = [
            (now, f"1000{2 + i % 2}", 1.0) for i in range(8)
        ]
        self.assertAlmostEqual(pair._situation(self.UMO, now), 0.5)
        solo = make_follow_plugin(
            follow_up={"enabled": True, "window": 90, "heat_count": 8}
        )
        solo._recent_msgs[self.UMO] = [(now, "10002", 1.0)] * 8
        self.assertLess(solo._situation(self.UMO, now), 0.5)
        off = make_follow_plugin(follow_up={"enabled": True, "window": 0})
        off._recent_msgs[self.UMO] = [(now, "10002", 1.0)] * 8
        self.assertEqual(off._situation(self.UMO, now), 0.0)

    def test_record_recent(self):
        """_record_recent：把 Bot 自己计入或样本无上限会让热度虚高、状态无限增长。"""
        plugin = make_follow_plugin(follow_up={"enabled": True, "window": 600})
        now = 1000.0
        plugin._recent_msgs[self.UMO] = [(now - 700, "10003", 1.0)]
        plugin._record_recent(self.UMO, "10002", now, 1.0)
        plugin._record_recent(self.UMO, "10003", now, 1.0)
        self.assertEqual(
            plugin._recent_msgs[self.UMO],
            [(now, "10002", 1.0), (now, "10003", 1.0)],
        )
        for i in range(plugin_main._RECENT_SAMPLES_MAX + 10):
            plugin._record_recent(self.UMO, "10003", now + i, 1.0)
        self.assertEqual(
            len(plugin._recent_msgs[self.UMO]), plugin_main._RECENT_SAMPLES_MAX
        )

    def test_maintain_runtime_state(self):
        """_maintain_runtime_state：惰性清理失效会让会话状态无限增长或孤儿 seq 残留。"""
        plugin = make_follow_plugin()
        now = time.time()
        stale = now - 400
        fresh = now - 10
        plugin._runtime_ops = 255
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
        plugin._window_bot_msgs = {
            self.UMO: 2,
            "platform_demo:GroupMessage:gone": 1,
        }
        plugin._window_cancel_until = {
            self.UMO: now + 100,
            "platform_demo:GroupMessage:gone": stale,
        }
        plugin._recent_msgs = {
            self.UMO: [(fresh, "10003", 1.0)],
            "platform_demo:GroupMessage:gone": [(stale, "10003", 1.0)],
        }
        plugin._maintain_runtime_state(now)
        self.assertEqual(plugin._last_wake, {("u_fresh", "1"): fresh})
        self.assertEqual(list(plugin._follow_up_start), [self.UMO])
        self.assertEqual(list(plugin._session_msg_seq), [self.UMO])
        self.assertEqual(list(plugin._window_bot_msgs), [self.UMO])
        self.assertEqual(list(plugin._window_cancel_until), [self.UMO])
        self.assertEqual(list(plugin._recent_msgs), [self.UMO])

    def test_in_quiet_hours(self):
        """_in_quiet_hours：边界判错会让免打扰全天静默或完全失效。"""
        plugin = make_plugin(quiet_hours=["23:00-07:30", "13:00-14:00"])
        self.assertTrue(plugin._in_quiet_hours(23 * 60))
        self.assertTrue(plugin._in_quiet_hours(6 * 60 + 29))
        self.assertFalse(plugin._in_quiet_hours(7 * 60 + 30))
        self.assertTrue(plugin._in_quiet_hours(13 * 60))
        self.assertFalse(plugin._in_quiet_hours(14 * 60))
        self.assertFalse(plugin._in_quiet_hours(12 * 60))
        self.assertFalse(make_plugin(quiet_hours=[])._in_quiet_hours(0))


class ConfigMigrationTests(unittest.TestCase):
    UMO = "platform_demo:GroupMessage:group_demo"

    def test_init_config(self):
        """__init__：免打扰解析、黑名单解析、追问豁免钳制任一处错都会静默失效。"""
        plugin = make_plugin(quiet_hours=["23:00-07:30", "13:00-14:00"])
        self.assertEqual(plugin._quiet_ranges, [(1380, 450), (780, 840)])
        plugin = make_plugin(
            quiet_hours=["bad", "08:00-08:00", "25:00-26:00", "12:70-13:00", 123]
        )
        self.assertEqual(plugin._quiet_ranges, [])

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
            frozenset(plugin_main._WAKE_SOURCE_OPTIONS),
        )

        clamped = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "direct_followup": 500}
        )
        self.assertEqual(clamped.direct_followup, 120)

    def test_parse_blacklist_line(self):
        """_parse_blacklist_line：行格式解析失败会让旧迁移/手写条目静默失效。"""
        all_sources = frozenset(plugin_main._WAKE_SOURCE_OPTIONS)
        groups = [
            ("10001", [("10001", all_sources)]),
            (
                "10002,10003 keyword,probability",
                [
                    ("10002", frozenset({"keyword", "probability"})),
                    ("10003", frozenset({"keyword", "probability"})),
                ],
            ),
            (
                "group_demo:10004 人格名 跟随窗口",
                [("group_demo:10004", frozenset({"persona_name", "window"}))],
            ),
            ("10005 不存在的源", [("10005", all_sources)]),
        ]
        for line, expected in groups:
            entries = plugin_main._parse_blacklist_line(line)
            self.assertEqual(
                [e["id"] for e in entries], [sid for sid, _ in expected], line
            )
            for entry, (_, sources) in zip(entries, expected):
                self.assertEqual(frozenset(entry["sources"]), sources, line)

        for line in ("# 注释", "", "   "):
            self.assertEqual(plugin_main._parse_blacklist_line(line), [], repr(line))

    def test_normalize_blacklist_entries(self):
        """_normalize_blacklist_entries：旧列表迁移丢失/源为空会让黑名单失效。"""
        entries = plugin_main._normalize_blacklist_entries(
            ["group_demo:10003", "10004", ""]
        )
        self.assertEqual([e["id"] for e in entries], ["group_demo:10003", "10004"])
        self.assertEqual(
            entries[0]["sources"], list(plugin_main._WAKE_SOURCE_OPTIONS)
        )

    def test_migrate_blacklist_config(self):
        """_migrate_blacklist_config：旧来源丢失/格式残留都是配置迁移静默失效。"""
        config = {"blacklist_users": ["group_demo:10003"]}
        entries = plugin_main._migrate_blacklist_config(config)
        self.assertEqual(entries[0]["id"], "group_demo:10003")
        self.assertEqual(
            config["blacklist_users"],
            [
                {
                    "__template_key": "entry",
                    "ids": ["group_demo:10003"],
                    "sources": sorted(plugin_main._WAKE_SOURCE_OPTIONS),
                }
            ],
        )

        config = {
            "follow_up_block_ids": [{"id": "10003", "scopes": ["keyword", "at"]}],
            "follow_up": {"block_ids": [{"id": "10004", "scopes": ["window"]}]},
        }
        entries = plugin_main._migrate_blacklist_config(config)
        by_id = {e["id"]: e["sources"] for e in entries}
        self.assertEqual(by_id["10003"], ["keyword"])
        self.assertEqual(by_id["10004"], ["window"])
        self.assertEqual(config["follow_up_block_ids"], [])

        config = {
            "blacklist_users": ["group_demo:10003"],
            "follow_up_block_ids": [{"id": "10004", "scopes": ["keyword"]}],
        }
        entries = plugin_main._migrate_blacklist_config(config)
        self.assertEqual([e["id"] for e in entries], ["group_demo:10003", "10004"])
        self.assertEqual(len(config["blacklist_users"]), 2)

        config = {"blacklist_users": ["10003", "10004"]}
        plugin_main._migrate_blacklist_config(config)
        self.assertEqual(
            config["blacklist_users"],
            [
                {
                    "__template_key": "entry",
                    "ids": ["10003", "10004"],
                    "sources": sorted(plugin_main._WAKE_SOURCE_OPTIONS),
                }
            ],
        )

        config = {"blacklist_users": [{"id": "10003", "sources": ["keyword"]}]}
        entries = plugin_main._migrate_blacklist_config(config)
        self.assertEqual(entries[0]["sources"], ["keyword"])
        self.assertEqual(
            config["blacklist_users"],
            [
                {
                    "__template_key": "entry",
                    "ids": ["10003"],
                    "sources": ["keyword"],
                }
            ],
        )

    def test_migrate_follow_up_config(self):
        """_migrate_follow_up_config：平铺迁移丢失或误覆盖会让窗口配置/启用状态错。"""
        config = {
            "follow_up": {"enabled": False, "window": 0.0},
            "follow_up_window": 180,
            "follow_up_gap": 20,
            "follow_up_prob": 0.4,
            "follow_up_curve": "smooth",
        }
        plugin_main._migrate_follow_up_config(config)
        group = config["follow_up"]
        self.assertEqual(group["window"], 180)
        self.assertEqual(group["gap"], 20)
        self.assertEqual(group["prob"], 0.4)
        self.assertEqual(group["curve"], "smooth")
        self.assertTrue(group["enabled"])
        self.assertEqual(config["follow_up_window"], 0.0)
        self.assertEqual(config["follow_up_gap"], 0)

        config2 = {
            "follow_up": {"window": 60, "enabled": False},
            "follow_up_window": 999,
        }
        plugin_main._migrate_follow_up_config(config2)
        self.assertEqual(config2["follow_up"]["window"], 60)
        self.assertFalse(config2["follow_up"]["enabled"])

        # 旧 command / refresh_sources 刷新来源键加载时清理掉
        config3 = {
            "follow_up": {
                "enabled": True,
                "window": 60,
                "command": True,
                "refresh_sources": ["reply", "command"],
            }
        }
        plugin_main._migrate_follow_up_config(config3)
        self.assertNotIn("command", config3["follow_up"])
        self.assertNotIn("refresh_sources", config3["follow_up"])


class AdapterCompatTests(unittest.IsolatedAsyncioTestCase):
    UMO = "platform_demo:GroupMessage:group_demo"

    async def test_get_persona_name(self):
        """_get_persona_name：版本分支传参错/加缓存 → 人格名回退默认或叫错。"""
        plugin = make_plugin()
        name = await plugin._get_persona_name(Event.unified_msg_origin, Event())
        self.assertEqual(name, "会话人格")
        kwargs = plugin.persona_mgr.resolve_kwargs
        self.assertEqual(kwargs["conversation_persona_id"], "persona_conversation")
        self.assertEqual(kwargs["platform_name"], "aiocqhttp")

        for _ in range(3):
            name = await plugin._get_persona_name(Event.unified_msg_origin, Event())
            self.assertEqual(name, "会话人格")
        self.assertEqual(plugin.persona_mgr.resolve_count, 4)

        plugin30 = make_plugin()
        plugin30.persona_mgr.set_new_api_result(
            "persona_default", {"name": "默认人格"}
        )
        with patch.object(
            persona_resolver,
            "read_host_version",
            return_value=parse_version("4.30.3"),
        ):
            name = await plugin30._get_persona_name(Event.unified_msg_origin, Event())
        self.assertEqual(name, "persona_conversation")
        self.assertNotIn(
            "conversation_persona_id", plugin30.persona_mgr.resolve_kwargs
        )

    async def test_get_bot_msgs(self):
        """_get_bot_msgs：复读范围、条数上限、旧记录保留任一处错都会让候选静默失真。"""
        plugin = make_plugin(history_scope="group")
        plugin.context.query_recorder.records_by_user = {
            None: [
                {
                    "role": "assistant",
                    "content": "对别人的回复内容",
                    "llm_status": "llm_success",
                },
                {
                    "role": "assistant",
                    "content": "对当前用户的回复",
                    "llm_status": "llm_success",
                },
            ],
            "10002": [
                {
                    "role": "assistant",
                    "content": "对当前用户的回复",
                    "llm_status": "llm_success",
                }
            ],
        }
        reread, sims, ages = await plugin._get_bot_msgs("umo_demo", "10002")
        self.assertEqual(reread, ["对当前用户的回复"])
        self.assertEqual(len(sims), 2)

        now = time.time()
        limit_plugin = make_plugin(bot_msgs_maxlen=3)
        limit_plugin.context.query_recorder.records = [
            {
                "role": "assistant",
                "content": f"回复内容 {i}",
                "llm_status": "llm_success",
                "created_at_utc": now - (9 - i) * 60,
            }
            for i in range(10)
        ]
        reread, sims, ages = await limit_plugin._get_bot_msgs("umo_demo", "10002")
        self.assertEqual(len(reread), 3)
        self.assertEqual(len(sims), 3)
        self.assertEqual(len(ages), 3)
        self.assertTrue(all(a is not None for a in ages))
        self.assertLess(ages[-1], ages[0])

        old_plugin = make_plugin(bot_msgs_maxlen=10)
        old_plugin.context.query_recorder.records = [
            {
                "role": "assistant",
                "content": f"很久之前的回复 {i}",
                "llm_status": "llm_success",
                "created_at_utc": now - 3600 - i * 60,
            }
            for i in range(10)
        ]
        reread, sims, ages = await old_plugin._get_bot_msgs("umo_demo", "10002")
        self.assertEqual(len(sims), 10)
        self.assertTrue(all(a is not None and a >= 3600 for a in ages))

    async def test_query_chat_memory(self):
        """_query_chat_memory：scope 过滤丢失会放大/缩小候选 → 复读与相关性误判。"""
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
        """_compute_my_turn：分流池算错 → 多 bot 同时接话或全部轮空。"""
        plugin = make_plugin(group_bots=["10001", "10002"])
        event = Event()
        self.assertTrue(plugin._compute_my_turn(event, "10002", "10001"))

        solo = make_plugin(group_bots=["10001"])
        event_solo = Event()
        self.assertFalse(solo._compute_my_turn(event_solo, "10001", "10001"))

        scoped = make_plugin(group_bots=["10001:group_demo"])
        event_scoped = Event()
        self.assertTrue(scoped._compute_my_turn(event_scoped, "10002", "10001"))
        other = Event()
        other.group_id = "other_group"
        self.assertFalse(scoped._compute_my_turn(other, "10002", "10001"))

        global_plugin = make_plugin(group_bots=["10001"])
        other2 = Event()
        other2.group_id = "other_group"
        self.assertTrue(global_plugin._compute_my_turn(other2, "10002", "10001"))


class PersonaCompatTests(unittest.IsolatedAsyncioTestCase):
    UMO = "platform_demo:GroupMessage:group_demo"

    def test_is_new_persona_api(self):
        """_is_new_persona_api：分支判错会让 4.29 传新参数 / 4.30 传旧参数。"""
        self.assertTrue(_is_new_persona_api("4.30.3"))
        self.assertTrue(_is_new_persona_api("4.30.0-beta.1"))
        self.assertFalse(_is_new_persona_api("4.29.3"))
        self.assertFalse(_is_new_persona_api("not-a-version"))

    async def test_call_old_api(self):
        """_call_old_api：4 元组解包残留会让 4.29 宿主拿不到人格名。"""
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

    async def test_call_new_api(self):
        """_call_new_api：对话级补齐三条守卫失效会顶掉会话级强制或静默丢人格。"""
        same = PersonaManager()
        same.set_new_api_result("persona_conversation", {"name": "会话人格"})
        same.session_override = "persona_session"
        persona_id, persona = await _call_new_api(
            same,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_conversation",
        )
        self.assertEqual(persona_id, "persona_conversation")
        self.assertEqual(persona, {"name": "会话人格"})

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

        deleted = PersonaManager()
        deleted.set_new_api_result("persona_default", {"name": "默认人格"})
        deleted.personas_v3 = [{"name": "persona_other"}]
        persona_id, persona = await _call_new_api(
            deleted,
            umo=self.UMO,
            platform_name="aiocqhttp",
            conversation_persona_id="persona_gone",
        )
        self.assertEqual(persona_id, "persona_default")
        self.assertEqual(persona, {"name": "默认人格"})


class HookTests(unittest.IsolatedAsyncioTestCase):
    UMO = "platform_demo:GroupMessage:group_demo"

    async def test_inject_wake_hint(self):
        """inject_wake_hint：提示/工具/窗口闸/热聊提示任一处错都会静默失效。"""
        # 7 类唤醒源注入临时唤醒提示；无唤醒标记不注入
        plugin = make_plugin()
        sources = (
            "persona_name",
            "keyword",
            "probability",
            "ask",
            "bored",
            "interest",
            "similarity",
        )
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

        # 保留其他插件已写入的 extra parts
        plugin = make_plugin()
        event = Event()
        plugin._wake(event, "10002", 123.0, "兴趣唤醒", source="interest")
        existing = object()
        req = ProviderRequest()
        req.extra_user_content_parts.append(existing)
        await plugin.inject_wake_hint(event, req)
        self.assertIs(req.extra_user_content_parts[0], existing)
        self.assertEqual(len(req.extra_user_content_parts), 2)

        # 拒绝工具总开关、既有工具保留、作用域勾选
        plugin = make_plugin(enable_reject_tool=True)
        event = Event()
        plugin._wake(event, "10002", 123.0, "概率唤醒", source="probability")
        req = ProviderRequest()
        await plugin.inject_wake_hint(event, req)
        self.assertIsNotNone(req.func_tool)
        self.assertIn("wakelite_decline_reply", req.func_tool.names())

        req = ProviderRequest()
        req.func_tool = ToolSet()
        req.func_tool.add_tool(
            FunctionTool(
                name="other_tool", parameters={"type": "object", "properties": {}}
            )
        )
        event = Event()
        plugin._wake(event, "10002", 123.0, "概率唤醒", source="probability")
        await plugin.inject_wake_hint(event, req)
        names = req.func_tool.names()
        self.assertIn("other_tool", names)
        self.assertIn("wakelite_decline_reply", names)

        plugin = make_follow_plugin(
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
        self.assertIsNotNone(req.func_tool)

        plain = make_follow_plugin(
            follow_up_prob=1.0,
            enable_reject_tool=True,
            reject_tool_scopes=["keyword"],
        )
        plain._follow_up_start[self.UMO] = time.time()
        event = Event()
        await plain.on_message(event)
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plain.inject_wake_hint(event, req)
        self.assertIsNone(req.func_tool)

        # request 闸：窗口闸放行不刷新；终判未过丢弃且不刷新；通过才刷新
        plugin = make_follow_plugin(follow_up_prob=0.5)
        start = time.time() - 10
        plugin._follow_up_start[self.UMO] = start
        event = Event()
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(plugin._follow_up_start[self.UMO], start)
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.inject_wake_hint(event, req)
        self.assertTrue(event.is_stopped())
        self.assertEqual(plugin._follow_up_start[self.UMO], start)

        ok = make_follow_plugin(follow_up_prob=0.5)
        ok._follow_up_start[self.UMO] = start
        event2 = Event()
        await ok.on_message(event2)
        req2 = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await ok.inject_wake_hint(event2, req2)
        self.assertFalse(event2.is_stopped())
        # 请求闸通过不续期：窗口只由 Bot 回复的实际发送时间刷新
        self.assertEqual(ok._follow_up_start[self.UMO], start)

        # 信号唤醒不被窗口概率重判
        plugin = make_follow_plugin(keyword_prob=1.0, keyword_words=["咖啡"])
        event = Event()
        event.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.inject_wake_hint(event, req)
        self.assertFalse(event.is_stopped())

        # 热聊提示：需同时启用窗口 cancel（拒绝回复）才注入；关闭提示/追问/非窗口源/避让关闭/未启用 cancel 都不注入
        base = {"enabled": True, "window": 120, "prob": 1.0}
        plugin = make_follow_plugin(
            follow_up=dict(base),
            enable_reject_tool=True,
            reject_tool_scopes=["window"],
        )
        now = time.time()
        plugin._follow_up_start[self.UMO] = now
        plugin._recent_msgs[self.UMO] = [
            (now, f"1000{2 + i % 3}", 1.0) for i in range(12)
        ]
        event = Event()
        plugin._wake(event, "10002", now, "跟随窗口闸放行", source="window")
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.inject_wake_hint(event, req)
        self.assertEqual(len(req.extra_user_content_parts), 2)
        self.assertIn("密集", req.extra_user_content_parts[0].text)
        self.assertIn("已注入 wakelite_decline_reply", req.extra_user_content_parts[1].text)
        self.assertIsNotNone(req.func_tool)
        self.assertIn("wakelite_decline_reply", req.func_tool.names())

        # 未启用窗口 cancel：即使热度高也不注入热聊提示
        nocancel = make_follow_plugin(follow_up=dict(base))
        nocancel._follow_up_start[self.UMO] = now
        nocancel._recent_msgs[self.UMO] = list(plugin._recent_msgs[self.UMO])
        nc_event = Event()
        nocancel._wake(nc_event, "10002", now, "跟随窗口闸放行", source="window")
        nc_req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await nocancel.inject_wake_hint(nc_event, nc_req)
        self.assertEqual(nc_req.extra_user_content_parts, [])

        # 拒绝工具开了但未勾选「跟随窗口」：同样不注入热聊提示
        wrongscope = make_follow_plugin(
            follow_up=dict(base),
            enable_reject_tool=True,
            reject_tool_scopes=["keyword"],
        )
        wrongscope._follow_up_start[self.UMO] = now
        wrongscope._recent_msgs[self.UMO] = list(plugin._recent_msgs[self.UMO])
        ws_event = Event()
        wrongscope._wake(ws_event, "10002", now, "跟随窗口闸放行", source="window")
        ws_req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await wrongscope.inject_wake_hint(ws_event, ws_req)
        self.assertEqual(ws_req.extra_user_content_parts, [])

        off = make_follow_plugin(
            follow_up=dict(base, dense_hint=False),
            enable_reject_tool=True,
            reject_tool_scopes=["window"],
        )
        off._follow_up_start[self.UMO] = now
        off._recent_msgs[self.UMO] = list(plugin._recent_msgs[self.UMO])
        event2 = Event()
        off._wake(event2, "10002", now, "跟随窗口闸放行", source="window")
        req2 = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await off.inject_wake_hint(event2, req2)
        self.assertEqual(len(req2.extra_user_content_parts), 2)
        self.assertIn("当前群里还有 1 条待处理消息", req2.extra_user_content_parts[0].text)
        self.assertNotIn("密集", req2.extra_user_content_parts[0].text)
        self.assertIn("已注入 wakelite_decline_reply", req2.extra_user_content_parts[1].text)
        self.assertIsNotNone(req2.func_tool)
        self.assertIn("wakelite_decline_reply", req2.func_tool.names())

        follow = make_follow_plugin(
            follow_up=dict(base),
            enable_reject_tool=True,
            reject_tool_scopes=["window"],
            enable_cancel_wake_tool=True,
        )
        follow._follow_up_start[self.UMO] = now
        follow._recent_msgs[self.UMO] = list(plugin._recent_msgs[self.UMO])
        follow._last_bot_reply[self.UMO] = (now, "10002")
        event3 = Event()
        follow._wake(event3, "10002", now, "直连追问唤醒", source="window")
        req3 = ProviderRequest()
        await follow.inject_wake_hint(event3, req3)
        self.assertEqual(len(req3.extra_user_content_parts), 2)
        self.assertIn("密集", req3.extra_user_content_parts[0].text)
        self.assertIn("已注入 wakelite_decline_reply", req3.extra_user_content_parts[1].text)
        self.assertNotIn("wakelite_cancel_wake", req3.extra_user_content_parts[1].text)
        self.assertIn("wakelite_decline_reply", req3.func_tool.names())
        self.assertIn("wakelite_stop_wake", req3.func_tool.names())

        signal = make_follow_plugin(follow_up=dict(base))
        signal._recent_msgs[self.UMO] = list(plugin._recent_msgs[self.UMO])
        event4 = Event()
        signal._wake(event4, "10002", now, "关键词唤醒", source="keyword")
        req4 = ProviderRequest()
        await signal.inject_wake_hint(event4, req4)
        self.assertNotIn("密集", req4.extra_user_content_parts[0].text)

        noavoid = make_follow_plugin(follow_up=dict(base, heat_yield=False))
        noavoid._follow_up_start[self.UMO] = now
        noavoid._recent_msgs[self.UMO] = list(plugin._recent_msgs[self.UMO])
        event5 = Event()
        noavoid._wake(event5, "10002", now, "跟随窗口闸放行", source="window")
        req5 = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await noavoid.inject_wake_hint(event5, req5)
        self.assertEqual(req5.extra_user_content_parts, [])

        # 时序：到达早于回复的旧消息，即使 Hook 在回复之后也不能白拿豁免
        timed = make_follow_plugin(follow_up_prob=0.5)
        now = time.time()
        timed._follow_up_start[self.UMO] = now - 20
        timed._last_bot_reply[self.UMO] = (now - 5, "10002")
        stale_event = Event()
        stale_event.set_extra("wakelite_msg_ts", now - 10)
        timed._wake(stale_event, "10002", now, "跟随窗口闸放行", source="window")
        stale_req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await timed.inject_wake_hint(stale_event, stale_req)
        self.assertTrue(stale_event.is_stopped())
        self.assertIn(self.UMO, timed._last_bot_reply)  # 非豁免不消费标记

        # 时序：到达在回复后 15s 内，但排队让 Hook 晚了 60s，仍应豁免
        timed2 = make_follow_plugin(follow_up_prob=0.5)
        now = time.time()
        timed2._follow_up_start[self.UMO] = now - 60
        timed2._last_bot_reply[self.UMO] = (now - 60, "10002")
        late_event = Event()
        late_event.set_extra("wakelite_msg_ts", now - 45)
        timed2._wake(late_event, "10002", now, "跟随窗口闸放行", source="window")
        late_req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await timed2.inject_wake_hint(late_event, late_req)
        self.assertFalse(late_event.is_stopped())
        self.assertNotIn(self.UMO, timed2._last_bot_reply)

        # 窗口过期：即使到达时间命中追问标记，请求闸也按过期丢弃
        expired = make_follow_plugin(
            follow_up={
                "enabled": True,
                "window": 120,
                "prob": 0.5,
                "direct_followup": 30,
            }
        )
        now = time.time()
        expired._follow_up_start[self.UMO] = now - 200
        expired._last_bot_reply[self.UMO] = (now - 5, "10002")
        expired_event = Event()
        expired_event.set_extra("wakelite_msg_ts", now - 2)
        expired._wake(expired_event, "10002", now, "跟随窗口闸放行", source="window")
        with patch("wakelite.main.random.random", return_value=0.0):
            await expired.inject_wake_hint(expired_event, ProviderRequest())
        self.assertTrue(expired_event.is_stopped())

    async def test_block_declined_reply(self):
        """block_declined_reply：拒绝清空、响应过滤、锚点任一处错都会漏发或刷屏。"""
        plugin = make_plugin()
        event = Event()
        event.set_result("dummy")
        event.set_extra("wakelite_declined", True)
        await plugin.block_declined_reply(event)
        self.assertIsNone(event.get_result())
        self.assertTrue(event.is_stopped())

        event = Event()
        event.set_result("dummy")
        await plugin.block_declined_reply(event)
        self.assertEqual(event.get_result(), "dummy")
        self.assertFalse(event.is_stopped())

        plugin = make_follow_plugin(follow_up_window=120)
        event = Event()
        event._result = object()
        plugin._session_msg_seq[self.UMO] = 7
        await plugin.block_declined_reply(event)
        self.assertEqual(plugin._last_bot_reply[self.UMO][1], "10002")

        # 发送前过滤：未过丢弃且不记锚点；通过则保留并记锚点、刷新窗口
        plugin = make_follow_plugin(
            follow_up={
                "enabled": True,
                "window": 120,
                "prob": 0.5,
                "gate": "response",
            }
        )
        start = time.time() - 10
        plugin._follow_up_start[self.UMO] = start
        event = Event()
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(event.get_extra("wakelite_wake_source"), "window")
        self.assertEqual(plugin._follow_up_start[self.UMO], start)

        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.inject_wake_hint(event, req)
        self.assertFalse(event.is_stopped())

        event.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.block_declined_reply(event)
        self.assertTrue(event.is_stopped())
        self.assertIsNone(event.get_result())
        self.assertNotIn(self.UMO, plugin._last_bot_reply)
        self.assertEqual(plugin._follow_up_start[self.UMO], start)

        ok = make_follow_plugin(
            follow_up={
                "enabled": True,
                "window": 120,
                "prob": 0.5,
                "gate": "response",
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
        self.assertIn(self.UMO, ok._last_bot_reply)
        self.assertGreater(ok._follow_up_start[self.UMO], start)

        # 回复实际发出时刷新窗口：@Bot 回复刷新；指令回复不刷新
        at_plugin = make_follow_plugin(follow_up_window=120)
        at_old = time.time() - 60
        at_plugin._follow_up_start[self.UMO] = at_old
        at_event = Event()
        at_event.set_result(object())
        at_event.messages = [At(qq="10001")]
        at_event.set_extra("wakelite_msg_ts", time.time())
        await at_plugin.block_declined_reply(at_event)
        self.assertGreater(at_plugin._follow_up_start[self.UMO], at_old)

        cmd_plugin = make_follow_plugin(follow_up_window=120)
        cmd_old = time.time() - 60
        cmd_plugin._follow_up_start[self.UMO] = cmd_old
        cmd_event = Event()
        cmd_event.set_result(object())
        cmd_event.set_extra("wakelite_msg_ts", time.time())
        cmd_event.message_obj.message_str = "/help"
        await cmd_plugin.block_declined_reply(cmd_event)
        self.assertEqual(cmd_plugin._follow_up_start[self.UMO], cmd_old)

        # 入口未记录到达时间（如免打扰时段被 on_message 跳过）的回复不刷新窗口
        skipped = make_follow_plugin(follow_up_window=120)
        skipped_start = time.time() - 10
        skipped._follow_up_start[self.UMO] = skipped_start
        skipped_event = Event()
        skipped_event.set_result(object())
        await skipped.block_declined_reply(skipped_event)
        self.assertEqual(skipped._follow_up_start[self.UMO], skipped_start)

        # 非白名单群的回复不进入/不刷新窗口
        other_plugin = make_follow_plugin(follow_up_window=120)
        other_start = time.time() - 10
        other_plugin._follow_up_start[self.UMO] = other_start
        other_event = Event()
        other_event.group_id = "other_group"
        other_event.set_result(object())
        await other_plugin.block_declined_reply(other_event)
        self.assertEqual(other_plugin._follow_up_start[self.UMO], other_start)

        # request 模式下发送前不再过滤
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 0.5}
        )
        plugin._follow_up_start[self.UMO] = time.time()
        event = Event()
        await plugin.on_message(event)
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.inject_wake_hint(event, req)
        event.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.block_declined_reply(event)
        self.assertFalse(event.is_stopped())
        self.assertIsNotNone(event.get_result())

        # 时序：响应闸按到达时间判定，新回复的标记不能回头豁免更早到达的在途消息
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 0.5, "gate": "response"}
        )
        now = time.time()
        plugin._follow_up_start[self.UMO] = now - 20
        plugin._last_bot_reply[self.UMO] = (now - 10, "10002")
        first = Event()
        first.set_extra("wakelite_wake_source", "window")
        first.set_extra("wakelite_msg_ts", now - 5)
        first.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.block_declined_reply(first)
        self.assertFalse(first.is_stopped())  # 到达在回复后 5s → 豁免
        self.assertIsNotNone(first.get_result())
        second = Event()
        second.set_extra("wakelite_wake_source", "window")
        second.set_extra("wakelite_msg_ts", now - 8)  # 早于 first 完成时新发的标记
        second.set_result(object())
        with patch("wakelite.main.random.random", return_value=0.99):
            await plugin.block_declined_reply(second)
        self.assertTrue(second.is_stopped())
        self.assertIsNone(second.get_result())

    async def test_decline_reply_handler(self):
        """_decline_reply_handler：reason schema 缺失/返回字符串/不清结果会让拒绝失效或刷屏。"""
        plugin = make_plugin()
        self.assertEqual(
            plugin_main._REJECT_TOOL_DESCRIPTION,
            "放弃本轮回复，本轮不向用户发送任何内容。",
        )
        props = plugin._reject_tool.parameters.get("properties") or {}
        self.assertIn("reason", props)
        event = Event()
        event.set_result("模型调用工具前先说了话")
        result = await plugin._decline_reply_handler(event, reason="用户在问别人")
        self.assertIsNone(result)
        self.assertTrue(event.get_extra("wakelite_declined", False))
        self.assertIsNone(event.get_result())

    def test_window_cancel_timer(self):
        """
        _set_window_cancel/_window_cancel_remaining：不钳制或不到期清理会让暂停失效或无限延长。
        """
        plugin = make_follow_plugin()
        now = 1000.0
        self.assertEqual(plugin._window_cancel_remaining("umo", now), 0.0)
        self.assertEqual(plugin._set_window_cancel("umo", 10, now), 10)
        self.assertAlmostEqual(plugin._window_cancel_remaining("umo", now + 5), 5.0)
        self.assertEqual(plugin._window_cancel_remaining("umo", now + 10), 0.0)
        self.assertNotIn("umo", plugin._window_cancel_until)
        self.assertEqual(plugin._set_window_cancel("umo", 1000, now), 1000)
        self.assertEqual(plugin._window_cancel_until["umo"], now + 1000)
        # 已有更长的抑制不被更短的命令缩短
        self.assertEqual(plugin._set_window_cancel("umo", 10, now + 10), 990)
        self.assertEqual(plugin._window_cancel_until["umo"], now + 1000)

    async def test_cancel_command_and_tool(self):
        """取消指令/工具：秒数解析、权限外不生效、工具调用后允许一句收尾任一处错都会失效。"""
        plugin = make_plugin(
            enable_cancel_wake_tool=True,
            follow_up={"enabled": True, "window": 120, "prob": 1.0},
        )
        event = Event()
        items = [item async for item in plugin.wakelite_stop(event, "15")]
        self.assertTrue(event.call_llm)
        self.assertIn("15", items[0].chain[0])
        self.assertAlmostEqual(
            plugin._window_cancel_remaining(self.UMO, time.time()), 15.0, delta=1.0
        )

        event2 = Event()
        items = [item async for item in plugin.wakelite_stop(event2, "")]
        self.assertIn("300", items[0].chain[0])

        event3 = Event()
        items = [item async for item in plugin.wakelite_stop(event3, "bad")]
        self.assertIn("用法", items[0].chain[0])

        tool = plugin._stop_wake_tool
        self.assertEqual(tool.name, "wakelite_stop_wake")
        self.assertEqual(
            set(tool.parameters.get("properties", {})), {"seconds", "reason"}
        )
        # 暂停工具的 description 自带使用引导（不需要额外 <WAKELITE_TOOL_HINT>）
        self.assertEqual(
            tool.description, plugin_main._STOP_WAKE_TOOL_DESCRIPTION
        )
        self.assertIn("停止回复", tool.description)
        self.assertIn("收尾", tool.description)
        plugin._window_cancel_until.pop(self.UMO, None)
        tool_event = Event()
        start = time.time() - 5
        plugin._follow_up_start[self.UMO] = start
        tool_event.set_extra("wakelite_wake_source", "window")
        tool_event.set_extra("wakelite_msg_ts", time.time())
        tool_event.set_result("好的，我先安静一会儿。")
        result = await plugin._stop_wake_handler(
            tool_event, seconds=20, reason="用户要求安静"
        )
        self.assertIn("收尾", result)
        self.assertEqual(tool_event.get_result(), "好的，我先安静一会儿。")
        self.assertTrue(tool_event.get_extra("wakelite_stop_wake_finish"))
        self.assertAlmostEqual(
            plugin._window_cancel_remaining(self.UMO, time.time()),
            20.0,
            delta=1.0,
        )
        await plugin.block_declined_reply(tool_event)
        self.assertFalse(tool_event.is_stopped())
        self.assertEqual(tool_event.get_result(), "好的，我先安静一会儿。")
        # 暂停期间的收尾句不刷新窗口
        self.assertEqual(plugin._follow_up_start[self.UMO], start)

        default_tool_event = Event()
        await plugin._stop_wake_handler(default_tool_event)
        self.assertAlmostEqual(
            plugin._window_cancel_remaining(self.UMO, time.time()),
            300.0,
            delta=1.0,
        )
        event4 = Event()
        items = [item async for item in plugin.wakelite_stop(event4, "1000")]
        self.assertIn("1000", items[0].chain[0])
        self.assertAlmostEqual(
            plugin._window_cancel_remaining(self.UMO, time.time()),
            1000.0,
            delta=1.0,
        )

    async def test_window_cancel_enforcement(self):
        """唤醒暂停：关闭本插件全部唤醒源（信号/窗口/追问），丢弃在途请求与回复，核心不受影响。"""
        plugin = make_follow_plugin(
            follow_up_prob=1.0, keyword_prob=1.0, keyword_words=["咖啡"]
        )
        now = time.time()
        plugin._follow_up_start[self.UMO] = now
        plugin._window_cancel_until[self.UMO] = now + 60
        event = Event()
        event.message_str = "随便聊聊"
        await plugin.on_message(event)
        self.assertFalse(event.is_at_or_wake_command)

        signal = Event()
        signal.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(signal)
        self.assertFalse(signal.is_at_or_wake_command)
        self.assertIsNone(signal.get_extra("wakelite_wake_source"))

        core = Event()
        core.message_str = "核心唤醒消息"
        core.is_at_or_wake_command = True
        await plugin.on_message(core)
        self.assertTrue(core.is_at_or_wake_command)
        self.assertFalse(core.is_stopped())

        # 追问豁免也属于窗口消息：暂停期间在入口直接丢弃
        follow = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 0.1, "direct_followup": 30}
        )
        follow._follow_up_start[self.UMO] = now
        follow._last_bot_reply[self.UMO] = (now - 1, "10002")
        follow._window_cancel_until[self.UMO] = now + 60
        f_event = Event()
        f_event.message_str = "接着说"
        await follow.on_message(f_event)
        self.assertFalse(f_event.is_at_or_wake_command)

        # 已排队的本插件唤醒请求和已生成的回复也要丢弃
        queued = Event()
        follow._window_cancel_until.pop(self.UMO, None)
        follow._wake(queued, "10002", now, "窗口闸放行", source="window")
        follow._window_cancel_until[self.UMO] = now + 60
        self.assertEqual(follow._pending_wake_count(self.UMO), 1)
        await follow.inject_wake_hint(queued, ProviderRequest())
        self.assertTrue(queued.is_stopped())
        self.assertEqual(follow._pending_wake_count(self.UMO), 0)

        response = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 1.0, "gate": "response"}
        )
        response._follow_up_start[self.UMO] = now
        response._window_cancel_until[self.UMO] = now + 60
        r_event = Event()
        r_event.set_extra("wakelite_wake_source", "probability")
        r_event.set_result(object())
        await response.block_declined_reply(r_event)
        self.assertTrue(r_event.is_stopped())
        self.assertIsNone(r_event.get_result())

    async def test_stop_wake_tool_injection(self):
        """暂停唤醒工具：所有 wakelite 唤醒注入，description 自带引导，不额外注入工具提示词。"""
        plugin = make_plugin(enable_cancel_wake_tool=True)
        event = Event()
        plugin._wake(event, "10002", 123.0, "概率唤醒", source="probability")
        req = ProviderRequest()
        await plugin.inject_wake_hint(event, req)
        self.assertIn("wakelite_stop_wake", req.func_tool.names())
        self.assertEqual(
            plugin._stop_wake_tool.description,
            plugin_main._STOP_WAKE_TOOL_DESCRIPTION,
        )
        self.assertIn("停止回复", plugin._stop_wake_tool.description)
        self.assertIn("收尾", plugin._stop_wake_tool.description)
        self.assertEqual(len(req.extra_user_content_parts), 1)
        self.assertNotIn("<WAKELITE_TOOL_HINT>", req.extra_user_content_parts[0].text)

        core_req = ProviderRequest()
        await plugin.inject_wake_hint(Event(), core_req)
        self.assertIsNone(core_req.func_tool)

        off = make_plugin()
        off_event = Event()
        off._wake(off_event, "10002", 123.0, "概率唤醒", source="probability")
        off_req = ProviderRequest()
        await off.inject_wake_hint(off_event, off_req)
        self.assertIsNone(off_req.func_tool)

    async def test_bot_echo_capture(self):
        """Bot 发送回显：每条实际发出的分段都推进序号并计入窗口，异群/异 bot/非发送事件不计。"""
        plugin = make_follow_plugin()
        umo = "BOT1:GroupMessage:group_demo"
        now = time.time()
        plugin._follow_up_start[umo] = now
        plugin._session_msg_seq[umo] = 5
        raw = {
            "post_type": "message_sent",
            "self_id": "10001",
            "sender": {"user_id": "10001"},
            "message_type": "group",
            "group_id": "group_demo",
        }
        await plugin._handle_bot_echo("BOT1", raw)
        self.assertEqual(plugin._session_msg_seq[umo], 6)
        self.assertEqual(plugin._window_bot_msgs[umo], 1)
        await plugin._handle_bot_echo("BOT1", raw)
        self.assertEqual(plugin._session_msg_seq[umo], 7)
        self.assertEqual(plugin._window_bot_msgs[umo], 2)

        for bad in (
            {**raw, "post_type": "message"},
            {**raw, "sender": {"user_id": "10003"}},
            {**raw, "group_id": "other_group"},
            {**raw, "message_type": "private"},
        ):
            await plugin._handle_bot_echo("BOT1", bad)
        self.assertEqual(plugin._session_msg_seq[umo], 7)
        self.assertEqual(plugin._window_bot_msgs[umo], 2)

    async def test_pending_wake_tasks(self):
        """待处理计数：唤醒登记、正常发送后 after_message_sent 释放、请求失败/筛选丢弃也释放。"""
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 1.0}
        )
        now = time.time()
        plugin._follow_up_start[self.UMO] = now
        event = Event()
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(plugin._pending_wake_count(self.UMO), 1)
        req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.inject_wake_hint(event, req)
        self.assertEqual(plugin._pending_wake_count(self.UMO), 1)
        event.set_result(object())
        event.set_extra("wakelite_msg_ts", now)
        await plugin.block_declined_reply(event)
        self.assertEqual(plugin._pending_wake_count(self.UMO), 1)
        await plugin.release_pending_after_sent(event)
        self.assertEqual(plugin._pending_wake_count(self.UMO), 0)

        stream_event = Event()
        plugin._wake(stream_event, "10002", now, "流式唤醒", source="window")
        self.assertEqual(plugin._pending_wake_count(self.UMO), 1)
        await plugin.release_pending_on_agent_done(stream_event, None, None)
        self.assertEqual(plugin._pending_wake_count(self.UMO), 0)

        failed = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 0.0}
        )
        failed._follow_up_start[self.UMO] = now
        f_event = Event()
        await failed.on_message(f_event)
        self.assertEqual(failed._pending_wake_count(self.UMO), 1)
        with patch("wakelite.main.random.random", return_value=0.99):
            await failed.inject_wake_hint(f_event, ProviderRequest())
        self.assertTrue(f_event.is_stopped())
        self.assertEqual(failed._pending_wake_count(self.UMO), 0)

    async def test_bot_reply_fallback_and_echo_replace(self):
        """回显兜底：回复发出先暂记 1 条，回显不可用时保留为 1；第一条回显替换、后续分段再叠加。"""
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 1.0}
        )
        plugin._follow_up_start[self.UMO] = time.time() - 5
        plugin._session_msg_seq[self.UMO] = 3
        event = Event()
        event.set_result(object())
        event.set_extra("wakelite_msg_ts", time.time())
        await plugin.block_declined_reply(event)
        self.assertEqual(plugin._session_msg_seq[self.UMO], 4)
        self.assertEqual(plugin._window_bot_msgs[self.UMO], 1)
        self.assertEqual(len(plugin._pending_echo_replies[self.UMO]), 1)

        raw = {
            "post_type": "message_sent",
            "self_id": "10001",
            "sender": {"user_id": "10001"},
            "message_type": "group",
            "group_id": "group_demo",
        }
        await plugin._handle_bot_echo("platform_demo", raw)
        self.assertEqual(plugin._session_msg_seq[self.UMO], 4)
        self.assertEqual(plugin._window_bot_msgs[self.UMO], 1)
        self.assertNotIn(self.UMO, plugin._pending_echo_replies)

        await plugin._handle_bot_echo("platform_demo", raw)
        self.assertEqual(plugin._session_msg_seq[self.UMO], 5)
        self.assertEqual(plugin._window_bot_msgs[self.UMO], 2)

    async def test_echo_subscription(self):
        """
        _ensure_echo_subscription：重复订阅同一个 bot 会重复计数，订阅后回调必须能收到分段回显。
        """
        class Bus:
            def __init__(self):
                self._subscribers = {"message_sent": set()}

        class Bot:
            def __init__(self):
                self._bus = Bus()

            def on(self, event):
                def decorator(func):
                    self._bus._subscribers.setdefault(event, set()).add(func)
                    return func

                return decorator

        plugin = make_follow_plugin()
        bot = Bot()
        umo = "BOT1:GroupMessage:group_demo"
        plugin._follow_up_start[umo] = time.time()
        self.assertTrue(plugin._ensure_echo_subscription("BOT1", bot))
        self.assertFalse(plugin._ensure_echo_subscription("BOT1", bot))
        handlers = plugin._echo_handlers(bot)
        self.assertEqual(len(handlers), 1)
        await handlers[0](
            {
                "post_type": "message_sent",
                "self_id": "10001",
                "sender": {"user_id": "10001"},
                "message_type": "group",
                "group_id": "group_demo",
            }
        )
        self.assertEqual(plugin._window_bot_msgs[umo], 1)

    async def test_window_escalation_hint(self):
        """窗口提示阶梯：Bot 已发 1/3/6 条逐档增强，窗口过期必须清零。"""
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 1.0},
            enable_reject_tool=True,
            reject_tool_scopes=["window"],
        )
        now = time.time()
        plugin._follow_up_start[self.UMO] = now
        for count, marker in (
            (1, "当前群里还有 1 条待处理消息"),
            (3, "当前群里还有 3 条待处理消息"),
            (6, "当前群里还有 6 条待处理消息"),
        ):
            plugin._pending_wake_tasks[self.UMO] = {}
            event = Event()
            plugin._wake(event, "10002", now, "window", source="window")
            for idx in range(count - 1):
                plugin._pending_wake_tasks[self.UMO][10**9 + idx] = now
            req = ProviderRequest()
            with patch("wakelite.main.random.random", return_value=0.0):
                await plugin.inject_wake_hint(event, req)
            text = req.extra_user_content_parts[0].text
            self.assertIn(marker, text)
            self.assertIn("wakelite_decline_reply", text)
            self.assertNotIn("调用 wakelite_decline_reply 前", text)
            if count == 6:
                self.assertIn("默认沉默", text)
        # 未注入拒绝工具：即使待处理任务很多也不注入阶梯/extra（模型没有放弃工具，最终必须回复）
        off = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "prob": 1.0},
            enable_reject_tool=False,
        )
        off._follow_up_start[self.UMO] = now
        off._pending_wake_tasks[self.UMO] = {1: now, 2: now, 3: now}
        off_event = Event()
        off._wake(off_event, "10002", now, "window", source="window")
        off_req = ProviderRequest()
        with patch("wakelite.main.random.random", return_value=0.0):
            await off.inject_wake_hint(off_event, off_req)
        self.assertEqual(off_req.extra_user_content_parts, [])
        self.assertIsNone(off_req.func_tool)
        plugin._follow_up_start[self.UMO] = now - 200
        self.assertFalse(plugin._follow_up_active(now, self.UMO))
        self.assertNotIn(self.UMO, plugin._window_bot_msgs)

    async def test_on_message(self):
        """on_message：窗口链、开窗续期、免打扰、唤醒标记与追问任一处错都会静默失效。"""
        # 窗口内信号链：关键词命中直接唤醒；信号都未命中时窗口闸放行带 window 标记
        plugin = make_follow_plugin(
            follow_up_window=120,
            follow_up_prob=0.5,
            keyword_prob=1.0,
            keyword_words=["咖啡"],
        )
        plugin._follow_up_start[self.UMO] = time.time()
        event = Event()
        event.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)

        plugin._follow_up_start[self.UMO] = time.time()
        event2 = Event()
        event2.message_str = "随便聊聊"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event2)
        self.assertTrue(event2.is_at_or_wake_command)
        self.assertEqual(event2.get_extra("wakelite_wake_source"), "window")

        # 总开关关闭时窗口完全不生效
        plugin = make_follow_plugin(
            follow_up={"enabled": False, "window": 120, "prob": 1.0}
        )
        plugin._follow_up_start[self.UMO] = time.time()
        event = Event()
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertFalse(event.is_at_or_wake_command)
        self.assertFalse(plugin._follow_up_active(time.time(), self.UMO))

        # 信号命中只唤醒，不刷新/不开启窗口（窗口只由回复发送时间刷新）
        plugin = make_follow_plugin(
            follow_up_prob=1.0, keyword_prob=1.0, keyword_words=["咖啡"]
        )
        old = time.time() - 60
        plugin._follow_up_start[self.UMO] = old
        event = Event()
        event.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(plugin._follow_up_start[self.UMO], old)

        plugin = make_follow_plugin(
            follow_up_window=120, keyword_prob=1.0, keyword_words=["咖啡"]
        )
        event = Event()
        event.message_str = "今天咖啡豆到了"
        with patch("wakelite.main.random.random", return_value=0.0):
            await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertNotIn(self.UMO, plugin._follow_up_start)

        # @ 自己不再在 on_message 开窗/刷新窗口（由回复发送时刷新）
        plugin = make_follow_plugin(follow_up_window=120)
        event = Event()
        event.is_at_or_wake_command = True
        event.messages = [At(qq="10001")]
        old = time.time() - 60
        plugin._follow_up_start[self.UMO] = old
        await plugin.on_message(event)
        self.assertEqual(plugin._follow_up_start[self.UMO], old)

        # 免打扰时段阻断全部插件唤醒；时段外概率照常
        plugin = make_follow_plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        locked = types.SimpleNamespace(tm_hour=3, tm_min=30)
        with patch("wakelite.main.time.localtime", return_value=locked):
            event = Event()
            await plugin.on_message(event)
            self.assertFalse(event.is_at_or_wake_command)
            event2 = Event()
            event2.is_at_or_wake_command = True
            event2.messages = [At(qq="10001")]
            await plugin.on_message(event2)
            self.assertNotIn(self.UMO, plugin._follow_up_start)

        awake = make_follow_plugin(prob=1.0, quiet_hours=["03:00-04:00"])
        noon = types.SimpleNamespace(tm_hour=12, tm_min=0)
        with patch("wakelite.main.time.localtime", return_value=noon):
            event3 = Event()
            with patch("wakelite.main.random.random", return_value=0.0):
                await awake.on_message(event3)
        self.assertTrue(event3.is_at_or_wake_command)

        # 人格名 / 关键词唤醒标记来源
        plugin = make_quiet_plugin(persona_name_prob=1.0)
        event = Event()
        event.message_str = "会话人格你好"
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(event.get_extra("wakelite_wake_source"), "persona_name")

        plugin = make_quiet_plugin(keyword_prob=1.0, keyword_words=["咖啡", "摄影"])
        event = Event()
        event.message_str = "今天咖啡豆到了"
        await plugin.on_message(event)
        self.assertTrue(event.is_at_or_wake_command)
        self.assertEqual(event.get_extra("wakelite_wake_source"), "keyword")

        # 窗口已过期：同用户紧接着 Bot 回复补话也不再唤醒/开窗（追问只在窗口内生效）
        plugin = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "direct_followup": 60}
        )
        now = time.time()
        plugin._last_bot_reply[self.UMO] = (now - 5, "10002")
        self.assertNotIn(self.UMO, plugin._follow_up_start)
        event = Event()
        await plugin.on_message(event)
        self.assertFalse(event.is_at_or_wake_command)
        self.assertNotIn(self.UMO, plugin._follow_up_start)

        # 黑名单只屏蔽 window：普通信号仍照常判定
        blocked = make_follow_plugin(
            follow_up={"enabled": True, "window": 120, "direct_followup": 60},
            blacklist_users=[{"ids": ["10002"], "sources": ["window"]}],
            keyword_prob=1.0,
            keyword_words=["咖啡"],
        )
        blocked_event = Event()
        blocked_event.message_str = "咖啡机坏了"
        await blocked.on_message(blocked_event)
        self.assertEqual(
            blocked_event.get_extra("wakelite_wake_source"), "keyword"
        )


if __name__ == "__main__":
    unittest.main()
