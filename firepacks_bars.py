"""Генератор PNG-карточки полосок долей в фирменном стиле FirePacks (Вариант B).

Логика расчёта кусков и порогов повторяет web/card-shares.js и web/facets.js,
палитра взята напрямую из web/style.css (:root и .shares__part--*).
"""

from __future__ import annotations

import io
import os
from typing import Any

from PIL import Image, ImageDraw, ImageFont

# ————— константы из web/facets.js —————

SHARE_ORDER = [
    "anime",
    "manga",
    "games",
    "movies",
    "cartoons",
    "books",
    "comics",
    "other",
]

CONTENT_ORDER = ["text", "image", "audio", "video", "html"]

CONTENT_NAMES = {
    "text": "Текст",
    "image": "Картинки",
    "audio": "Звук",
    "video": "Видео",
    "html": "HTML",
}

EXTRA_TOPICS = {
    "mixed": {"name": "Солянка", "packName": "Солянка"},
    "misc": {"name": "Другое", "packName": "Другое"},
    "unknown": {"name": "Без разметки", "packName": "Без разметки"},
}

MUSIC_TOPIC = "music"
SPORT_TOPIC = "sport"

# ————— цвета из web/style.css —————

BG_COLOR = "#171a21"          # --bg-panel
BORDER_COLOR = "#272c37"      # --border
TEXT_COLOR = "#e7e9ef"        # --text
MUTED_COLOR = "#8b93a7"       # --text-muted
TRACK_COLOR = "#232834"
NEUTRAL_COLOR = "#333a49"     # --neutral
NEUTRAL_SOFT = "#7f8a9c"      # --neutral-soft
NEUTRAL_TEXT = "#4d566b"      # --neutral-text

PART_COLORS: dict[str, str] = {
    # Тематики
    "anime": "#ec1e5f",
    "manga": "#ff6b35",
    "games": "#12cfe0",
    "movies": "#3ddc6e",
    "cartoons": "#8b3ff5",
    "books": "#f0a836",
    "comics": "#3d6fff",
    "music": "#ff4fa3",
    "sport": "#3fb95a",
    "other": NEUTRAL_COLOR,
    # Виды «прочего» (shares__part--kind-*)
    "kind-sport": "#3fb95a",
    "kind-history": "#a9762f",
    "kind-science": "#3f8fd8",
    "kind-geography": "#2fa9a2",
    "kind-streamers": "#9146ff",
    "kind-bloggers": "#d0619b",
    "kind-memes": "#d8563f",
    "kind-celebrities": "#d4508a",
    "kind-tech": "#6f7fd8",
    "kind-art": "#c07ad0",
    "kind-food": "#e08b3a",
    "kind-life": NEUTRAL_SOFT,
    "kind-weapons": "#6f7548",
    # Носители (shares__part--form-*)
    "form-manga": "#ff6b35",
    "form-manhwa": "#b8608f",
    "form-manhua": "#8f5fb0",
    "form-webtoon": "#d08a5f",
    "form-ranobe": NEUTRAL_SOFT,
    "form-film": "#3ddc6e",
    "form-series": "#4f7fb8",
    "form-show": "#3fa8a0",
    # Жанры (shares__part--genre-*)
    "genre-isekai": "#d8563f",
    "genre-mecha": "#3f8fd8",
    "genre-mahou": "#57b25b",
    "genre-sport": "#3fa95a",
    "genre-detective": "#c9a13a",
    "genre-horror": "#b0405f",
    "genre-shounen": "#9b62d0",
    "genre-magic": "#3fb5b0",
    "genre-scifi": "#e0873a",
    "genre-romance": "#d0619b",
    "genre-comedy": "#6f7fd8",
    "genre-slice": "#8fa83f",
    "genre-drama": "#5f6fb8",
    "genre-classic": "#a9762f",
    "genre-mmo": "#d8563f",
    "genre-esports": "#3f8fd8",
    "genre-shooter": "#57b25b",
    "genre-rpg": "#c9a13a",
    "genre-strategy": "#9b62d0",
    "genre-survival": "#3fb5b0",
    "genre-fighting": "#e0873a",
    "genre-racing": "#d0619b",
    "genre-platformer": "#6f7fd8",
    "genre-quest": "#8fa83f",
    "genre-simulator": "#a9762f",
    "genre-tabletop": "#4f9fa8",
    "genre-mobile": NEUTRAL_SOFT,
    "genre-retro": "#c07ad0",
    "genre-indie": "#3fa95a",
    "genre-superhero": "#d8563f",
    "genre-fantasy": "#9b62d0",
    "genre-action": "#3f8fd8",
    "genre-soviet": "#57b25b",
    "genre-documentary": "#3fb5b0",
    "genre-disney": "#3f8fd8",
    "genre-adult": "#c9a13a",
    "genre-fairy": "#9b62d0",
    "genre-adventure": "#3fb5b0",
    "genre-kids": "#e0873a",
    "genre-poetry": "#9c5fa0",
    "genre-children": "#57b25b",
    "genre-nonfiction": "#d8563f",
    "genre-modern": "#3f8fd8",
    "genre-european": "#3f8fd8",
    "genre-webcomics": "#57b25b",
    "genre-football": "#3fa95a",
    "genre-hockey": "#d8563f",
    "genre-basketball": "#3f8fd8",
    "genre-tennis": "#57b25b",
    "genre-volleyball": "#c9a13a",
    "genre-martial": "#9b62d0",
    "genre-motorsport": "#3fb5b0",
    "genre-athletics": "#e0873a",
    "genre-winter": "#d0619b",
    "genre-olympics": "#6f7fd8",
    "genre-chess": NEUTRAL_SOFT,
    "genre-anisong": "#d8563f",
    "genre-gaming": "#3f8fd8",
    "genre-soundtrack": "#c9a13a",
    "genre-kpop": "#9b62d0",
    "genre-rap": "#a9762f",
    "genre-metal": NEUTRAL_SOFT,
    "genre-punk": "#3fb5b0",
    "genre-rock": "#e0873a",
    "genre-electronic": "#d0619b",
    "genre-rnb": "#8fa83f",
    "genre-country": "#4f9fa8",
    "genre-jazz": "#d07a5f",
    "genre-classical": "#b0405f",
    "genre-chanson": "#c07ad0",
    "genre-folk": "#d8ad3a",
    "genre-pop": "#5f6fb8",
    "genre-rest": NEUTRAL_COLOR,
    # Десятилетия (shares__part--decade-*)
    "decade-1950": "#3d5a80",
    "decade-1960": "#3f7fa8",
    "decade-1970": "#3fa8a0",
    "decade-1980": "#57b25b",
    "decade-1990": "#a8bd44",
    "decade-2000": "#d8ad3a",
    "decade-2010": "#e0873a",
    "decade-2020": "#d8563f",
    "decade-2030": "#c0405f",
    # Происхождение (shares__part--origin-*)
    "origin-ru": "#d8563f",
    "origin-su": "#b03a52",
    "origin-by": "#e0873a",
    "origin-kz": "#d8ad3a",
    "origin-ua": "#8fa83f",
    "origin-foreign": "#3f8fd8",
    # Состав вопросов (shares__part--text/image/audio/video/html)
    "text": NEUTRAL_TEXT,
    "image": "#7d6cc4",
    "audio": "#34b8c4",
    "video": "#c9648c",
    "html": "#b0894a",
}


