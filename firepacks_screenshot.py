"""Скриншот блока полосок `.shares` напрямую со страницы пака на firepacks.net (Playwright).

Браузер запускается лениво — только когда реально есть паки для отправки,
поэтому пустые часовые прогоны не тратят время на старт Chromium.
"""

from __future__ import annotations

import sys
from typing import Any


class SiteScreenshotter:
    """Контекстный менеджер для снятия скриншотов `.card .shares` через headless Chromium."""

    def __init__(self, timeout_ms: int = 15000) -> None:
        self.timeout_ms = timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._unavailable = False

    def __enter__(self) -> "SiteScreenshotter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _ensure_started(self) -> bool:
        if self._unavailable:
            return False
        if self._context is not None:
            return True
        try:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(headless=True)
            self._context = self._browser.new_context(
                viewport={"width": 640, "height": 1200},
                device_scale_factor=2,
                locale="ru-RU",
            )
            return True
        except Exception as err:
            print(f"  ⚠️ Playwright недоступен ({err}), перехожу на запасной рендер Pillow.", file=sys.stderr)
            self._unavailable = True
            self.close()
            return False

    def capture_shares(self, pack_page_url: str) -> bytes | None:
        """Открывает страницу пака и возвращает PNG-скриншот блока `.card .shares`."""
        if not self._ensure_started():
            return None

        page = None
        try:
            page = self._context.new_page()
            # Блокируем тяжёлые сторонние скрипты/метрику, чтобы страница грузилась мгновенно
            page.route(
                "**/*",
                lambda route: route.abort()
                if any(
                    host in route.request.url
                    for host in (
                        "mc.yandex.ru",
                        "yandex.ru/ads",
                        "an.yandex.ru",
                        "googletagmanager.com",
                        "google-analytics.com",
                    )
                )
                else route.continue_(),
            )

            page.goto(pack_page_url, wait_until="domcontentloaded", timeout=self.timeout_ms)
            shares = page.locator(".card .shares").first
            shares.wait_for(state="visible", timeout=self.timeout_ms)
            page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")

            # Оптимальная ширина 440px (2× = 880px): внутри Discord embed.image (400px)
            # шрифт остаётся крупным и максимально читаемым без открытия картинки.
            page.evaluate(
                """() => {
                    const el = document.querySelector('.card .shares');
                    if (!el) return;
                    el.style.background = '#171a21';
                    el.style.padding = '12px 14px';
                    el.style.borderRadius = '10px';
                    el.style.border = '1px solid #272c37';
                    el.style.width = '440px';
                    el.style.boxSizing = 'border-box';
                }"""
            )
            return shares.screenshot(type="png")
        except Exception as err:
            print(f"  ⚠️ Не удалось снять скриншот {pack_page_url}: {err}", file=sys.stderr)
            return None
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass

    def close(self) -> None:
        for obj in (self._context, self._browser):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._context = None
        self._browser = None
        self._pw = None
