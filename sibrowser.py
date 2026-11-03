import os
import re
import sys
import time
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.sibrowser.ru"
LAST_ID_FILE = "last_package_id.txt"
# Строки "автор\tназвание\tid_сообщения_в_discord" для всех паков, которые
# когда-либо отправлялись. Нужно, чтобы при редактировании пака на сайте
# (сайт присваивает новый ID) в Discord не появлялось новое сообщение —
# вместо этого редактируется уже существующее, чтобы ссылка на скачивание
# (и остальные данные) в нём стали актуальными.
SEEN_PACKS_FILE = "seen_packages.txt"
DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK_SIB")

# Цвет полоски слева в эмбеде Discord по умолчанию (если ни одна
# категория не набрала больше 50%).
DEFAULT_COLOR = 0x1A56DB

# Цвета для категорий, если их процент > 50%.
# Значения сняты пипеткой с иконок "Аниме-пак / Музпак / Игропак / Кинопак".
CATEGORY_COLORS = {
    "Аниме": 0xE91E63,       # розовый
    "Музыка": 0xB702AE,      # фиолетовый/маджента
    "Видеоигры": 0x02C6D4,   # бирюзовый
    "Кино": 0x81E093,        # зелёный
}
# Приоритет, если сразу несколько категорий > 50% (маловероятно, но на всякий случай)
CATEGORY_PRIORITY = ["Аниме", "Музыка", "Видеоигры", "Кино"]

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
}


def fetch(url: str) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.text


MAX_PAGES_SAFETY = 100  # ~500 паков; защита от бесконечного цикла при испорченном last_package_id.txt


def _get_ids_from_page(page: int) -> list[int]:
    """ID пакетов с одной страницы ленты (от новых к старым)."""
    url = BASE_URL if page == 1 else f"{BASE_URL}/?page={page}"
    html = fetch(url)
    return list(dict.fromkeys(
        int(m) for m in re.findall(r"/packages/(\d+)/direct_download", html)
    ))


def get_new_ids(last_id: int) -> list[int]:
    """Собирает все ID пакетов новее last_id, листая страницы ленты.

    На сайте всего 5 пакетов на странице, а крон гоняется несколько раз
    за ночь — если кто-то заливает больше 5 паков подряд (или просто
    активность на сайте высокая), старые паки из этой партии успевают
    уйти со страницы 1 ДО следующего запуска. Раньше скрипт смотрел
    только на главную страницу и такие паки терял навсегда. Теперь идём
    вглубь ленты, пока не наткнёмся на уже отправленный ID (или пустую
    страницу) — гарантируя, что в диапазоне (last_id, max_id] не
    останется пропусков.
    """
    new_ids: list[int] = []
    page = 1
    while page <= MAX_PAGES_SAFETY:
        ids = _get_ids_from_page(page)
        if not ids:
            break
        new_here = [i for i in ids if i > last_id]
        new_ids.extend(new_here)
        if len(new_here) < len(ids):
            # среди id этой страницы нашёлся уже виденный — дальше только старое
            break
        page += 1
    else:
        print(
            f"⚠️  Достигнут предел в {MAX_PAGES_SAFETY} страниц — "
            "часть новых паков могла быть не найдена в этом запуске.",
            file=sys.stderr,
        )
    return new_ids


def _is_rounds_heading(text: str) -> bool:
    return bool(re.search(r"тем[аы]?\s+в\s+раунд", text.lower()))