# ————— правила расчёта полосок (1-в-1 с web/facets.js и web/card-shares.js) —————

def _capitalize(text: str) -> str:
    return text[0].upper() + text[1:] if text else text


def topic_info(key: str, facets: dict[str, Any]) -> dict[str, str]:
    topic_names = facets.get("topicNames") or {}
    if key in topic_names:
        return topic_names[key]
    if key in EXTRA_TOPICS:
        return EXTRA_TOPICS[key]
    return {"name": key, "packName": key}


def universe_of(pack: dict[str, Any], facets: dict[str, Any]) -> dict[str, Any] | None:
    share = float(facets.get("universePackShare") or 0.9)
    top = next(
        (item for item in (pack.get("franchises") or []) if item.get("kind") == "work"),
        None,
    )
    if not top or float(top.get("share") or 0) < share:
        return None
    primary = pack.get("primaryTopic")
    if not primary or primary in ("mixed", "other"):
        return None
    if float(pack.get("primaryShare") or 0) >= share:
        return top
    return None


def is_musical(pack: dict[str, Any], facets: dict[str, Any]) -> bool:
    if not pack.get("primaryTopic"):
        return False
    threshold = float(facets.get("musicThreshold") or 0.6)
    shares = pack.get("topicShares") or {}
    return float(shares.get(MUSIC_TOPIC) or 0) >= threshold


def _topic_allows(pack: dict[str, Any], topics: list[str] | None, facets: dict[str, Any]) -> bool:
    return pack.get("primaryTopic") in (topics or []) or is_musical(pack, facets)


def _kind_name(key: str, facets: dict[str, Any]) -> str:
    names = facets.get("otherKindNames") or {}
    return _capitalize(str(names.get(key) or key))


