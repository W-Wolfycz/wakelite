"""当前会话 Persona 解析适配：session 强制 > conversation persona > 会话默认。

AstrBot 4.30 改了 ``PersonaManager.resolve_selected_persona`` 的签名与返回值：

===========  ===================================================  ==========================
             4.29 及更早                                         4.30+
===========  ===================================================  ==========================
签名         (umo, conversation_persona_id, platform_name,        (umo, platform_name)
             provider_settings=)
返回         4 元组 (id, persona, force_id, use_webchat)          3 元组 (id, persona, use_webchat)
对话级       宿主内部处理                                         需调用方自行补齐
===========  ===================================================  ==========================

按宿主版本分支，而不是靠 TypeError 试探——版本解析函数有单测，分支差异一眼可读。
4.30 的 resolve 会把会话级覆盖（session_overrides）折进返回值，因此只要该覆盖存在，
就不再拿对话级 persona 覆盖它。
"""

from typing import Any

from astrbot.api import logger

from .astrbot_version import parse_version, read_host_version

#: 引入新签名（收窄参数、3 元组返回）的版本。
PERSONA_API_CHANGED_AT = (4, 30, 0)

#: 4.30 后会话覆盖里可能出现的 persona 路径（两种 runner 的键都看）。
_PERSONA_OVERRIDE_KEYS = (
    "agent.config.persona.persona_id",
    "agent.config.persona_id",
)


def _tag() -> str:
    return "[WakeLite]"


def _override_reader(manager: Any) -> Any | None:
    """选一个能读会话覆盖的入口；读不到返回 None。

    优先用宿主内部同源实现 ``astrbot.core.session_overrides.get_overrides``（语义与
    ``resolve_selected_persona`` 一致）；宿主没有该模块时退回 ``manager.acm.get_overrides``。
    """
    try:
        from astrbot.core.session_overrides import get_overrides  # type: ignore
    except Exception as exc:
        logger.debug(f"{_tag()} session_overrides 不可用（{type(exc).__name__}）")
    else:
        return get_overrides

    getter = getattr(getattr(manager, "acm", None), "get_overrides", None)
    return getter if callable(getter) else None


async def _session_persona_override(manager: Any, umo: str) -> str | None:
    """读 4.30 的会话级强制人格；读不到（旧版/结构变化/异常）一律当没有。

    4.30 的 resolve 会把这份覆盖折进返回值，所以只要它存在，对话级 persona 就不该再覆盖。
    """
    if not umo:
        return None
    reader = _override_reader(manager)
    if reader is None:
        return None
    try:
        raw = await reader(str(umo))
    except Exception as exc:
        # 读不到会话覆盖时按「没有强制人格」继续，不能因它崩掉整条解析链路
        logger.debug(f"{_tag()} 读取会话覆盖失败 umo={umo}（{type(exc).__name__}）")
        return None
    if not isinstance(raw, dict):
        return None
    overrides = raw.get("overrides") if isinstance(raw.get("overrides"), dict) else raw
    for key in _PERSONA_OVERRIDE_KEYS:
        value = overrides.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _is_new_persona_api(host_version: str | None = None) -> bool:
    """宿主是否使用 4.30+ 的 resolve_selected_persona 签名。

    ``host_version`` 传版本串可覆盖宿主探测（测试与诊断用）；不传则读真实宿主。
    版本解析不出来时按 4.29 分支处理并记 WARNING——不为宿主形态做防御性探测：
    签名探测会被 ``**kwargs`` 转发误判成新版，再静默丢掉对话级人格，比直接按旧版
    走（旧版多传参在 4.30 上会 TypeError 暴露）更难发现。
    """
    if host_version is not None:
        version = parse_version(host_version)
        if version is None:
            logger.warning(
                f"{_tag()} 版本串无法解析（{host_version!r}），按 4.29 分支处理"
            )
            return False
    else:
        version = read_host_version()
        if version is None:
            logger.warning(f"{_tag()} 读不到 AstrBot 版本，按 4.29 分支处理")
            return False
    return version.at_least(*PERSONA_API_CHANGED_AT)


async def _call_new_api(
    manager: Any,
    *,
    umo: str,
    platform_name: str,
    conversation_persona_id: str | None,
) -> tuple[str | None, Any | None]:
    """4.30+：签名只收 umo/platform_name，返回 3 元组；对话级 persona 需自己补。"""
    result = await manager.resolve_selected_persona(
        umo=umo,
        platform_name=platform_name,
    )
    persona_id, persona = result[0], result[1]
    if conversation_persona_id:
        override = await _session_persona_override(manager, umo)
        if override:
            # 会话级强制优先于对话级：resolve 已经把覆盖折进结果，这里不再用对话 persona 覆盖
            logger.debug(
                f"{_tag()} 会话级 persona 覆盖生效（{override}），跳过对话级补齐 umo={umo}"
            )
            return persona_id, persona
        persona_id, persona = _apply_conversation_persona(
            manager,
            persona_id=persona_id,
            persona=persona,
            conversation_persona_id=conversation_persona_id,
        )
    return persona_id, persona


async def _call_old_api(
    manager: Any,
    *,
    umo: str,
    platform_name: str,
    conversation_persona_id: str | None,
) -> tuple[str | None, Any | None]:
    """4.29 及更早：宿主自己处理对话级 persona，返回 4 元组。"""
    result = await manager.resolve_selected_persona(
        umo=umo,
        conversation_persona_id=conversation_persona_id,
        platform_name=platform_name,
    )
    return result[0], result[1]


async def _call_resolve_selected_persona(
    manager: Any,
    *,
    umo: str,
    platform_name: str,
    conversation_persona_id: str | None,
) -> tuple[str | None, Any | None]:
    """按宿主版本选择调用方式，返回 (persona_id, persona) 二元组。"""
    if _is_new_persona_api():
        return await _call_new_api(
            manager,
            umo=umo,
            platform_name=platform_name,
            conversation_persona_id=conversation_persona_id,
        )
    return await _call_old_api(
        manager,
        umo=umo,
        platform_name=platform_name,
        conversation_persona_id=conversation_persona_id,
    )


def _apply_conversation_persona(
    manager: Any,
    *,
    persona_id: str | None,
    persona: Any | None,
    conversation_persona_id: str,
) -> tuple[str | None, Any | None]:
    """4.30 下补齐对话级 persona：仅当解析结果还不是它时才覆盖。

    4.30 的 resolve 已经把 session 强制（config_overrides）折进了配置值，所以这里只在
    "结果与对话 persona 不同"时才让对话级生效，避免顶掉会话级强制。
    对话里记的 persona 已删除时保持配置侧结果，不许静默变空人格。
    """
    if persona_id == conversation_persona_id:
        return persona_id, persona
    personas_v3 = getattr(manager, "personas_v3", None)
    if not personas_v3:
        return persona_id, persona
    matched = next(
        (item for item in personas_v3 if item.get("name") == conversation_persona_id),
        None,
    )
    if matched is None:
        return persona_id, persona
    return conversation_persona_id, matched


async def resolve_persona(
    manager: Any,
    *,
    umo: str,
    platform_name: str,
    conversation_persona_id: str | None,
) -> tuple[str | None, Any | None]:
    """按宿主版本解析当前生效 persona，返回 (persona_id, persona) 二元组。"""
    return await _call_resolve_selected_persona(
        manager,
        umo=umo,
        platform_name=platform_name,
        conversation_persona_id=conversation_persona_id,
    )