def _parse_rounds(soup: BeautifulSoup) -> list[tuple[str, str]]:
    """Парсит раунды и темы на странице конкретного пакета.

    Реальная разметка (проверено на живой странице /packages/{id}):
        <label for="round-tab-0">Название раунда</label>
        <label for="round-tab-1">Другой раунд</label>
        ...
        <div id="round-content-0">
            <details><summary>Тема 1</summary>...</details>
            <details><summary>Тема 2</summary>...</details>
        </div>
        <div id="round-content-1">...</div>

    Названия раундов лежат в <label for="round-tab-N">, а сами темы —
    в <summary> внутри <div id="round-content-N">.
    (Блок "Похожие пакеты" с чужими раундами в другом формате уже вырезан
    в parse_package до вызова этой функции.)
    """
    rounds: list[tuple[str, str]] = []

    labels = soup.select('label[for^="round-tab-"]')
    for label in labels:
        for_attr = label.get("for", "")
        idx = for_attr.rsplit("-", 1)[-1]
        round_name = label.get_text(" ", strip=True)

        content_div = soup.find("div", id=f"round-content-{idx}")
        topics: list[str] = []
        if content_div:
            for summary in content_div.find_all("summary"):
                t = summary.get_text(" ", strip=True)
                if t:
                    topics.append(t)

        rounds.append((round_name, ", ".join(topics)))

    if rounds:
        return rounds

    # Запасной вариант — компактный формат (на случай, если для какого-то
    # пакета вкладок нет, а темы выводятся одной строкой, как на главной)
    heading = None
    for h in soup.find_all(["h2", "h3", "h4"]):
        if _is_rounds_heading(h.get_text(" ", strip=True)):
            heading = h
            break
    if not heading:
        return rounds

    current_name = ""
    for node in heading.next_siblings:
        name = getattr(node, "name", None)

        if name in ("h1", "h2", "h3", "h4"):
            break

        if name == "br":
            continue

        if name == "span":
            classes = node.get("class") or []
            if "text-neutral-500" in classes:
                topics = node.get_text(" ", strip=True)
                rounds.append((current_name, topics))
                current_name = ""
            continue

        if name is None:
            text = str(node).strip()
            if text:
                current_name = text.rstrip(":").strip()

    return rounds



def _parse_category_percentages(soup: BeautifulSoup) -> dict[str, int]:
    """Парсит таблицу с процентами категорий (Видеоигры/Музыка/Кино/Мемы/
    Обществ. н./Аниме) — секция идёт после строки-разделителя 'Категории'."""
    percentages: dict[str, int] = {}

    marker = None
    for td in soup.find_all("td", attrs={"colspan": "4"}):
        if td.get_text(strip=True) == "Категории":
            marker = td.find_parent("tr")
            break
    if not marker:
        return percentages

    for row in marker.find_next_siblings("tr"):
        cells = row.find_all("td")
        if len(cells) != 2:
            continue  # это уже не категория (например, следующая секция)
        name = cells[0].get_text(strip=True)
        pct_match = re.search(r"\d+", cells[1].get_text(strip=True))
        if pct_match:
            percentages[name] = int(pct_match.group())

    return percentages


def _determine_color(category_percentages: dict[str, int]) -> int:
    for cat in CATEGORY_PRIORITY:
        if category_percentages.get(cat, 0) > 50:
            return CATEGORY_COLORS[cat]
    return DEFAULT_COLOR


