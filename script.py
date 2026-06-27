import os
import sys
import requests

# ============================================================
#  ⚠️  ЗАМЕНИТЕ НА РЕАЛЬНЫЙ ID ВАШЕЙ ГРУППЫ (отрицательное!)
#  Пример: если ID группы 123456789 → укажите -123456789
# ============================================================
GROUP_ID = -135725718

LAST_ID_FILE = "last_post_id.txt"
VK_API_VERSION = "5.131"

VK_TOKEN = os.environ.get("VK_TOKEN")
DISCORD_WEBHOOK = os.environ.get("DISCORD_WEBHOOK")


def get_vk_posts() -> list[dict]:
    """Получить последние посты со стены группы VK."""
    url = "https://api.vk.com/method/wall.get"
    params = {
        "owner_id": GROUP_ID,
        "count": 5,
        "filter": "owner",
        "access_token": VK_TOKEN,
        "v": VK_API_VERSION,
    }
    resp = requests.get(url, params=params, timeout=15)
    resp.raise_for_status()
    data = resp.json()

    if "error" in data:
        code = data["error"]["error_code"]
        msg = data["error"]["error_msg"]
        raise RuntimeError(f"VK API Error {code}: {msg}")

    return data["response"]["items"]


def get_latest_post(posts: list[dict]) -> dict | None:
    """Вернуть самый свежий незакреплённый пост."""
    if not posts:
        return None
    # is_pinned == 1 — закреплённый пост, пропускаем его
    if posts[0].get("is_pinned"):
        return posts[1] if len(posts) > 1 else None
    return posts[0]


def read_last_id() -> int | None:
    """
    Читает ID последнего отправленного поста из файла.
    Возвращает None, если файл не существует (первый запуск).
    """
    try:
        content = open(LAST_ID_FILE, encoding="utf-8").read().strip()
        return int(content) if content else 0
    except FileNotFoundError:
        return None


def write_last_id(post_id: int) -> None:
    """Записывает ID в файл."""
    with open(LAST_ID_FILE, "w", encoding="utf-8") as f:
        f.write(str(post_id))


def get_photo_urls(post: dict) -> list[str]:
    """
    Извлечь URL всех фотографий из вложений поста.
    Выбирает наибольший доступный размер каждой фотографии.
    """
    urls = []
    for attachment in post.get("attachments", []):
        if attachment.get("type") != "photo":
            continue
        sizes = attachment["photo"].get("sizes", [])
        if not sizes:
            continue
        # Берём размер с максимальной площадью (ширина × высота)
        best = max(sizes, key=lambda s: s.get("width", 0) * s.get("height", 0))
        urls.append(best["url"])
    return urls


def send_to_discord(text: str, post_url: str, photo_urls: list[str]) -> None:
    """Отправляет пост в Discord через Webhook."""
    # Лимит Discord — 2000 символов
    if len(text) > 1900:
        text = text[:1900] + "…"

    if not photo_urls:
        # Без картинок — старое поведение: текст + ссылка
        content = f"{text}\n\n{post_url}" if text else post_url
        resp = requests.post(
            DISCORD_WEBHOOK,
            json={"content": content},
            timeout=15,
        )
        resp.raise_for_status()
        return

    # С картинками — используем embeds.
    # Трюк Discord: несколько embeds с одинаковым полем `url`
    # автоматически группируются в галерею.
    embeds = []

    # Первый embed: текст поста + первая картинка
    embeds.append({
        "description": text or None,
        "url": post_url,
        "color": 0x4C75A3,  # фирменный синий VK
        "image": {"url": photo_urls[0]},
    })

    # Остальные картинки — отдельные embeds с тем же url (галерея, до 10 итого)
    for photo_url in photo_urls[1:9]:
        embeds.append({
            "url": post_url,
            "image": {"url": photo_url},
        })

    resp = requests.post(
        DISCORD_WEBHOOK,
        json={
            "content": post_url,
            "embeds": embeds,
        },
        timeout=15,
    )
    resp.raise_for_status()


def main() -> None:
    if not VK_TOKEN:
        sys.exit("❌ Ошибка: переменная окружения VK_TOKEN не задана.")
    if not DISCORD_WEBHOOK:
        sys.exit("❌ Ошибка: переменная окружения DISCORD_WEBHOOK не задана.")

    print(f"Проверяю стену группы {GROUP_ID}…")
    posts = get_vk_posts()
    post = get_latest_post(posts)

    if post is None:
        print("Посты не найдены — завершаю работу.")
        return

    post_id: int = post["id"]
    post_text: str = post.get("text", "")
    post_url = f"https://vk.com/wall{GROUP_ID}_{post_id}"
    photo_urls = get_photo_urls(post)

    last_id = read_last_id()

    if last_id is None:
        # Первый запуск — сохраняем ID, ничего не отправляем в Discord
        write_last_id(post_id)
        print(f"✅ Первый запуск. Сохранён ID: {post_id}. В Discord ничего не отправлено.")
        return

    if post_id > last_id:
        print(f"🆕 Новый пост ID={post_id} (предыдущий={last_id}). Отправляю в Discord…")
        send_to_discord(post_text, post_url, photo_urls)
        write_last_id(post_id)
        print(f"✅ Успешно отправлено! Картинок в посте: {len(photo_urls)}")
    else:
        print(f"⏸  Новых постов нет. Текущий ID={post_id}, сохранённый={last_id}.")


if __name__ == "__main__":
    main()
