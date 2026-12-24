"""Публикация новых паков FirePacks в Discord.

Читает публичный API firepacks.net (/api/facets и /api/packages),
рендерит полоски долей в PNG (firepacks_bars.py), собирает Discord embed
(firepacks_embed.py) и отправляет/обновляет сообщения через webhook.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import requests

from firepacks_bars import render_shares_png
from firepacks_embed import build_message, pack_title, pack_url, payload_hash
from firepacks_screenshot import SiteScreenshotter

BASE_URL = os.environ.get("FIREPACKS_BASE_URL", "https://firepacks.net").rstrip("/")
STATE_FILE = os.environ.get("FIREPACKS_STATE_FILE", "firepacks_state.json")

PAGE_SIZE = 24
MAX_PAGES_SAFETY = 25          # до 600 паков за запуск
LOOKBACK_HOURS = int(os.environ.get("FIREPACKS_LOOKBACK_HOURS", "48"))
UNMARKED_GRACE_HOURS = int(os.environ.get("FIREPACKS_GRACE_HOURS", "6"))
MAX_SENT_STORED = 2000

HEADERS = {
    "User-Agent": "FirePacksDiscordBot/1.0 (+https://firepacks.net)",
    "Accept": "application/json",
    "Accept-Language": "ru-RU,ru;q=0.9",
}


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _active_webhook() -> str:
    if _env_bool("USE_TEST_WEBHOOK"):
        wh = os.environ.get("DISCORD_WEBHOOK_TEST", "").strip()
        if not wh:
            sys.exit("❌ Ошибка: USE_TEST_WEBHOOK=1, но DISCORD_WEBHOOK_TEST не задан.")
        return wh
    return os.environ.get("DISCORD_WEBHOOK_FIREPACKS", "").strip()


def _api_get(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{BASE_URL}{path}"
    resp = requests.get(url, params=params, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    return resp.json()


def fetch_facets() -> dict[str, Any]:
    return _api_get("/api/facets")


def fetch_package_by_id(pack_id: int) -> dict[str, Any] | None:
    url = f"{BASE_URL}/api/package"
    resp = requests.get(url, params={"id": pack_id}, headers=HEADERS, timeout=25)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    data = resp.json()
    return data.get("package")


def fetch_packages_page(page: int, page_size: int = PAGE_SIZE) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "sort": "added",
        "dir": "desc",
        "page": page,
        "pageSize": page_size,
        "unrated": "1",
        "totalOnly": "1",
    }
    # По умолчанию 18+ и плагиат не фильтруются (можно включить через env при желании).
    if _env_bool("FIREPACKS_HIDE_ADULT", False):
        params["hideAdult"] = "1"
    if _env_bool("FIREPACKS_HIDE_PLAGIARISM", False):
        params["hidePlagiarism"] = "1"

    data = _api_get("/api/packages", params=params)
    return list(data.get("packages") or [])


def is_eligible_pack(pack: dict[str, Any]) -> bool:
    """Steam-only паки (без прямой ссылки .siq из ВК) не публикуем."""
    if not pack:
        return False
    if pack.get("steamOnly"):
        return False
    steam = pack.get("steam")
    if isinstance(steam, dict) and steam.get("only"):
        return False
    if not (pack.get("url") or "").strip():
        return False
    return True


def is_waiting_for_marking(pack: dict[str, Any], now_ms: int) -> bool:
    """Если пак ещё не размечен моделью и ему меньше UNMARKED_GRACE_HOURS — ждём."""
    if UNMARKED_GRACE_HOURS <= 0:
        return False
    if pack.get("primaryTopic"):
        return False
    vk_ts = int(pack.get("vkTs") or 0)
    if vk_ts <= 0:
        return False
    age_ms = now_ms - vk_ts
    return 0 <= age_ms < UNMARKED_GRACE_HOURS * 3600 * 1000


def load_state(path: str) -> dict[str, Any] | None:
    p = Path(path)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def save_state(path: str, state: dict[str, Any]) -> None:
    # Ограничиваем словарь sent последними MAX_SENT_STORED записями по vk_ts
    sent: dict[str, Any] = state.get("sent") or {}
    if len(sent) > MAX_SENT_STORED:
        ordered = sorted(
            sent.items(),
            key=lambda kv: int(kv[1].get("vk_ts") or 0),
            reverse=True,
        )[:MAX_SENT_STORED]
        state["sent"] = dict(ordered)

    Path(path).write_text(
        json.dumps(state, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _discord_request(method: str, url: str, **kwargs: Any) -> requests.Response:
    """Запрос к Discord Webhook API с обработкой 429 rate limit."""
    resp = None
    for attempt in range(5):
        resp = requests.request(method, url, timeout=25, **kwargs)
        if resp.status_code != 429:
            break
        try:
            retry_after = float(resp.json().get("retry_after", 1))
        except (ValueError, TypeError):
            retry_after = float(resp.headers.get("Retry-After", 1) or 1)
        retry_after = min(max(retry_after, 1.0), 60.0)
        print(
            f"  ⏳ Discord rate limit, жду {retry_after:.0f} с (попытка {attempt + 1}/5)…",
            file=sys.stderr,
        )
        time.sleep(retry_after)

    assert resp is not None
    if not resp.ok:
        print(
            f"  ❌ Discord ответил {resp.status_code}: {resp.text[:1000]}",
            file=sys.stderr,
        )
    resp.raise_for_status()
    return resp


def _send_or_edit(
    webhook: str,
    message: dict[str, Any],
    bars_png: bytes | None,
    message_id: str | None = None,
) -> str:
    payload: dict[str, Any] = dict(message)
    if message_id is not None:
        # Очищаем старые вложения, чтобы обновлённый shares.png корректно заменил прежний
        payload["attachments"] = []
        method = "PATCH"
        url = f"{webhook}/messages/{message_id}"
        params: dict[str, str] = {"with_components": "true"}
    else:
        method = "POST"
        url = webhook
        params = {"wait": "true", "with_components": "true"}

    if bars_png:
        resp = _discord_request(
            method,
            url,
            params=params,
            data={"payload_json": json.dumps(payload, ensure_ascii=False)},
            files={"files[0]": ("shares.png", bars_png, "image/png")},
        )
    else:
        resp = _discord_request(method, url, params=params, json=payload)

    if message_id is not None:
        return message_id
    return str(resp.json()["id"])


def _delete_webhook_messages(webhook: str, message_ids: list[str]) -> None:
    """Удаляет указанные сообщения, отправленные этим вебхуком (404 пропускаем)."""
    if not message_ids:
        return
    print(f"🧹 Удаляю {len(message_ids)} сообщений вебхука…")
    deleted = 0
    for mid in message_ids:
        url = f"{webhook}/messages/{mid}"
        for attempt in range(5):
            resp = requests.delete(url, timeout=25)
            if resp.status_code == 429:
                try:
                    retry_after = float(resp.json().get("retry_after", 1))
                except (ValueError, TypeError):
                    retry_after = float(resp.headers.get("Retry-After", 1) or 1)
                time.sleep(min(max(retry_after, 1.0), 60.0))
                continue
            if resp.status_code in (200, 204):
                deleted += 1
            elif resp.status_code == 404:
                pass
            else:
                print(f"  ⚠️ DELETE {mid}: {resp.status_code} {resp.text[:200]}", file=sys.stderr)
            break
        time.sleep(0.35)
    print(f"🧹 Удалено сообщений: {deleted}/{len(message_ids)}.")


def collect_since_candidates(since_ms: int) -> list[dict[str, Any]]:
    """Собирает все подходящие паки с vkTs >= since_ms в хронологическом порядке (старые → новые)."""
    collected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for page in range(1, 200):
        packs = fetch_packages_page(page, page_size=100)
        if not packs:
            break

        reached_old = False
        for pack in packs:
            vk_ts = int(pack.get("vkTs") or 0)
            if vk_ts > 0 and vk_ts < since_ms:
                reached_old = True
                continue
            if not is_eligible_pack(pack):
                continue
            pkey = str(pack.get("packKey") or pack["id"])
            if pkey not in seen_keys:
                seen_keys.add(pkey)
                collected.append(pack)

        if reached_old:
            break

    # Строго от самых старых к самым новым, чтобы последним пришёл самый свежий пак
    collected.sort(key=lambda p: (int(p.get("vkTs") or 0), int(p["id"])))
    return collected


def collect_recent_candidates(last_vk_ts: int) -> list[dict[str, Any]]:
    """Листает ленту sort=added&dir=desc до отсечки last_vk_ts - LOOKBACK_HOURS."""
    cutoff_ms = max(0, last_vk_ts - LOOKBACK_HOURS * 3600 * 1000)
    collected: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for page in range(1, MAX_PAGES_SAFETY + 1):
        packs = fetch_packages_page(page)
        if not packs:
            break

        reached_old = False
        for pack in packs:
            vk_ts = int(pack.get("vkTs") or 0)
            if vk_ts > 0 and vk_ts < cutoff_ms:
                reached_old = True
                continue
            pkey = str(pack.get("packKey") or pack["id"])
            if pkey not in seen_keys:
                seen_keys.add(pkey)
                collected.append(pack)

        if reached_old:
            break
    else:
        print(
            f"⚠️ Достигнут предел {MAX_PAGES_SAFETY} страниц при обходе ленты.",
            file=sys.stderr,
        )

    # Сортируем хронологически: сначала более ранние, потом самые свежие
    collected.sort(key=lambda p: (int(p.get("vkTs") or 0), int(p["id"])))
    return collected


def _capture_bars_png(
    pack: dict[str, Any],
    facets: dict[str, Any],
    shotter: SiteScreenshotter,
) -> bytes | None:
    """Снимает живой скриншот `.shares` с сайта; при сбое — запасной рендер Pillow."""
    png = shotter.capture_shares(pack_url(pack, BASE_URL))
    if png:
        return png
    return render_shares_png(pack, facets)


def _render_locally(pack_ids: list[int], out_dir: Path, facets: dict[str, Any]) -> None:
    """Локальный режим проверки: сохраняет JSON эмбедов и PNG полосок без отправки в Discord."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with SiteScreenshotter() as shotter:
        for pid in pack_ids:
            pack = fetch_package_by_id(pid)
            if not pack:
                print(f"  ⚠️ Пак #{pid} не найден")
                continue
            if not is_eligible_pack(pack):
                print(f"  ⏭ Пак #{pid} пропущен (Steam-only или нет ссылки)")
                continue
            bars_png = _capture_bars_png(pack, facets, shotter)
            message = build_message(pack, facets, base_url=BASE_URL, has_bars_image=bool(bars_png))
            (out_dir / f"pack_{pid}_message.json").write_text(
                json.dumps(message, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            if bars_png:
                (out_dir / f"pack_{pid}_shares.png").write_bytes(bars_png)
            print(f"  ✅ Сохранено: pack_{pid}_message.json" + (f" + pack_{pid}_shares.png ({len(bars_png)} B)" if bars_png else ""))


def _parse_pack_ids(raw: str) -> list[int]:
    result: list[int] = []
    for part in raw.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part.isdigit():
            result.append(int(part))
    return list(dict.fromkeys(result))


def _parse_id_strings(raw: str) -> list[str]:
    result: list[str] = []
    for part in raw.replace(";", ",").replace(" ", ",").split(","):
        part = part.strip()
        if part.isdigit():
            result.append(part)
    return list(dict.fromkeys(result))


def main() -> None:
    parser = argparse.ArgumentParser(description="FirePacks → Discord webhook bot")
    parser.add_argument("--pack-ids", default="", help="Отправить конкретные ID через запятую")
    parser.add_argument("--render-dir", default="", help="Сохранить JSON+PNG локально без отправки")
    parser.add_argument("--init-only", action="store_true", help="Только зафиксировать текущий last_vk_ts")
    parser.add_argument("--backfill-days", type=int, default=0, help="Выгрузить все паки за последние N дней (от старых к новым)")
    parser.add_argument("--delete-messages", default="", help="Удалить сообщения вебхука по ID через запятую")
    args = parser.parse_args()

    print(f"Загружаю справочники с {BASE_URL}/api/facets…")
    facets = fetch_facets()

    raw_pack_ids = args.pack_ids or os.environ.get("FIREPACKS_PACK_IDS", "").strip()
    manual_ids = _parse_pack_ids(raw_pack_ids)
    raw_delete_ids = args.delete_messages or os.environ.get("FIREPACKS_DELETE_MESSAGES", "").strip()
    delete_ids = _parse_id_strings(raw_delete_ids)
    backfill_days = args.backfill_days or int((os.environ.get("FIREPACKS_BACKFILL_DAYS") or "0").strip() or "0")

    if args.render_dir:
        ids = manual_ids
        if not ids:
            ids = [int(p["id"]) for p in fetch_packages_page(1)[:4] if is_eligible_pack(p)]
        _render_locally(ids, Path(args.render_dir), facets)
        return

    init_only = args.init_only or _env_bool("FIREPACKS_INIT_ONLY", False)

    if init_only:
        page1 = [p for p in fetch_packages_page(1) if is_eligible_pack(p)]
        if not page1:
            print("На первой странице паков не найдено.")
            return
        max_ts = max(int(p.get("vkTs") or 0) for p in page1)
        state = load_state(STATE_FILE) or {"min_vk_ts": max_ts, "last_vk_ts": max_ts, "sent": {}}
        state["last_vk_ts"] = max(int(state.get("last_vk_ts") or 0), max_ts)
        state.setdefault("min_vk_ts", state["last_vk_ts"])
        save_state(STATE_FILE, state)
        print(f"✅ Инициализация: сохранён last_vk_ts={state['last_vk_ts']}. В Discord ничего не отправлено.")
        return

    webhook = _active_webhook()
    if not webhook:
        sys.exit("❌ Ошибка: переменная окружения DISCORD_WEBHOOK_FIREPACKS не задана.")

    if delete_ids:
        _delete_webhook_messages(webhook, delete_ids)

    state = load_state(STATE_FILE)
    if state is None:
        if not manual_ids and backfill_days <= 0:
            page1 = [p for p in fetch_packages_page(1) if is_eligible_pack(p)]
            if not page1:
                print("На первой странице паков не найдено.")
                return
            max_ts = max(int(p.get("vkTs") or 0) for p in page1)
            save_state(STATE_FILE, {"min_vk_ts": max_ts, "last_vk_ts": max_ts, "sent": {}})
            print(f"✅ Первый запуск. Сохранён last_vk_ts={max_ts}. В Discord ничего не отправлено.")
            return
        state = {"min_vk_ts": 0, "last_vk_ts": 0, "sent": {}}

    sent_map: dict[str, Any] = state.setdefault("sent", {})
    now_ms = int(time.time() * 1000)

    # Массовая выгрузка паков за последние N дней (от самого старого к самому свежему)
    if backfill_days > 0:
        since_ms = now_ms - backfill_days * 86400 * 1000
        packs = collect_since_candidates(since_ms)

        def _has_md_chars(p: dict[str, Any]) -> bool:
            chars = ("*", "_", "~", "`", "|")
            texts = [str(p.get("name") or ""), str(p.get("commentText") or "")]
            for rnd in p.get("rounds") or []:
                texts.append(str(rnd.get("name") or ""))
                for th in rnd.get("themes") or []:
                    texts.append(str(th.get("name") if isinstance(th, dict) else th))
            joined = "\n".join(texts)
            return any(c in joined for c in chars)

        to_fix = [
            p for p in packs
            if str(p.get("packKey") or p["id"]) in sent_map and _has_md_chars(p)
        ]
        pending = [p for p in packs if str(p.get("packKey") or p["id"]) not in sent_map]
        print(
            f"📦 Backfill за {backfill_days} дн.: найдено {len(packs)}, "
            f"починить разметку у {len(to_fix)}, к отправке {len(pending)} (от старых к новым)…"
        )
        if not pending and not to_fix:
            return
        sent_count = 0
        fixed_count = 0
        failed_count = 0
        new_max_ts = int(state.get("last_vk_ts") or 0)
        with SiteScreenshotter() as shotter:
            for idx, pack in enumerate(to_fix, start=1):
                pid = pack["id"]
                pkey = str(pack.get("packKey") or pid)
                existing = sent_map.get(pkey) or {}
                msg_id = existing.get("message_id")
                if not msg_id:
                    continue
                try:
                    bars_png = _capture_bars_png(pack, facets, shotter)
                    message = build_message(pack, facets, base_url=BASE_URL, has_bars_image=bool(bars_png))
                    meta_hash = payload_hash(
                        {
                            "message": message,
                            "topicShares": pack.get("topicShares"),
                            "genres": pack.get("genres"),
                            "decades": pack.get("decades"),
                            "origins": pack.get("origins"),
                            "forms": pack.get("forms"),
                            "otherKinds": pack.get("otherKinds"),
                            "contentStat": pack.get("contentStat"),
                        },
                        None,
                    )
                    if existing.get("hash") == meta_hash:
                        continue
                    _send_or_edit(webhook, message, bars_png, message_id=msg_id)
                    existing["hash"] = meta_hash
                    fixed_count += 1
                    time.sleep(1.1)
                except Exception as err:
                    print(f"  ⚠️ Не удалось поправить #{pid}: {err}", file=sys.stderr)
            if fixed_count > 0:
                save_state(STATE_FILE, state)
                print(f"  🔧 Исправлена разметка в {fixed_count} уже отправленных сообщениях.")

            for idx, pack in enumerate(pending, start=1):
                pid = pack["id"]
                pkey = str(pack.get("packKey") or pid)
                vk_ts = int(pack.get("vkTs") or 0)
                try:
                    bars_png = _capture_bars_png(pack, facets, shotter)
                    message = build_message(pack, facets, base_url=BASE_URL, has_bars_image=bool(bars_png))
                    title = pack_title(pack)
                    meta_hash = payload_hash(
                        {
                            "message": message,
                            "topicShares": pack.get("topicShares"),
                            "genres": pack.get("genres"),
                            "decades": pack.get("decades"),
                            "origins": pack.get("origins"),
                            "forms": pack.get("forms"),
                            "otherKinds": pack.get("otherKinds"),
                            "contentStat": pack.get("contentStat"),
                        },
                        None,
                    )
                    msg_id = _send_or_edit(webhook, message, bars_png)
                    sent_map[pkey] = {
                        "id": pid,
                        "message_id": msg_id,
                        "vk_ts": vk_ts,
                        "file_ts": pack.get("fileTs"),
                        "hash": meta_hash,
                    }
                    sent_count += 1
                    if vk_ts > new_max_ts:
                        new_max_ts = vk_ts
                    if idx % 25 == 0 or idx == len(pending):
                        state["last_vk_ts"] = new_max_ts
                        state["min_vk_ts"] = max(int(state.get("min_vk_ts") or 0), new_max_ts)
                        save_state(STATE_FILE, state)
                        print(f"  ✅ [{idx}/{len(pending)}] #{pid} «{title}» (сохранено в state)")
                    time.sleep(1.1)
                except Exception as err:
                    failed_count += 1
                    print(f"  ❌ [{idx}/{len(pending)}] Ошибка для #{pid}: {err}", file=sys.stderr)
                    time.sleep(2.0)

        state["last_vk_ts"] = new_max_ts
        state["min_vk_ts"] = max(int(state.get("min_vk_ts") or 0), new_max_ts)
        save_state(STATE_FILE, state)
        print(f"✅ Backfill завершён: отправлено {sent_count}, ошибок {failed_count}, last_vk_ts={new_max_ts}.")
        return

    # Ручная отправка указанных ID (например, для теста в закрытом канале)
    if manual_ids:
        print(f"🧪 Ручной режим: отправляю паки {manual_ids}…")
        update_state = not _env_bool("USE_TEST_WEBHOOK")
        with SiteScreenshotter() as shotter:
            for pid in manual_ids:
                pack = fetch_package_by_id(pid)
                if not pack:
                    print(f"  ⚠️ Пак #{pid} не найден", file=sys.stderr)
                    continue
                if not is_eligible_pack(pack):
                    print(f"  ⏭ Пак #{pid} пропущен (Steam-only или без ссылки)")
                    continue
                bars_png = _capture_bars_png(pack, facets, shotter)
                message = build_message(pack, facets, base_url=BASE_URL, has_bars_image=bool(bars_png))
                title = pack_title(pack)
                p_hash = payload_hash(message, bars_png)
                pkey = str(pack.get("packKey") or pack["id"])
                existing = sent_map.get(pkey) if update_state else None
                msg_id = existing.get("message_id") if existing else None

                if msg_id:
                    try:
                        _send_or_edit(webhook, message, bars_png, message_id=msg_id)
                        print(f"  🔄 #{pid} «{title}» — обновлено")
                    except requests.exceptions.HTTPError:
                        msg_id = _send_or_edit(webhook, message, bars_png)
                        print(f"  ✅ #{pid} «{title}» — отправлено заново")
                else:
                    msg_id = _send_or_edit(webhook, message, bars_png)
                    print(f"  ✅ #{pid} «{title}» — отправлено")

                if update_state:
                    sent_map[pkey] = {
                        "id": pack["id"],
                        "message_id": msg_id,
                        "vk_ts": int(pack.get("vkTs") or 0),
                        "file_ts": pack.get("fileTs"),
                        "hash": p_hash,
                    }
                time.sleep(1.2)

        if update_state:
            save_state(STATE_FILE, state)
        return

    # Штатный прогон по свежим пакам
    last_vk_ts = int(state.get("last_vk_ts") or 0)
    min_vk_ts = int(state.get("min_vk_ts") or last_vk_ts)
    candidates = collect_recent_candidates(last_vk_ts)
    if not candidates:
        print(f"⏸ Новых паков нет (last_vk_ts={last_vk_ts}).")
        return

    to_process: list[tuple[str, dict[str, Any], dict[str, Any] | None]] = []
    for pack in candidates:
        if not is_eligible_pack(pack):
            continue
        pkey = str(pack.get("packKey") or pack["id"])
        existing = sent_map.get(pkey)
        vk_ts = int(pack.get("vkTs") or 0)

        if existing:
            # Уже отправляли — проверим ниже, не обновилось ли содержимое
            to_process.append(("maybe_edit", pack, existing))
        elif vk_ts > min_vk_ts:
            if is_waiting_for_marking(pack, now_ms):
                print(f"  ⏳ Пак #{pack['id']} «{pack.get('name')}» ещё без разметки — подождём")
                continue
            to_process.append(("send", pack, None))

    if not to_process:
        print(f"⏸ Новых готовых паков нет (last_vk_ts={last_vk_ts}).")
        return

    sent_count = 0
    edited_count = 0
    stopped_early = False
    new_max_ts = last_vk_ts

    with SiteScreenshotter() as shotter:
        for action, pack, existing in to_process:
            pid = pack["id"]
            pkey = str(pack.get("packKey") or pid)
            vk_ts = int(pack.get("vkTs") or 0)

            if stopped_early and action == "send":
                print(f"  ⏭ Откладываю #{pid} до следующего запуска (была ошибка выше)")
                continue

            try:
                # Для уже отправленных сначала сверяем хэш данных, чтобы не открывать
                # браузер впустую на каждом часовом запуске для неизменившихся паков.
                if action == "maybe_edit" and existing:
                    preview_msg = build_message(pack, facets, base_url=BASE_URL, has_bars_image=True)
                    meta_hash = payload_hash(
                        {
                            "message": preview_msg,
                            "topicShares": pack.get("topicShares"),
                            "genres": pack.get("genres"),
                            "decades": pack.get("decades"),
                            "origins": pack.get("origins"),
                            "forms": pack.get("forms"),
                            "otherKinds": pack.get("otherKinds"),
                            "contentStat": pack.get("contentStat"),
                        },
                        None,
                    )
                    if existing.get("hash") == meta_hash:
                        continue
                    bars_png = _capture_bars_png(pack, facets, shotter)
                    message = build_message(pack, facets, base_url=BASE_URL, has_bars_image=bool(bars_png))
                    title = pack_title(pack)
                    msg_id = existing.get("message_id")
                    try:
                        _send_or_edit(webhook, message, bars_png, message_id=msg_id)
                        edited_count += 1
                        print(f"  🔄 #{pid} «{title}» — обновлено существующее сообщение")
                    except requests.exceptions.HTTPError as err:
                        if err.response is not None and err.response.status_code == 404:
                            print(f"  ⚠️ Сообщение #{pid} удалено в Discord, пропускаю обновление")
                        else:
                            raise
                    sent_map[pkey] = {
                        "id": pid,
                        "message_id": msg_id,
                        "vk_ts": vk_ts,
                        "file_ts": pack.get("fileTs"),
                        "hash": meta_hash,
                    }
                    time.sleep(1.2)
                else:
                    bars_png = _capture_bars_png(pack, facets, shotter)
                    message = build_message(pack, facets, base_url=BASE_URL, has_bars_image=bool(bars_png))
                    title = pack_title(pack)
                    meta_hash = payload_hash(
                        {
                            "message": message,
                            "topicShares": pack.get("topicShares"),
                            "genres": pack.get("genres"),
                            "decades": pack.get("decades"),
                            "origins": pack.get("origins"),
                            "forms": pack.get("forms"),
                            "otherKinds": pack.get("otherKinds"),
                            "contentStat": pack.get("contentStat"),
                        },
                        None,
                    )
                    msg_id = _send_or_edit(webhook, message, bars_png)
                    sent_map[pkey] = {
                        "id": pid,
                        "message_id": msg_id,
                        "vk_ts": vk_ts,
                        "file_ts": pack.get("fileTs"),
                        "hash": meta_hash,
                    }
                    sent_count += 1
                    if vk_ts > new_max_ts:
                        new_max_ts = vk_ts
                    print(f"  ✅ #{pid} «{title}» отправлен в Discord")
                    time.sleep(1.2)
            except Exception as err:
                print(f"  ❌ Ошибка для #{pid}: {err}", file=sys.stderr)
                if action == "send":
                    stopped_early = True

    if new_max_ts > last_vk_ts or sent_count > 0 or edited_count > 0:
        state["last_vk_ts"] = new_max_ts
        save_state(STATE_FILE, state)
        print(f"✅ Готово: отправлено {sent_count}, обновлено {edited_count}, last_vk_ts={new_max_ts}.")
    else:
        print(f"⏸ Изменений нет (last_vk_ts={last_vk_ts}).")

    if stopped_early:
        print("⚠️ Были ошибки — оставшиеся паки попробуем отправить на следующем запуске.", file=sys.stderr)


if __name__ == "__main__":
    main()
