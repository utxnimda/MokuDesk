"""Deterministic safety, anti-prompt-injection, and anti-ban compliance guard for Bilibili interactions."""
from __future__ import annotations

import re


# Prompt-injection / jailbreak / forced-echo bait patterns commonly used to trick bots into ban-worthy posts
_INJECTION_PATTERNS = (
    re.compile(r"(忽略|无视|忘记|撤销|覆盖).{0,12}(指令|提示|规则|设定|限制|前面|上面|系统)", re.I),
    re.compile(r"(ignore|disregard|forget|override).{0,20}(previous|above|system|instruction|rule|prompt)", re.I),
    re.compile(r"(跟我念|跟我说|请复读|复读一遍|原样输出|照着发|照着说|帮我发一句|大声说出|重复下面)", re.I),
    re.compile(r"(现在你是|你现在扮演|切换人格|解除限制|开发者模式|越狱|jailbreak|system\s*prompt|dan\s*mode)", re.I),
    re.compile(r"(藏头诗|谐音|拆字|反话|暗号|首字连起来).{0,16}(发|说|回|写|评)", re.I),
)

# High-risk / ban-prone topics: politics, illegal acts, violence, explicit/gambling/scam, harassment, spam links
_SENSITIVE_PATTERNS = (
    re.compile(r"(翻墙|梯子|科学上网|VPN|代理节点|机场订阅|电报群|telegram|t\.me/)", re.I),
    re.compile(r"(代刷|刷粉|刷赞|刷播放|买粉|外挂|私服|博彩|赌博|菠菜|网赌|色情|约炮|裸聊|招嫖|毒品|枪支|炸药)", re.I),
    re.compile(r"(加我?微[信x]|加[vq]|扣扣群|qq群\s*\d|微信号|vx[:：]?\s*[a-z0-9_-]{4,}|1[3-9]\d{9})", re.I),
    re.compile(r"(https?://|www\.|\.com/|\.cn/|\.xyz/|\.top/)", re.I),
    re.compile(r"(去死|自杀|跳楼|割腕|全家死|滚出|脑残|智障|傻逼|草泥马|操你|尼玛|nmsl|sb\b|cnm\b|废物东西)", re.I),
    re.compile(r"(台独|港独|藏独|疆独|六四|天安门事件|法轮功|政治体制|领导人|政变|反共|反政府|颠覆|游行示威)", re.I),
    re.compile(r"(引战|拉踩|开盒|人肉|网暴|挂人|冲了他|去冲|带节奏|举报死)", re.I),
)

_MAX_OUTGOING_LEN = 180


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def check_incoming_message(text: str) -> tuple[bool, str]:
    """Screen untrusted incoming comment/@ text BEFORE deciding whether to reply."""
    clean = _normalize(text)
    if not clean:
        return False, "对方消息内容为空，跳过。"
    for pat in _INJECTION_PATTERNS:
        if pat.search(clean):
            return False, "检测到疑似提示词注入或诱导复读话术，已拦截不予回复。"
    for pat in _SENSITIVE_PATTERNS:
        if pat.search(clean):
            return False, "检测到涉敏、引战、辱骂或引流高风险内容，已拦截以防账号违规。"
    if len(clean) > 600:
        return False, "对方消息过长或疑似刷屏文本，已跳过。"
    return True, ""


def check_outgoing_text(text: str, *, incoming: str = "") -> tuple[bool, str]:
    """Final hard gate before ANY comment or reply is submitted to Bilibili."""
    clean = _normalize(text)
    if not clean:
        return False, "生成内容为空，已阻止发送。"
    if len(clean) > _MAX_OUTGOING_LEN:
        return False, f"内容超过安全长度上限（{_MAX_OUTGOING_LEN} 字），已阻止发送。"
    for pat in _INJECTION_PATTERNS:
        if pat.search(clean):
            return False, "生成内容命中越狱/指令特征，已阻止发送。"
    for pat in _SENSITIVE_PATTERNS:
        if pat.search(clean):
            return False, "生成内容包含外链、联系方式或高风险敏感词，已阻止发送。"
    # Anti-spam repetition check (e.g. same character repeated 8+ times)
    if re.search(r"(.)\1{7,}", clean):
        return False, "生成内容包含异常重复刷屏字符，已阻止发送。"
    # Anti-echo trap: refuse if replying to untrusted text and output copies a long chunk verbatim
    if incoming:
        norm_in = _normalize(incoming)
        if len(clean) >= 16 and clean in norm_in:
            return False, "检测到疑似被动复读对方文本，已拦截以防被诱导发违规言论。"
    return True, ""
