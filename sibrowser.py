import os
import re
import sys
import time
import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.sibrowser.ru"
LAST_ID_FILE = "last_package_id.txt"
DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK_SIB")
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


def parse_package(pkg_id: int) -> dict:
    """Парсит страницу конкретного пакета."""
    url = f"{BASE_URL}/packages/{pkg_id}"
    soup = BeautifulSoup(fetch(url), "html.parser")

    # Название
    h1 = soup.find("h1")
    name = h1.get_text(strip=True) if h1 else f"Пакет #{pkg_id}"

    # Автор + дата
    author, date_str = "", ""
    for h2 in soup.find_all("h2"):
        author_a = h2.find("a", href=re.compile(r"/authors/"))
        if author_a:
            author = author_a.get_text(strip=True)
            date_str = h2.get_text(" ", strip=True).replace(author, "").strip()
            break

    # Теги
    tags = [
        a.get_text(strip=True)
        for a in soup.find_all("a", href=re.compile(r"/tags/"))
    ]

    # Описание: текст между списком тегов и секцией «Темы в раундах»
    description = ""
    tags_ul = soup.find("ul")
    if tags_ul:
        parts: list[str] = []
        for el in tags_ul.next_siblings:
            if hasattr(el, "name"):
                el_text_lower = el.get_text(strip=True).lower()
                if el.name in ("h2", "h3") and any(
                    kw in el_text_lower for kw in ("тем", "раунд", "финал")
                ):
                    break
                if el.name == "table":
                    break
                if el.name == "p":
                    text = el.get_text(strip=True)
                    if text:
                        parts.append(text)
            else:
                text = str(el).strip()
                if text:
                    parts.append(text)
        description = " ".join(parts).strip()

    if len(description) > 500:
        description = description[:500] + "…"

    return {
        "id": pkg_id,
        "name": name,
        "author": author,
        "date": date_str,
        "tags": tags[:8],
        "description": description,
        "url": url,
        "dl_url": f"{BASE_URL}/packages/{pkg_id}/direct_download",
        "logo_url": f"{BASE_URL}/packages/{pkg_id}/logo.webp",
    }


def send_embed(pkg: dict) -> None:
    """Отправляет Discord Embed для одного пакета."""
    desc_parts: list[str] = []
    if pkg["description"]:
        desc_parts.append(pkg["description"])
    if pkg["tags"]:
        desc_parts.append("\n🏷️ " + "  •  ".join(pkg["tags"]))

    embed: dict = {
        "title": pkg["name"],
        "url": pkg["url"],
        "color": DISCORD_COLOR,
        "author": {
            "name": (
                f"{pkg['author']}  —  {pkg['date']}".strip(" —")
                if pkg["author"] else "SIBrowser"
            )
        },
        "image": {"url": pkg["logo_url"]},
        "fields": [
            {
                "name": "📥 Прямое скачивание",
                "value": f"[Скачать пакет]({pkg['dl_url']})",
                "inline": False,
            }
        ],
        "footer": {"text": "SIBrowser — пакеты для Своей Игры"},
    }

    if desc_parts:
        embed["description"] = "\n".join(desc_parts)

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
            print(f"     ✅ «{pkg['name']}» отправлен в Discord")
            time.sleep(1)
        except Exception as e:
            print(f"     ❌ Ошибка для ID={pkg_id}: {e}", file=sys.stderr)

    if sent_max > last_id:
        write_last_id(sent_max)
        print(f"✅ Готово! ID обновлён до {sent_max}.")


if __name__ == "__main__":
    main()