def parse_package(pkg_id: int) -> dict:
    """Парсит страницу конкретного пакета."""
    url = f"{BASE_URL}/packages/{pkg_id}"
    soup = BeautifulSoup(fetch(url), "html.parser")

    # На детальной странице внутри ОСНОВНОЙ <article> вложен блок
    # "Похожие пакеты" — ещё несколько <article itemprop="itemListElement">
    # прямо внутри карточки текущего пакета. Если их не убрать, поиск по
    # всему документу (теги, раунды и т.п.) может случайно зацепить данные
    # ЧУЖОГО пакета из этого блока. Поэтому вырезаем их сразу.
    for related in soup.find_all("article", attrs={"itemprop": "itemListElement"}):
        related.decompose()

    # Название
    title_el = soup.find("h1", attrs={"itemprop": re.compile(r"\bname\b")})
    name = title_el.get_text(strip=True) if title_el else f"Пакет #{pkg_id}"

    # Автор + ссылка на его страницу (без даты — по запросу убрана)
    author, author_url = "", ""
    author_span = soup.find(attrs={"itemprop": "author"})
    if author_span:
        author_a = author_span.find("a")
        if author_a:
            name_el = author_a.find(attrs={"itemprop": "name"})
            author = name_el.get_text(strip=True) if name_el else author_a.get_text(strip=True)
            href = author_a.get("href", "")
            author_url = (BASE_URL + href) if href.startswith("/") else href

    # Теги (rel="tag", в отличие от категорий — rel="category")
    tags = [a.get_text(strip=True) for a in soup.find_all("a", rel="tag")]

    # Размер файла
    size_el = soup.find(attrs={"itemprop": "contentSize"})
    file_size = size_el.get_text(strip=True) if size_el else ""

    # Количество вопросов — первая выделенная строка таблицы распределения,
    # например "84 вопроса"
    question_count = ""
    q_cell = soup.find("td", string=re.compile(r"вопрос"))
    if q_cell:
        q_match = re.search(r"\d+", q_cell.get_text(strip=True))
        if q_match:
            question_count = q_match.group()

    # Описание — раньше лежало в <p itemprop="description">, но сайт сменил
    # вёрстку: теперь это один или несколько <p class="pt-2"> сразу после
    # таблицы категорий (itemprop="description" остался только в блоке
    # "Похожие пакеты", который уже вырезан выше через decompose()).
    desc_paragraphs = soup.select("p.pt-2")
    description = " ".join(
        p.get_text(" ", strip=True) for p in desc_paragraphs if p.get_text(strip=True)
    )
    if len(description) > 350:
        description = description[:350] + "…"

    # Темы в раундах
    rounds = _parse_rounds(soup)

    # Проценты по категориям (для выбора цвета эмбеда)
    category_percentages = _parse_category_percentages(soup)

    return {
        "id": pkg_id,
        "name": name,
        "author": author,
        "author_url": author_url,
        "tags": tags[:8],
        "description": description,
        "rounds": rounds,
        "question_count": question_count,
        "file_size": file_size,
        "category_percentages": category_percentages,
        "url": url,
        "dl_url": f"{BASE_URL}/packages/{pkg_id}/direct_download",
        "play_url": f"{BASE_URL}/packages/{pkg_id}/direct_play",
        "logo_url": f"{BASE_URL}/packages/{pkg_id}/logo.webp",
    }


