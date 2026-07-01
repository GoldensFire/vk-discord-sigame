import os
import re
import sys
import time
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.sibrowser.ru"
LAST_ID_FILE = "last_package_id.txt"
DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK_SIB")

# Цвет полоски слева в эмбеде Discord (десятичное значение HEX-цвета).
# Поменять цвет — просто подставь свой HEX без "#" и с префиксом 0x.
# Примеры: красный 0xE53935, зелёный 0x43A047, фиолетовый 0x8E44AD,
# золотой 0xF1C40F, чёрный 0x000000.
DISCORD_COLOR = 0x1A56DB

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
}


def fetch(url: str) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    return resp.text


def get_ids_from_main_page() -> list[int]:
    """Возвращает все ID пакетов с главной страницы (от новых к старым)."""
    html = fetch(BASE_URL)
    return list(dict.fromkeys(
        int(m) for m in re.findall(r"/packages/(\d+)/direct_download", html)
    ))


def _is_rounds_heading(text: str) -> bool:
    return bool(re.search(r"тем[аы]?\s+в\s+раунд", text.lower()))


def _extract_round_from_text(label_el, full_text: str) -> tuple[str, str]:
    """Разбивает элемент вида '<b>Название:</b> темы...' на (название, темы)."""
    bold_el = label_el.find(["b", "strong"]) if hasattr(label_el, "find") else None
    if bold_el:
        r_name = bold_el.get_text(strip=True).rstrip(":")
        r_topics = full_text[len(r_name):].lstrip(": ").strip()
        return r_name, r_topics
    return "", full_text


def _parse_rounds_section(heading) -> list[tuple[str, str]]:
    """Идёт по соседним элементам после заголовка 'Темы в раундах'
    и вытаскивает пары (название раунда, темы) из p / table / ul / div."""
    rounds: list[tuple[str, str]] = []

    for el in heading.next_siblings:
        if not hasattr(el, "name") or el.name is None:
            continue
        if el.name in ("h1", "h2", "h3"):
            break

        if el.name == "table":
            for row in el.find_all("tr"):
                cells = row.find_all(["td", "th"])
                if cells:
                    r_name = cells[0].get_text(strip=True).rstrip(":")
                    r_topics = (
                        cells[1].get_text(", ", strip=True) if len(cells) > 1 else ""
                    )
                    if r_name:
                        rounds.append((r_name, r_topics))

        elif el.name == "p":
            el_text = el.get_text(" ", strip=True)
            if el_text:
                rounds.append(_extract_round_from_text(el, el_text))

        elif el.name in ("ul", "ol"):
            for li in el.find_all("li"):
                li_text = li.get_text(" ", strip=True)
                if li_text:
                    rounds.append(_extract_round_from_text(li, li_text))

        elif el.name == "div":
            # Раунды иногда лежат в div-обёртках с параграфами внутри
            children = el.find_all(["p", "li"], recursive=True)
            if children:
                for child in children:
                    child_text = child.get_text(" ", strip=True)
                    if child_text:
                        rounds.append(_extract_round_from_text(child, child_text))
            else:
                div_text = el.get_text(" ", strip=True)
                if div_text:
                    rounds.append(_extract_round_from_text(el, div_text))

    return rounds