def _other_parts(pack: dict[str, Any], facets: dict[str, Any]) -> list[dict[str, Any]]:
    shares = pack.get("topicShares") or {}
    value = float(shares.get("other") or 0)
    plain = {"key": "other", "name": topic_info("other", facets)["name"], "value": value}

    primary = pack.get("primaryTopic")
    if primary == MUSIC_TOPIC:
        return [{"key": MUSIC_TOPIC, "name": topic_info(MUSIC_TOPIC, facets)["name"], "value": value}]
    if primary == SPORT_TOPIC:
        return [{"key": f"kind-{SPORT_TOPIC}", "name": topic_info(SPORT_TOPIC, facets)["name"], "value": value}]

    kinds = [k for k in (pack.get("otherKinds") or []) if float(k.get("share") or 0) > 0]
    if not kinds or value <= 0:
        return [plain]

    top = kinds[0]
    franchises = pack.get("franchises") or []
    subject = franchises[0] if franchises else None
    top_share = float(top["share"])
    fits = (
        subject is not None
        and float(subject.get("share") or 0) >= top_share * 0.8
        and float(subject.get("share") or 0) <= top_share * 1.25
    )

    named: list[dict[str, Any]] = []
    for idx, kind in enumerate(kinds):
        k_key = str(kind["key"])
        k_val = min(float(kind["share"]), value)
        name = str(subject["name"]) if (idx == 0 and fits and subject) else _kind_name(k_key, facets)
        named.append({"key": f"kind-{k_key}", "name": name, "value": k_val})

    rest = value - sum(p["value"] for p in named)
    if rest > 0.005:
        named.append({**plain, "value": rest})
    return named


def _form_parts(pack: dict[str, Any], facets: dict[str, Any], key: str) -> list[dict[str, Any]] | None:
    if key != pack.get("formTopic"):
        return None
    forms = pack.get("forms") or []
    form_names = (facets.get("formNames") or {}).get(pack.get("formTopic") or {}, {}).get("list") or {}
    value = float((pack.get("topicShares") or {}).get(key) or 0)
    if not forms or not form_names or value <= 0:
        return None
    min_cov = float(facets.get("formCoverage") or 1.0)
    if float(pack.get("formCoverage") or 0) < min_cov:
        return None
    return [
        {
            "key": f"form-{form['key']}",
            "name": str(form_names.get(form["key"]) or form["key"]),
            "value": value * float(form.get("share") or 0),
        }
        for form in forms
    ]


def _decade_name(decade: int, facets: dict[str, Any]) -> str:
    min_dec = int(facets.get("decadeMin") or 1950)
    return f"до {min_dec}-х" if decade <= min_dec else f"{decade}-е"


def compute_share_rows(pack: dict[str, Any], facets: dict[str, Any]) -> list[dict[str, Any]]:
    """Возвращает список полосок (до 5 штук) в том же порядке, что и на сайте FirePacks."""
    rows: list[dict[str, Any]] = []
    shares = pack.get("topicShares") or {}
    content = pack.get("contentStat") or {}
    is_uni = universe_of(pack, facets) is not None

    # 1. Тематики
    topic_parts: list[dict[str, Any]] = []
    for key in SHARE_ORDER:
        if key == "other":
            topic_parts.extend(_other_parts(pack, facets))
        else:
            fp = _form_parts(pack, facets, key)
            if fp is not None:
                topic_parts.extend(fp)
            else:
                topic_parts.append({
                    "key": key,
                    "name": topic_info(key, facets)["name"],
                    "value": float(shares.get(key) or 0),
                })
    if sum(p["value"] for p in topic_parts) > 0:
        rows.append({"caption": "Тематики", "parts": topic_parts, "least": 0.5})

    # 2. Жанры
    genre_topic = pack.get("genreTopic")
    genre_group = (facets.get("genreNames") or {}).get(genre_topic or "")
    genre_list = (genre_group or {}).get("list") or {}
    genres = [g for g in (pack.get("genres") or []) if g.get("key") in genre_list]
    if genre_topic and genre_list and genres and not is_uni:
        g_parts = [
            {
                "key": f"genre-{g['key']}",
                "name": _capitalize(str(genre_list[g["key"]])),
                "value": float(g.get("share") or 0),
            }
            for g in genres
        ]
        named_sum = sum(p["value"] for p in g_parts)
        if named_sum < 1.0 - 1e-6:
            g_parts.append({
                "key": "genre-rest",
                "name": "Остальное вперемешку",
                "value": 1.0 - named_sum,
            })
        if sum(p["value"] for p in g_parts) > 0:
            rows.append({"caption": "Из чего состоит пак?", "parts": g_parts, "least": 0.5})

    # 3. Десятилетия
    decades = pack.get("decades") or []
    if (
        decades
        and not is_uni
        and _topic_allows(pack, facets.get("decadeTopics"), facets)
        and float(pack.get("decadeCoverage") or 0) >= float(facets.get("decadeCoverage") or 1.0)
    ):
        d_parts = [
            {
                "key": f"decade-{d['key']}",
                "name": _decade_name(int(d["key"]), facets),
                "value": float(d.get("share") or 0),
            }
            for d in decades
        ]
        if sum(p["value"] for p in d_parts) > 0:
            rows.append({"caption": "Когда это вышло?", "parts": d_parts, "least": 0.5})

    # 4. Происхождение
    origins = pack.get("origins") or []
    if (
        origins
        and _topic_allows(pack, facets.get("originTopics"), facets)
        and float(pack.get("originCoverage") or 0) >= float(facets.get("originCoverage") or 1.0)
    ):
        origin_names = facets.get("originNames") or {}
        o_parts = [
            {
                "key": f"origin-{o['key']}",
                "name": str(origin_names.get(o["key"]) or o["key"]),
                "value": float(o.get("share") or 0),
            }
            for o in origins
        ]
        least_origin = float(facets.get("originShare") or 0.1) * 100.0
        if sum(p["value"] for p in o_parts) > 0:
            rows.append({"caption": "Откуда это всё?", "parts": o_parts, "least": least_origin})

    # 5. Состав вопросов
    c_parts = [
        {"key": key, "name": CONTENT_NAMES[key], "value": float(content.get(key) or 0)}
        for key in CONTENT_ORDER
    ]
    if sum(p["value"] for p in c_parts) > 0:
        rows.append({"caption": "Состав вопросов", "parts": c_parts, "least": 0.5})

    return rows


