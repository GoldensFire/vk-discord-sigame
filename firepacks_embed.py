"""Сборка Discord Embed для пака FirePacks.

Правила отображения:
- без тегов;
- без средней/максимальной длительности медиафайлов;
- без слова «AI» в тексте;
- без пометок «18+» и «Плагиат»;
- полоски процентов прикрепляются PNG-картинкой (embed.image = attachment://shares.png);
- постоянные ссылки /pack/{id}/play и /pack/{id}/download + «Скачать пакет в Steam» при наличии зеркала.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import quote

from firepacks_bars import MUSIC_TOPIC, is_musical, topic_info, universe_of

# Лимиты Discord Embed API
DISCORD_TITLE_LIMIT = 256
DISCORD_DESCRIPTION_LIMIT = 4096
DISCORD_AUTHOR_NAME_LIMIT = 256
DISCORD_FIELD_NAME_LIMIT = 256
DISCORD_FIELD_VALUE_LIMIT = 1024
DISCORD_EMBED_TOTAL_LIMIT = 6000

SIZE_LIMIT_BYTES = 150 * 1024 * 1024  # 150 МБ — предел SIGame
AUTHORS_SHOWN = 8
REPEATS_HEAD = 3

# Фирменная палитра цветов типов паков (из web/style.css)
TOPIC_COLORS: dict[str, int] = {
    "anime": 0xEC1E5F,
    "manga": 0xFF6B35,
    "games": 0x12CFE0,
    "movies": 0x3DDC6E,
    "cartoons": 0x8B3FF5,
    "books": 0xF0A836,
    "comics": 0x3D6FFF,
    "music": 0xFF4FA3,
    "sport": 0x3FB95A,
    "mixed": 0x1FDCA4,
    "other": 0x1FDCA4,
    "misc": 0x4F8CFF,
}
DEFAULT_COLOR = 0x4F8CFF

TOPIC_ICONS: dict[str, str] = {
    "anime": "🌸",
    "manga": "📖",
    "games": "🎮",
    "movies": "🎬",
    "cartoons": "🎨",
    "books": "📚",
    "comics": "💬",
    "music": "🎵",
    "sport": "⚽",
    "mixed": "🧩",
    "other": "🧩",
    "misc": "📦",
}

LEVEL_ICONS: dict[str, str] = {
    "easy": "🟢",
    "medium": "🟡",
    "hard": "🟠",
    "veryHard": "🔴",
}

LANGUAGE_BADGES = {
    "uk": "UA",
    "kk": "KZ",
}


def _truncate(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def plural_ru(n: int, one: str, few: str, many: str) -> str:
    n_abs = abs(int(n))
    mod100 = n_abs % 100
    mod10 = n_abs % 10
    if 11 <= mod100 <= 19:
        return many
    if mod10 == 1:
        return one
    if 2 <= mod10 <= 4:
        return few
    return many


def format_size(size_bytes: int | float | None) -> str:
    if not size_bytes or size_bytes <= 0:
        return ""
    mb = size_bytes / (1024 * 1024)
    if mb >= 100:
        return f"{mb:.0f} МБ"
    if mb >= 1:
        return f"{mb:.1f} МБ"
    kb = size_bytes / 1024
    return f"{kb:.0f} КБ"


def format_pack_duration(seconds: int | float | None) -> str:
    if not seconds or seconds <= 0:
        return ""
    total_min = max(1, int(round(seconds / 60)))
    hours, mins = divmod(total_min, 60)
    if hours > 0:
        return f"~{hours} ч {mins:02d} мин" if mins > 0 else f"~{hours} ч"
    return f"~{mins} мин"


def _alarm_emoji(share: float | None, warn: float | None, alarm: float | None) -> str:
    if share is None:
        return ""
    if alarm is not None and share >= alarm:
        return " 🔴"
    if warn is not None and share >= warn:
        return " 🟡"
    return ""


def _lang_badge(raw: str | None) -> str:
    code = str(raw or "").split("-")[0].strip().lower()
    if not code or code in ("unknown", "other"):
        return ""
    return LANGUAGE_BADGES.get(code, code.upper())


def pack_url(pack: dict[str, Any], base_url: str) -> str:
    base = base_url.rstrip("/")
    pid = pack["id"]
    slug = (pack.get("slug") or "").strip()
    return f"{base}/pack/{pid}-{slug}" if slug else f"{base}/pack/{pid}"


def download_url(pack: dict[str, Any], base_url: str) -> str:
    return f"{base_url.rstrip('/')}/pack/{pack['id']}/download"


def play_url(pack: dict[str, Any], base_url: str) -> str:
    return f"{base_url.rstrip('/')}/pack/{pack['id']}/play"


def steam_url(pack: dict[str, Any]) -> str | None:
    steam = pack.get("steam")
    if isinstance(steam, dict) and steam.get("id"):
        return f"https://steamcommunity.com/sharedfiles/filedetails/?id={steam['id']}"
    return None


def logo_url(pack: dict[str, Any], base_url: str) -> str | None:
    logo = pack.get("logo")
    if not logo:
        return None
    if str(logo).startswith(("http://", "https://")):
        return str(logo)
    return f"{base_url.rstrip('/')}{logo}"


def determine_color(pack: dict[str, Any], facets: dict[str, Any]) -> int:
    primary = pack.get("primaryTopic")
    if primary in ("mixed", "other") and is_musical(pack, facets):
        return TOPIC_COLORS["music"]
    return TOPIC_COLORS.get(primary or "", DEFAULT_COLOR)


def _clean_comment(text: str | None) -> str:
    if not text:
        return ""
    # Убираем лишние пустые строки подряд и обрезаем простыни
    cleaned = re.sub(r"\n{3,}", "\n\n", text.strip())
    return _truncate(cleaned, 450)


def _build_type_line(pack: dict[str, Any], facets: dict[str, Any]) -> str:
    parts: list[str] = []
    primary = pack.get("primaryTopic")
    uni = universe_of(pack, facets)

    if primary:
        info = topic_info(primary, facets)
        icon = TOPIC_ICONS.get(primary, "📦")
        pack_name = info["packName"]
        if uni:
            parts.append(f"{icon} **{pack_name} ({uni['name']})**")
        elif primary in ("mixed", "other", "misc", "unknown"):
            parts.append(f"{icon} **{pack_name}**")
        else:
            pct = round(float(pack.get("primaryShare") or 0) * 100)
            label = f"{pack_name} {pct}%" if pct > 0 else pack_name
            parts.append(f"{icon} **{label}**")

    # Предмет пака («целиком про одно»), если это не вселенная
    if not uni:
        own = float(facets.get("subjectPackShare") or 0.5)
        franchises = pack.get("franchises") or []
        top = franchises[0] if franchises else None
        if top and float(top.get("share") or 0) >= own:
            pct = round(float(top["share"]) * 100)
            parts.append(f"🎯 **{top['name']} {pct}%**")

    # Музыкальный поверх основного типа
    if is_musical(pack, facets) and primary != MUSIC_TOPIC:
        m_pct = round(float((pack.get("topicShares") or {}).get(MUSIC_TOPIC) or 0) * 100)
        m_label = f"Музпак {m_pct}%" if m_pct > 0 else "Музпак"
        parts.append(f"🎵 **{m_label}**")

    # Серия паков автора
    series = pack.get("series")
    if isinstance(series, dict) and series.get("name"):
        parts.append(f"📦 **Серия: {series['name']}**")

    # Мемность — только если публично включена на сайте
    meme = pack.get("meme")
    if facets.get("memesPublic") and isinstance(meme, dict) and meme.get("state") == "meme":
        m_pct = round(float(meme.get("share") or 0) * 100)
        parts.append(f"🤡 **Мемный {m_pct}%**" if m_pct > 0 else "🤡 **Мемный**")

    # Уровень сложности (если у пака уже есть статистика SIGame)
    stats = pack.get("stats")
    if isinstance(stats, dict) and stats.get("levelName"):
        lvl_icon = LEVEL_ICONS.get(stats.get("levelKey") or "", "📊")
        parts.append(f"{lvl_icon} **{stats['levelName']}**")

    return " · ".join(parts)


def _build_repeats_line(pack: dict[str, Any], facets: dict[str, Any]) -> str:
    if universe_of(pack, facets):
        return ""
    own = float(facets.get("subjectPackShare") or 0.5)
    items = [
        f
        for f in (pack.get("franchises") or [])
        if f.get("kind") == "work" and float(f.get("share") or 0) < own
    ]
    if not items:
        return ""

    total = sum(max(0, int(f.get("themes") or 0) - 1) for f in items)
    share = min(1.0, sum(float(f.get("share") or 0) for f in items))
    pct = round(share * 100)
    alarm = _alarm_emoji(
        share,
        facets.get("repeatWarnShare"),
        facets.get("repeatAlarmShare"),
    )

    shown = [f"{f['name']} ×{f['themes']}" for f in items[:REPEATS_HEAD]]
    hidden = len(items) - len(shown)
    tail = f" *(и ещё {hidden})*" if hidden > 0 else ""

    return f"🔁 **Повторы:** {total} ({pct}%{alarm}) — {', '.join(shown)}{tail}"


def _build_meta_block(pack: dict[str, Any], facets: dict[str, Any]) -> str:
    """Строка данных пака: вопросы, размер, язык, спецвопросы, длительность пака,
    чужие ссылки и аудитория (без средней/максимальной длительности медиа и без слова AI).
    """
    lines: list[str] = []

    # Строка 1: вопросы (+ раунды/темы), размер, язык
    row1: list[str] = []
    q_count = pack.get("questionCount")
    if q_count:
        r_count = pack.get("roundCount")
        t_count = pack.get("themeCount")
        sub_parts: list[str] = []
        if r_count:
            sub_parts.append(f"{r_count} {plural_ru(r_count, 'раунд', 'раунда', 'раундов')}")
        if t_count:
            sub_parts.append(f"{t_count} {plural_ru(t_count, 'тема', 'темы', 'тем')}")
        sub = f" *({' · '.join(sub_parts)})*" if sub_parts else ""
        row1.append(f"❓ **{q_count}** вопр.{sub}")

    size_bytes = pack.get("size")
    size_str = format_size(size_bytes)
    if size_str:
        size_warn = " 🔴 >150 МБ" if (size_bytes and size_bytes > SIZE_LIMIT_BYTES) else ""
        row1.append(f"💾 **{size_str}**{size_warn}")

    lang = _lang_badge(pack.get("language"))
    if lang:
        row1.append(f"🌐 **{lang}**")

    if row1:
        lines.append(" · ".join(row1))

    # Строка 2: спецвопросы, расчётная длительность пака, чужие ссылки
    row2: list[str] = []
    special_count = pack.get("specialCount")
    if special_count is not None:
        if special_count == 0:
            row2.append("⚡ Спецвопросы: **0**")
        else:
            share = (special_count / q_count) if (q_count and q_count > 0) else None
            alarm = _alarm_emoji(
                share,
                facets.get("specialWarnShare"),
                facets.get("specialAlarmShare"),
            )
            special_names = facets.get("specialNames") or {}
            stat = pack.get("specialStat") or {}
            breakdown = [
                f"{special_names.get(k, k)} ×{v}"
                for k, v in sorted(stat.items(), key=lambda kv: -kv[1])
                if v
            ]
            details: list[str] = []
            if share is not None:
                details.append(f"{round(share * 100)}%{alarm}")
            if breakdown:
                details.append(", ".join(breakdown))
            suffix = f" ({' — '.join(details)})" if details else ""
            row2.append(f"⚡ Спецвопросы: **{special_count}**{suffix}")

    dur = format_pack_duration(pack.get("packDuration"))
    if dur:
        row2.append(f"⏱️ **{dur}**")

    offsite = pack.get("offsite")
    if isinstance(offsite, dict):
        own_cnt = int(offsite.get("own") or 0)
        ext_cnt = int(offsite.get("offsite") or 0)
        tot_cnt = own_cnt + ext_cnt
        if tot_cnt > 0:
            ext_share = ext_cnt / tot_cnt
            warn = float(facets.get("offsiteWarnShare") or 0.1)
            if ext_share >= warn:
                alarm = _alarm_emoji(ext_share, warn, facets.get("offsiteBrokenShare"))
                row2.append(f"🔗 Вне пака: **{round(ext_share * 100)}%**{alarm}")

    if row2:
        lines.append(" · ".join(row2))

    # Строка 3: целевая аудитория (без упоминания AI)
    audience = pack.get("audience")
    if (
        isinstance(audience, dict)
        and audience.get("from") is not None
        and audience.get("to") is not None
        and audience.get("male") is not None
    ):
        male = int(audience["male"])
        female = 100 - male
        lines.append(f"👥 **{audience['from']}–{audience['to']} лет** · ♂ **{male}%** / ♀ **{female}%**")

    return "\n".join(lines)


def _build_rounds_text(pack: dict[str, Any]) -> str:
    rounds = pack.get("rounds") or []
    lines: list[str] = []
    for rnd in rounds:
        r_name = (rnd.get("name") or "").strip()
        themes = [
            (t.get("name") if isinstance(t, dict) else str(t)).strip()
            for t in (rnd.get("themes") or [])
        ]
        themes = [t for t in themes if t]
        topics_str = ", ".join(themes)
        if r_name and topics_str:
            lines.append(f"**{r_name}:** {topics_str}")
        elif r_name:
            lines.append(f"**{r_name}**")
        elif topics_str:
            lines.append(topics_str)
    return _truncate("\n".join(lines), DISCORD_FIELD_VALUE_LIMIT)


def _build_author(pack: dict[str, Any], base_url: str) -> dict[str, str]:
    authors = [str(a).strip() for a in (pack.get("authors") or []) if str(a).strip()]
    paths = pack.get("authorPaths") or []
    keys = pack.get("authorKeys") or []

    if not authors:
        return {"name": "FirePacks", "url": base_url.rstrip("/")}

    shown = authors[:AUTHORS_SHOWN]
    name = ", ".join(shown)
    if len(authors) > AUTHORS_SHOWN:
        name += f" и ещё {len(authors) - AUTHORS_SHOWN}"

    author_obj: dict[str, str] = {"name": name}
    if paths and paths[0]:
        author_obj["url"] = f"{base_url.rstrip('/')}{paths[0]}"
    elif keys and keys[0]:
        author_obj["url"] = f"{base_url.rstrip('/')}/?authorKey={quote(str(keys[0]))}"

    return author_obj


def _embed_length(embed: dict[str, Any]) -> int:
    total = len(embed.get("title", "")) + len(embed.get("description", ""))
    author = embed.get("author")
    if author:
        total += len(author.get("name", ""))
    footer = embed.get("footer")
    if footer:
        total += len(footer.get("text", ""))
    for field in embed.get("fields", []):
        total += len(field.get("name", "")) + len(field.get("value", ""))
    return total


def _fit_embed(embed: dict[str, Any]) -> dict[str, Any]:
    """Подрезает поля embed до жёстких лимитов Discord (6000 всего / 1024 на поле)."""
    if embed.get("title"):
        embed["title"] = _truncate(embed["title"], DISCORD_TITLE_LIMIT)
    if embed.get("description"):
        embed["description"] = _truncate(embed["description"], DISCORD_DESCRIPTION_LIMIT)
    author = embed.get("author")
    if author and author.get("name"):
        author["name"] = _truncate(author["name"], DISCORD_AUTHOR_NAME_LIMIT)

    fields = embed.get("fields", [])
    for field in fields:
        if field.get("name"):
            field["name"] = _truncate(field["name"], DISCORD_FIELD_NAME_LIMIT)
        if field.get("value"):
            field["value"] = _truncate(field["value"], DISCORD_FIELD_VALUE_LIMIT)

    # Если суммарно всё равно больше 6000 — сначала ужимаем «Темы в раундах»,
    # потом description, не трогая блок данных и кнопки ссылок.
    excess = _embed_length(embed) - DISCORD_EMBED_TOTAL_LIMIT
    if excess > 0:
        for field in fields:
            if field.get("name") == "📋 Темы в раундах" and field.get("value"):
                cut = min(excess, max(0, len(field["value"]) - 120))
                if cut > 0:
                    field["value"] = _truncate(field["value"], len(field["value"]) - cut)
                    excess -= cut
                break

    if excess > 0 and embed.get("description"):
        embed["description"] = _truncate(
            embed["description"],
            max(0, len(embed["description"]) - excess),
        )

    return embed


def build_embed(
    pack: dict[str, Any],
    facets: dict[str, Any],
    base_url: str = "https://firepacks.net",
    has_bars_image: bool = False,
) -> dict[str, Any]:
    """Собирает полный Discord embed для пака FirePacks."""
    name = (pack.get("name") or pack.get("fileName") or f"Пакет #{pack['id']}").strip()

    desc_blocks: list[str] = []
    type_line = _build_type_line(pack, facets)
    if type_line:
        desc_blocks.append(type_line)

    summary = (pack.get("summary") or "").strip()
    if summary:
        desc_blocks.append(f"*{summary}*")

    comment = _clean_comment(pack.get("commentText"))
    if comment:
        desc_blocks.append(comment)

    repeats = _build_repeats_line(pack, facets)
    if repeats:
        desc_blocks.append(repeats)

    embed: dict[str, Any] = {
        "title": name,
        "url": pack_url(pack, base_url),
        "color": determine_color(pack, facets),
        "author": _build_author(pack, base_url),
        "fields": [],
    }

    if desc_blocks:
        embed["description"] = "\n\n".join(desc_blocks)

    thumb = logo_url(pack, base_url)
    if thumb:
        embed["thumbnail"] = {"url": thumb}

    meta_text = _build_meta_block(pack, facets)
    if meta_text:
        embed["fields"].append({
            "name": "📊 Данные пака",
            "value": meta_text,
            "inline": False,
        })

    rounds_text = _build_rounds_text(pack)
    if rounds_text:
        embed["fields"].append({
            "name": "📋 Темы в раундах",
            "value": rounds_text,
            "inline": False,
        })

    link_lines = [
        f"▶️ **[Играть]({play_url(pack, base_url)})**",
        f"📥 **[Скачать пакет]({download_url(pack, base_url)})**",
    ]
    st_url = steam_url(pack)
    if st_url:
        link_lines.append(f"🎮 **[Скачать пакет в Steam]({st_url})**")

    embed["fields"].append({
        "name": "\u200b",
        "value": "\n".join(link_lines),
        "inline": False,
    })

    if has_bars_image:
        embed["image"] = {"url": "attachment://shares.png"}

    return _fit_embed(embed)


def payload_hash(embed: dict[str, Any], bars_png: bytes | None) -> str:
    """Хэш содержимого сообщения для отслеживания обновлений (PATCH)."""
    h = hashlib.sha256()
    h.update(json.dumps(embed, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    if bars_png:
        h.update(bars_png)
    return h.hexdigest()[:16]