def parse_package(pkg_id: int) -> dict:
    """Парсит страницу конкретного пакета."""
    url = f"{BASE_URL}/packages/{pkg_id}"
    soup = BeautifulSoup(fetch(url), "html.parser")
    page_text = soup.get_text(" ", strip=True)

    # Название
    h1 = soup.find("h1")
    name = h1.get_text(strip=True) if h1 else f"Пакет #{pkg_id}"

    # Автор + дата + URL автора (для кликабельного имени в Discord)
    author, date_str, author_url = "", "", ""
    for h2 in soup.find_all("h2"):
        author_a = h2.find("a", href=re.compile(r"/authors/"))
        if author_a:
            author = author_a.get_text(strip=True)
            href = author_a.get("href", "")
            author_url = (BASE_URL + href) if href.startswith("/") else href
            date_str = h2.get_text(" ", strip=True).replace(author, "").strip()
            break

    # Теги
    tags = [
        a.get_text(strip=True)
        for a in soup.find_all("a", href=re.compile(r"/tags/"))
    ]

    # Количество вопросов (из боковой панели — «635 вопросов»)
    question_count = ""
    q_match = re.search(r"(\d[\d\xa0\u202f\s]*)\s*вопросов", page_text)
    if q_match:
        question_count = re.sub(r"[\s\xa0\u202f]+", "", q_match.group(1))

    # Размер файла из строки вида «Название.siq (307,9 МБ)»
    file_size = ""
    size_match = re.search(r"\.siq\s*\(([^)]+)\)", page_text)
    if size_match:
        file_size = size_match.group(1).strip()

    # Описание — параграфы сразу после первого <ul> (тегов), до любого заголовка
    description = ""
    tags_ul = soup.find("ul")
    if tags_ul:
        desc_parts: list[str] = []
        for el in tags_ul.next_siblings:
            if not hasattr(el, "name") or el.name is None:
                continue
            if el.name in ("h1", "h2", "h3"):
                break
            if el.name == "p":
                t = el.get_text(" ", strip=True)
                if t:
                    desc_parts.append(t)
        description = " ".join(desc_parts).strip()

    if len(description) > 350:
        description = description[:350] + "…"

    # Темы в раундах — ищем заголовок по всему документу (надёжнее, чем
    # рассчитывать на конкретную позицию относительно <ul> с тегами)
    rounds: list[tuple[str, str]] = []
    rounds_heading = None
    for tag in soup.find_all(["h2", "h3"]):
        if _is_rounds_heading(tag.get_text(" ", strip=True)):
            rounds_heading = tag
            break

    if rounds_heading:
        rounds = _parse_rounds_section(rounds_heading)

    return {
        "id": pkg_id,
        "name": name,
        "author": author,
        "author_url": author_url,
        "date": date_str,
        "tags": tags[:8],
        "description": description,
        "rounds": rounds,
        "question_count": question_count,
        "file_size": file_size,
        "url": url,
        "dl_url": f"{BASE_URL}/packages/{pkg_id}/direct_download",
        "logo_url": f"{BASE_URL}/packages/{pkg_id}/logo.webp",
    }


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def send_embed(pkg: dict) -> None:
    """Отправляет Discord Embed для одного пакета."""
    desc_parts: list[str] = []
    if pkg["description"]:
        desc_parts.append(pkg["description"])
    if pkg["tags"]:
        desc_parts.append("\n🏷️ " + "  •  ".join(pkg["tags"]))

    author_name = (
        f"{pkg['author']}  —  {pkg['date']}".strip(" —")
        if pkg["author"]
        else "SIBrowser"
    )

    embed: dict = {
        "title": pkg["name"],
        "url": pkg["url"],
        "color": DISCORD_COLOR,
        "author": {"name": author_name},
        # thumbnail вместо image — картинка станет маленькой, в углу эмбеда
        "thumbnail": {"url": pkg["logo_url"]},
        "fields": [],
        "footer": {"text": "SIBrowser — пакеты для Своей Игры"},
    }

    # Кликабельное имя автора → его страница на SIBrowser
    if pkg.get("author_url"):
        embed["author"]["url"] = pkg["author_url"]

    if desc_parts:
        embed["description"] = "\n".join(desc_parts)

    # Количество вопросов + размер (inline, в одну строку)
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

    # Темы в раундах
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

    # Поле "Прямое скачивание" убрано по запросу.
    # Ссылка на скачивание пакета всё ещё доступна через pkg["dl_url"],
    # если понадобится вернуть — см. закомментированный блок ниже.
    #
    # embed["fields"].append({
    #     "name": "📥 Прямое скачивание",
    #     "value": f"[Скачать пакет]({pkg['dl_url']})",
    #     "inline": False,
    # })

    resp = requests.post(DISCORD_WEBHOOK, json={"embeds": [embed]}, timeout=15)
    resp.raise_for_status()


def read_last_id() -> int | None:
    try:
        content = open(LAST_ID_FILE, encoding="utf-8").read().strip()
        return int(content) if content else 0
    except FileNotFoundError:
        return None


def write_last_id(pkg_id: int) -> None:
    with open(LAST_ID_FILE, "w", encoding="utf-8") as f:
        f.write(str(pkg_id))


def main() -> None:
    if not DISCORD_WEBHOOK:
        sys.exit("❌ Ошибка: переменная окружения DISCORD_WEBHOOK_SIB не задана.")

    print("Получаю список пакетов с SIBrowser…")
    all_ids = get_ids_from_main_page()

    if not all_ids:
        print("На главной странице пакеты не найдены.")
        return

    max_id = max(all_ids)
    last_id = read_last_id()

    if last_id is None:
        write_last_id(max_id)
        print(f"✅ Первый запуск. Сохранён ID: {max_id}. В Discord ничего не отправлено.")
        return

    new_ids = sorted(i for i in all_ids if i > last_id)

    if not new_ids:
        print(f"⏸  Новых пакетов нет. Максимальный ID: {max_id}, сохранённый: {last_id}.")
        return

    print(f"🆕 Новых пакетов: {len(new_ids)}")
    sent_max = last_id

    for pkg_id in new_ids:
        print(f"  → Парсю пакет ID={pkg_id}…")
        try:
            pkg = parse_package(pkg_id)
            send_embed(pkg)
            sent_max = max(sent_max, pkg_id)
            q = pkg.get("question_count", "?")
            print(f"     ✅ «{pkg['name']}» ({q} вопр.) отправлен в Discord")
            time.sleep(1)
        except Exception as e:
            print(f"     ❌ Ошибка для ID={pkg_id}: {e}", file=sys.stderr)

    if sent_max > last_id:
        write_last_id(sent_max)
        print(f"✅ Готово! ID обновлён до {sent_max}.")


if __name__ == "__main__":
    main()