# ————— рендер PNG (2× HiDPI, скруглённые полоски и легенда) —————

_FONT_REGULAR_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
]

_FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    c = color.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _text_width(draw: ImageDraw.ImageDraw, text: str, font: Any) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    return int(bbox[2] - bbox[0])


def _draw_rounded_bar(
    img: Image.Image,
    x: int,
    y: int,
    width: int,
    height: int,
    segments: list[tuple[str, float]],
) -> None:
    """Рисует горизонтальную скруглённую полоску со сглаженной маской."""
    scale = 2
    bw, bh = width * scale, height * scale
    radius = bh // 2

    bar_layer = Image.new("RGBA", (bw, bh), (*_hex_to_rgb(TRACK_COLOR), 255))
    bdraw = ImageDraw.Draw(bar_layer)

    total = sum(v for _, v in segments if v > 0)
    if total > 0:
        positive = [(color, val) for color, val in segments if val > 0]
        # Вычисляем ширины в пикселях, гарантируя минимум 3px (1.5px в финале)
        # для видимых кусков <1%, чтобы тонкие полоски не исчезали.
        min_px = 4
        raw_widths = [max(min_px, int(round((val / total) * bw))) for _, val in positive]
        diff = bw - sum(raw_widths)
        if diff != 0 and raw_widths:
            # Корректируем самый крупный сегмент, чтобы сумма точно совпала с шириной полоски
            largest_idx = max(range(len(raw_widths)), key=lambda i: raw_widths[i])
            raw_widths[largest_idx] = max(min_px, raw_widths[largest_idx] + diff)

        cursor = 0
        for idx, ((color, _), seg_w) in enumerate(zip(positive, raw_widths)):
            end_x = bw if idx == len(positive) - 1 else min(bw, cursor + seg_w)
            if end_x > cursor:
                bdraw.rectangle([cursor, 0, end_x, bh], fill=(*_hex_to_rgb(color), 255))
            cursor = end_x

    mask = Image.new("L", (bw, bh), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([0, 0, bw - 1, bh - 1], radius=radius, fill=255)
    bar_layer.putalpha(mask)

    resized = bar_layer.resize((width, height), Image.Resampling.LANCZOS)
    img.paste(resized, (x, y), resized)


def render_shares_png(pack: dict[str, Any], facets: dict[str, Any]) -> bytes | None:
    """Генерирует PNG-изображение полосок долей. Возвращает bytes или None."""
    rows = compute_share_rows(pack, facets)
    if not rows:
        return None

    # 2× разрешение: на десктопе и мобильном Discord выглядит идеально чётко.
    width = 1040
    pad_x = 28
    pad_y = 22
    inner_w = width - pad_x * 2
    bar_h = 20
    dot_size = 13
    dot_gap = 9
    item_gap_x = 22
    line_h = 30
    caption_h = 34
    bar_to_legend = 14
    row_gap = 24

    font_caption = _load_font(_FONT_BOLD_CANDIDATES, 20)
    font_pct = _load_font(_FONT_BOLD_CANDIDATES, 21)
    font_label = _load_font(_FONT_REGULAR_CANDIDATES, 21)

    dummy = Image.new("RGB", (10, 10))
    ddraw = ImageDraw.Draw(dummy)

    # Предварительно раскладываем строки легенды, чтобы точно посчитать высоту
    layout_rows: list[dict[str, Any]] = []
    total_h = pad_y * 2

    for row_idx, row in enumerate(rows):
        parts = [p for p in row["parts"] if p["value"] > 0]
        total_val = sum(p["value"] for p in parts)
        if total_val <= 0:
            continue

        least = float(row.get("least", 0.5))
        legend_items: list[dict[str, Any]] = []
        for p in parts:
            pct = (p["value"] / total_val) * 100.0
            if pct >= least:
                pct_text = f"{round(pct)}%"
                name_text = str(p["name"])
                pct_w = _text_width(ddraw, pct_text + " ", font_pct)
                name_w = _text_width(ddraw, name_text, font_label)
                item_w = dot_size + dot_gap + pct_w + name_w
                legend_items.append({
                    "color": PART_COLORS.get(p["key"], NEUTRAL_SOFT),
                    "pct_text": pct_text,
                    "name_text": name_text,
                    "pct_w": pct_w,
                    "width": item_w,
                })

        # Перенос элементов легенды по строкам
        lines: list[list[dict[str, Any]]] = []
        cur_line: list[dict[str, Any]] = []
        cur_w = 0
        for item in legend_items:
            needed = item["width"] if not cur_line else item_gap_x + item["width"]
            if cur_line and cur_w + needed > inner_w:
                lines.append(cur_line)
                cur_line = [item]
                cur_w = item["width"]
            else:
                cur_line.append(item)
                cur_w += needed
        if cur_line:
            lines.append(cur_line)

        segments = [(PART_COLORS.get(p["key"], NEUTRAL_SOFT), p["value"]) for p in parts]

        row_h = caption_h + bar_h + (bar_to_legend + len(lines) * line_h if lines else 0)
        if layout_rows:
            total_h += row_gap
        total_h += row_h
        layout_rows.append({
            "caption": row.get("caption", ""),
            "segments": segments,
            "lines": lines,
        })

    if not layout_rows:
        return None

    img = Image.new("RGBA", (width, total_h), (*_hex_to_rgb(BG_COLOR), 255))
    draw = ImageDraw.Draw(img)

    # Аккуратная тонкая рамка карточки FirePacks
    draw.rounded_rectangle(
        [1, 1, width - 2, total_h - 2],
        radius=16,
        fill=(*_hex_to_rgb(BG_COLOR), 255),
        outline=(*_hex_to_rgb(BORDER_COLOR), 255),
        width=2,
    )

    y = pad_y
    for r_idx, r in enumerate(layout_rows):
        if r_idx > 0:
            # Тонкий разделитель между полосками
            sep_y = y - row_gap // 2
            draw.line([(pad_x, sep_y), (width - pad_x, sep_y)], fill=(*_hex_to_rgb("#222733"), 255), width=1)

        # Заголовок полоски
        if r["caption"]:
            draw.text((pad_x, y), r["caption"], font=font_caption, fill=(*_hex_to_rgb(MUTED_COLOR), 255))
        y += caption_h

        # Сама цветная полоска
        _draw_rounded_bar(img, pad_x, y, inner_w, bar_h, r["segments"])
        y += bar_h

        # Легенда с цветными точками
        if r["lines"]:
            y += bar_to_legend
            for line in r["lines"]:
                x = pad_x
                for item in line:
                    dot_y = y + (line_h - dot_size) // 2 + 1
                    draw.ellipse(
                        [x, dot_y, x + dot_size, dot_y + dot_size],
                        fill=(*_hex_to_rgb(item["color"]), 255),
                    )
                    tx = x + dot_size + dot_gap
                    draw.text((tx, y), item["pct_text"], font=font_pct, fill=(*_hex_to_rgb(TEXT_COLOR), 255))
                    draw.text(
                        (tx + item["pct_w"], y),
                        item["name_text"],
                        font=font_label,
                        fill=(*_hex_to_rgb("#c7ccd8"), 255),
                    )
                    x += item["width"] + item_gap_x
                y += line_h

        y += row_gap

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()
