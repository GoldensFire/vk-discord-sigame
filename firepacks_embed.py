"""Сборка Discord-карточки (Components V2) для пака FirePacks.

Правила отображения:
- широкий контейнер Components V2 (Container + Section/Thumbnail + TextDisplay + MediaGallery);
- без тегов, ИИ-описания (summary), повторов, спецвопросов, языка пака, серии и числа раундов/тем;
- без средней/максимальной длительности медиафайлов и без слова «AI»;
- без пометок «18+» и «Плагиат»;
- полоски процентов прикрепляются PNG-картинкой внизу карточки (MediaGallery → attachment://shares.png);
- постоянные ссылки /pack/{id}/play и /pack/{id}/download (с весом) + «Скачать пакет в Steam» при наличии зеркала.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import quote

from firepacks_bars import MUSIC_TOPIC, is_musical, topic_info, universe_of

# Лимиты Discord Components V2
IS_COMPONENTS_V2 = 1 << 15  # 32768
DISCORD_TITLE_LIMIT = 200
DISCORD_AUTHOR_NAME_LIMIT = 200
DISCORD_ROUNDS_LIMIT = 2400
DISCORD_V2_TEXT_TOTAL_LIMIT = 3950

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

AUTHOR_ICON = "<:author:1522484049669656669>"

TOPIC_ICONS: dict[str, str] = {
    "anime": "<:ayaya:1522434151070961694>",
    "manga": "📖",
    "games": "<:game:1522429013845475488>",
    "movies": "<:kino:1522428934317150372>",
    "cartoons": "<:mult:1525527676389953546>",
    "books": "📚",
    "comics": "💬",
    "music": "<:music:1522429322672210081>",
    "sport": "<:sport:1585544911321702442>",
    "mixed": "<:solyanka:1522429084615970928>",
    "other": "<:solyanka:1522429084615970928>",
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
    return _escape_md(_truncate(cleaned, 450))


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
        else:
            parts.append(f"{icon} **{pack_name}**")

    # Предмет пака («целиком про одно»), если это не вселенная
    if not uni:
        own = float(facets.get("subjectPackShare") or 0.5)
        franchises = pack.get("franchises") or []
        top = franchises[0] if franchises else None
        if top and float(top.get("share") or 0) >= own:
            parts.append(f"🎯 **{top['name']}**")

    # Музыкальный поверх основного типа
    if is_musical(pack, facets) and primary != MUSIC_TOPIC:
        parts.append(f"{TOPIC_ICONS['music']} **Музпак**")

    # Мемность — только если публично включена на сайте
    meme = pack.get("meme")
    if facets.get("memesPublic") and isinstance(meme, dict) and meme.get("state") == "meme":
        parts.append("🤡 **Мемный**")

    # Уровень сложности (если у пака уже есть статистика SIGame)
    stats = pack.get("stats")
    if isinstance(stats, dict) and stats.get("levelName"):
        lvl_icon = LEVEL_ICONS.get(stats.get("levelKey") or "", "📊")
        parts.append(f"{lvl_icon} **{stats['levelName']}**")

    return " · ".join(parts)


def _build_meta_block(pack: dict[str, Any], facets: dict[str, Any]) -> str:
    """Строка данных пака: вопросы, расчётная длительность пака, чужие ссылки и аудитория."""
    lines: list[str] = []

    row1: list[str] = []
    q_count = pack.get("questionCount")
    if q_count:
        row1.append(f"❓ **{q_count}** вопр.")

    dur = format_pack_duration(pack.get("packDuration"))
    if dur:
        row1.append(f"⏱️ **{dur}**")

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
                row1.append(f"🔗 Вне пака: **{round(ext_share * 100)}%**{alarm}")

    if row1:
        lines.append(" · ".join(row1))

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


_MD_ESCAPE_RE = re.compile(r"([\\*_~`|])")


def _escape_md(text: str) -> str:
    """Экранирует спецсимволы Discord Markdown в авторском тексте (темах, раундах, описании)."""
    return _MD_ESCAPE_RE.sub(r"\\\1", text)


def _escape_link_text(text: str) -> str:
    return _escape_md(text).replace("[", "\\[").replace("]", "\\]")


def pack_title(pack: dict[str, Any]) -> str:
    raw = (pack.get("name") or pack.get("fileName") or f"Пакет #{pack['id']}").strip()
    return _truncate(raw, DISCORD_TITLE_LIMIT)


def _build_rounds_text(pack: dict[str, Any], limit: int = DISCORD_ROUNDS_LIMIT) -> str:
    rounds = pack.get("rounds") or []
    lines: list[str] = []
    for rnd in rounds:
        r_name = _escape_md((rnd.get("name") or "").strip())
        themes = [
            _escape_md((t.get("name") if isinstance(t, dict) else str(t)).strip())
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
    return _truncate("\n".join(lines), limit)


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


def build_message(
    pack: dict[str, Any],
    facets: dict[str, Any],
    base_url: str = "https://firepacks.net",
    has_bars_image: bool = False,
) -> dict[str, Any]:
    """Собирает широкий Discord Components V2 payload для пака FirePacks."""
    name = pack_title(pack)
    author = _build_author(pack, base_url)
    author_name = _truncate(author["name"], DISCORD_AUTHOR_NAME_LIMIT)
    author_url = author.get("url")
    if author_url:
        author_line = f"{AUTHOR_ICON} **[{_escape_link_text(author_name)}]({author_url})**"
    else:
        author_line = f"{AUTHOR_ICON} **{author_name}**"

    title_line = f"### [{_escape_link_text(name)}]({pack_url(pack, base_url)})"
    type_line = _build_type_line(pack, facets)

    header_lines = [author_line, title_line]
    if type_line:
        header_lines.append(type_line)
    header_text = "\n".join(header_lines)

    comment = _clean_comment(pack.get("commentText"))
    meta_text = _build_meta_block(pack, facets)

    size_bytes = pack.get("size")
    size_str = format_size(size_bytes)
    size_suffix = ""
    if size_str:
        size_warn = " 🔴 >150 МБ" if (size_bytes and size_bytes > SIZE_LIMIT_BYTES) else ""
        size_suffix = f" ({size_str}{size_warn})"

    link_lines = [
        f"▶️ **[Играть]({play_url(pack, base_url)})**",
        f"📥 **[Скачать пакет]({download_url(pack, base_url)})**{size_suffix}",
    ]
    st_url = steam_url(pack)
    if st_url:
        link_lines.append(f"📥 **[Скачать пакет в Steam]({st_url})**")
    links_text = "\n".join(link_lines)

    # Считаем остаток бюджета до 4000 символов под блок тем
    fixed_len = len(header_text) + len(comment) + len(meta_text) + len(links_text) + 40
    rounds_budget = max(120, min(DISCORD_ROUNDS_LIMIT, DISCORD_V2_TEXT_TOTAL_LIMIT - fixed_len))
    rounds_text = _build_rounds_text(pack, limit=rounds_budget)

    body_blocks: list[str] = []
    if comment:
        body_blocks.append(comment)
    if rounds_text:
        body_blocks.append(f"**Темы**\n{rounds_text}")
    if meta_text:
        body_blocks.append(meta_text)

    container_children: list[dict[str, Any]] = []
    thumb = logo_url(pack, base_url)
    if thumb:
        container_children.append({
            "type": 9,  # Section
            "components": [{"type": 10, "content": header_text}],
            "accessory": {
                "type": 11,  # Thumbnail
                "media": {"url": thumb},
            },
        })
    else:
        container_children.append({"type": 10, "content": header_text})

    if body_blocks:
        container_children.append({"type": 10, "content": "\n\n".join(body_blocks)})

    # Ссылки отдельным TextDisplay, чтобы никакой текст выше не мог сломать их разметку
    container_children.append({"type": 10, "content": links_text})

    if has_bars_image:
        container_children.append({
            "type": 12,  # MediaGallery
            "items": [{"media": {"url": "attachment://shares.png"}}],
        })

    return {
        "flags": IS_COMPONENTS_V2,
        "components": [
            {
                "type": 17,  # Container
                "accent_color": determine_color(pack, facets),
                "components": container_children,
            }
        ],
    }


def payload_hash(payload: dict[str, Any], bars_png: bytes | None) -> str:
    """Хэш содержимого сообщения для отслеживания обновлений (PATCH)."""
    h = hashlib.sha256()
    h.update(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    if bars_png:
        h.update(bars_png)
    return h.hexdigest()[:16]
