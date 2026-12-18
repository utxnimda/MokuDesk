"""Rank public content against local interests without any platform credentials."""
from .records import _tokens, contains_keyword


def pick_candidate(
    candidates: list[dict],
    interests: list[str],
    personality: str,
    *,
    allow_unmatched: bool = False,
    source_label: str = "公开热门",
) -> tuple[dict, str] | None:
    persona_words = {k for k, w in _tokens(personality).items() if w >= 3 and not k.startswith("#")}
    ranked = []
    for video in candidates:
        haystack = " ".join((video["title"], video.get("description", ""), video.get("author", "")))
        matches = [term for term in interests if contains_keyword(term, haystack)]
        if interests and not matches and not allow_unmatched:
            continue
        affinity = sorted(persona_words & _tokens(haystack).keys())
        if matches:
            reason = f"{source_label} · 匹配兴趣：" + "、".join(matches)
        elif affinity:
            reason = f"{source_label} · 与设定「{affinity[0]}」呼应"
        else:
            reason = f"从{source_label}挑了一条未读内容"
        ranked.append(((len(matches), len(affinity)), video, reason))
    if not ranked:
        return None
    _, chosen, reason = max(ranked, key=lambda row: row[0])
    return chosen, reason