def _truncate(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


# Лимиты Discord для embed. Если их превысить, Discord отвечает 400 Bad Request
# и пакет не публикуется. Названия паков на сайте иногда бывают длиннее 256
# символов (например, ID=25876), поэтому перед отправкой подрезаем все поля.
DISCORD_TITLE_LIMIT = 256
DISCORD_DESCRIPTION_LIMIT = 4096
DISCORD_AUTHOR_NAME_LIMIT = 256
DISCORD_FIELD_NAME_LIMIT = 256
DISCORD_FIELD_VALUE_LIMIT = 1024
DISCORD_EMBED_TOTAL_LIMIT = 6000


def _fit_embed(embed: dict) -> dict:
    """Подрезает поля embed до лимитов Discord, не меняя остальные данные."""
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

    # Общий лимит 6000 символов на embed. При нашей структуре до него дело
    # почти не доходит, но пусть лучше текст описания чуть укоротится, чем
    # вся публикация упадёт с 400.
    def embed_length() -> int:
        total = len(embed.get("title", "")) + len(embed.get("description", ""))
        total += len(author.get("name", "")) if author else 0
        total += len(embed.get("footer", {}).get("text", ""))
        total += sum(
            len(field.get("name", "")) + len(field.get("value", ""))
            for field in fields
        )
        return total

    excess = embed_length() - DISCORD_EMBED_TOTAL_LIMIT
    if excess > 0 and embed.get("description"):
        embed["description"] = _truncate(
            embed["description"],
            max(0, len(embed["description"]) - excess),
        )

    return embed


def _build_embed(pkg: dict) -> dict:
    desc_parts: list[str] = []
    if pkg["description"]:
        desc_parts.append(pkg["description"])
    if pkg["tags"]:
        desc_parts.append("\n🏷️ " + "  •  ".join(pkg["tags"]))

    embed: dict = {
        "title": pkg["name"],
        "url": pkg["url"],
        "color": _determine_color(pkg["category_percentages"]),
        "author": {"name": pkg["author"] or "SIBrowser"},
        "thumbnail": {"url": pkg["logo_url"]},
        "fields": [],
    }

    if pkg.get("author_url"):
        embed["author"]["url"] = pkg["author_url"]

    if desc_parts:
        embed["description"] = "\n".join(desc_parts)

    if pkg.get("question_count"):
        embed["fields"].append({
            "name": "❓ Вопросов",
            "value": pkg["question_count"],
            "inline": True,
        })
    if pkg.get("file_size"):
        embed["fields"].append({
            "name": "💾 Размер",
            "value": pkg["file_size"],
            "inline": True,
        })

    if pkg.get("rounds"):
        lines: list[str] = [
            f"**{r_name}:** {r_topics}" if r_name else r_topics
            for r_name, r_topics in pkg["rounds"]
        ]
        embed["fields"].append({
            "name": "📋 Темы в раундах",
            "value": _truncate("\n".join(lines), 1024),
            "inline": False,
        })

    # Ссылка на скачивание — без заголовка "Прямое скачивание", одна строка.
    # \u200b (zero-width space) в name прячет заголовок поля.
    # Жирный текст — максимум того, что Discord позволяет сделать "крупнее"
    # внутри embed-поля (реального изменения размера шрифта тут нет).
    embed["fields"].append({
        "name": "\u200b",
        "value": f"▶️ **[Играть]({pkg['play_url']})**\n📥 **[Скачать пакет]({pkg['dl_url']})**",
        "inline": False,
    })

    return _fit_embed(embed)


def _discord_request(method: str, url: str, **kwargs) -> requests.Response:
    """Запрос к Discord с учётом лимита 30 сообщений в минуту на webhook."""
    resp = None
    for attempt in range(5):
        resp = requests.request(method, url, timeout=15, **kwargs)
        if resp.status_code != 429:
            break
        try:
            retry_after = float(resp.json().get("retry_after", 1))
        except (ValueError, TypeError):
            retry_after = float(resp.headers.get("Retry-After", 1) or 1)
        retry_after = min(max(retry_after, 1), 60)
        print(
            f"  ⏳ Discord rate limit, жду {retry_after:.0f} с "
            f"(попытка {attempt + 1}/5)…",
            file=sys.stderr,
        )
        time.sleep(retry_after)

    if not resp.ok:
        print(
            f"  ❌ Discord ответил {resp.status_code}: {resp.text[:1000]}",
            file=sys.stderr,
        )
    resp.raise_for_status()
    return resp


def send_embed(pkg: dict) -> str:
    """Отправляет новое Discord-сообщение с эмбедом. Возвращает ID сообщения."""
    embed = _build_embed(pkg)
    resp = _discord_request(
        "POST", DISCORD_WEBHOOK, params={"wait": "true"}, json={"embeds": [embed]}
    )
    return str(resp.json()["id"])


def edit_embed(message_id: str, pkg: dict) -> None:
    """Обновляет уже существующее сообщение (в т.ч. ссылку на скачивание)."""
    embed = _build_embed(pkg)
    _discord_request(
        "PATCH",
        f"{DISCORD_WEBHOOK}/messages/{message_id}",
        json={"embeds": [embed]},
    )


def read_last_id() -> int | None:
    try:
        content = open(LAST_ID_FILE, encoding="utf-8").read().strip()
        return int(content) if content else 0
    except FileNotFoundError:
        return None


def write_last_id(pkg_id: int) -> None:
    with open(LAST_ID_FILE, "w", encoding="utf-8") as f:
        f.write(str(pkg_id))


def _pack_key(pkg: dict) -> tuple[str, str]:
    return (pkg["author"].strip().lower(), pkg["name"].strip().lower())


def read_seen_packs() -> dict[tuple[str, str], str]:
    try:
        lines = open(SEEN_PACKS_FILE, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return {}
    seen: dict[tuple[str, str], str] = {}
    for line in lines:
        parts = line.split("\t", 2)
        if len(parts) == 3:
            seen[(parts[0], parts[1])] = parts[2]
    return seen


def append_seen_pack(key: tuple[str, str], message_id: str) -> None:
    with open(SEEN_PACKS_FILE, "a", encoding="utf-8") as f:
        f.write(f"{key[0]}\t{key[1]}\t{message_id}\n")


def main() -> None:
    if not DISCORD_WEBHOOK:
        sys.exit("❌ Ошибка: переменная окружения DISCORD_WEBHOOK_SIB не задана.")

    print("Получаю список пакетов с SIBrowser…")
    last_id = read_last_id()

    if last_id is None:
        first_page_ids = _get_ids_from_page(1)
        if not first_page_ids:
            print("На главной странице пакеты не найдены.")
            return
        max_id = max(first_page_ids)
        write_last_id(max_id)
        print(f"✅ Первый запуск. Сохранён ID: {max_id}. В Discord ничего не отправлено.")
        return

    new_ids = sorted(set(get_new_ids(last_id)))

    if not new_ids:
        print(f"⏸  Новых пакетов нет. Сохранённый ID: {last_id}.")
        return

    print(f"🆕 Новых пакетов: {len(new_ids)}")
    sent_max = last_id
    stopped_early = False
    seen_packs = read_seen_packs()

    for pkg_id in new_ids:
        if stopped_early:
            # Не продвигаем last_id дальше первой ошибки — иначе более ранний
            # (упавший) пак навсегда выпадет из диапазона "id > last_id" и
            # никогда не будет отправлен повторно на следующем запуске.
            print(f"  ⏭  Откладываю ID={pkg_id} до следующего запуска (была ошибка на более раннем ID)")
            continue

        print(f"  → Парсю пакет ID={pkg_id}…")
        try:
            pkg = parse_package(pkg_id)
            key = _pack_key(pkg)
            message_id = seen_packs.get(key)
            q = pkg.get("question_count", "?")

            if message_id:
                try:
                    edit_embed(message_id, pkg)
                    print(f"     🔄 «{pkg['name']}» ({q} вопр.) — обновлена ссылка в существующем сообщении")
                except requests.exceptions.HTTPError:
                    # Старое сообщение недоступно (удалено вручную и т.п.) — публикуем заново.
                    message_id = send_embed(pkg)
                    seen_packs[key] = message_id
                    append_seen_pack(key, message_id)
                    print(f"     ✅ «{pkg['name']}» ({q} вопр.) — старое сообщение не найдено, отправлено новое")
            else:
                message_id = send_embed(pkg)
                seen_packs[key] = message_id
                append_seen_pack(key, message_id)
                print(f"     ✅ «{pkg['name']}» ({q} вопр.) отправлен в Discord")

            sent_max = pkg_id
            time.sleep(1)
        except Exception as e:
            print(f"     ❌ Ошибка для ID={pkg_id}: {e}", file=sys.stderr)
            stopped_early = True

    if sent_max > last_id:
        write_last_id(sent_max)
        print(f"✅ Готово! ID обновлён до {sent_max}.")
    if stopped_early:
        print("⚠️  Были ошибки — часть паков попробуем отправить на следующем запуске.", file=sys.stderr)


if __name__ == "__main__":
    main()
