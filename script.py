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

# Одноразовый бэкафилл: сколько последних постов считать "новыми" в этом
# запуске независимо от сохранённого last_id (используется через
# workflow_dispatch input, см. run.yml). Пусто/не задано — обычная работа.
FORCE_REWIND_POSTS = os.environ.get("FORCE_REWIND_POSTS")


def get_vk_posts(count: int = 20) -> list[dict]:
    """Получить последние посты со стены группы VK (новые первыми)."""
    url = "https://api.vk.com/method/wall.get"
    params = {
        "owner_id": GROUP_ID,
        "count": count,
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


def get_non_pinned_posts(posts: list[dict]) -> list[dict]:
    """Убирает закреплённый пост (is_pinned) и сортирует от новых к старым."""
    non_pinned = [p for p in posts if not p.get("is_pinned")]
    non_pinned.sort(key=lambda p: p["id"], reverse=True)
    return non_pinned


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
    posts = get_non_pinned_posts(get_vk_posts())

    if not posts:
        print("Посты не найдены — завершаю работу.")
        return

    last_id = read_last_id()

    if FORCE_REWIND_POSTS:
        n = int(FORCE_REWIND_POSTS)
        forced_last_id = posts[n]["id"] if n < len(posts) else 0
        print(f"⚙️  FORCE_REWIND_POSTS={n}: считаю last_id={forced_last_id} вместо сохранённого {last_id}.")
        last_id = forced_last_id

    if last_id is None:
        # Первый запуск — сохраняем ID самого свежего поста, ничего не отправляем
        write_last_id(posts[0]["id"])
        print(f"✅ Первый запуск. Сохранён ID: {posts[0]['id']}. В Discord ничего не отправлено.")
        return

    # От старых к новым — чтобы в Discord посты появились в том же порядке,
    # в каком выходили в VK, а не в порядке "самый свежий первым".
    new_posts = sorted((p for p in posts if p["id"] > last_id), key=lambda p: p["id"])

    if not new_posts:
        print(f"⏸  Новых постов нет. Сохранённый ID={last_id}.")
        return

    print(f"🆕 Новых постов: {len(new_posts)}")
    sent_max = last_id
    for post in new_posts:
        post_id: int = post["id"]
        post_text: str = post.get("text", "")
        post_url = f"https://vk.com/wall{GROUP_ID}_{post_id}"
        photo_urls = get_photo_urls(post)
        try:
            send_to_discord(post_text, post_url, photo_urls)
            sent_max = post_id
            print(f"  ✅ ID={post_id} отправлен. Картинок: {len(photo_urls)}")
        except Exception as e:
            # Не продвигаем last_id дальше первой ошибки — иначе более ранний
            # (упавший) пост навсегда выпадет из диапазона "id > last_id".
            print(f"  ❌ Ошибка для ID={post_id}: {e}", file=sys.stderr)
            break

    if sent_max > last_id:
        write_last_id(sent_max)
        print(f"✅ Готово! ID обновлён до {sent_max}.")


if __name__ == "__main__":
    main()
