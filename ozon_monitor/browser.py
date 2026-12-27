"""Browser lifecycle. Authentication is always performed by the user."""
from contextlib import contextmanager
from pathlib import Path
import os
import socket
import subprocess
import time
from urllib.request import urlopen

URL = "https://www.ozon.ru/my/favorites"


def chrome_executable():
    candidates = [Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
                  Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe"]
    for path in candidates:
        if path.is_file():
            return str(path)
    raise RuntimeError("Google Chrome не найден. Установите Chrome или выберите другой browser_channel.")


def chrome_args(profile):
    profile.mkdir(parents=True, exist_ok=True)
    return [chrome_executable(), f"--user-data-dir={profile.resolve()}",
            "--no-first-run", "--no-default-browser-check"]


def desktop_user_agent():
    # Apply the desktop UA to the whole headless process, including workers.
    # A page-only CDP override loaded the first tiles but subsequent requests
    # failed on Ozon. Read the installed Chrome version instead of pinning one.
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon") as key:
            major = winreg.QueryValueEx(key, "version")[0].split(".")[0]
        if not major.isdigit():
            raise ValueError("Некорректная версия Chrome")
    except (OSError, ValueError) as exc:
        raise RuntimeError("Не удалось определить версию Chrome для фонового режима.") from exc
    return ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{major}.0.0.0 Safari/537.36")


@contextmanager
def browser(profile: Path, channel: str = "chrome", headless: bool = False):
    from playwright.sync_api import sync_playwright

    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        if channel == "chrome":
            # Start Chrome, then attach on loopback. No copied cookies,
            # remote listeners, or disabled browser protections.
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            endpoint = f"http://127.0.0.1:{port}"
            args = chrome_args(profile) + [f"--remote-debugging-port={port}",
                                          "--remote-debugging-address=127.0.0.1"]
            if headless:
                args.extend(["--headless=new", "--window-size=1400,950",
                             "--user-agent=" + desktop_user_agent()])
            process = subprocess.Popen(args + ["about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for attempt in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("Профиль Chrome уже открыт. Закройте отдельное окно Ozon и повторите команду.")
                    try:
                        with urlopen(endpoint + "/json/version", timeout=0.5):
                            break
                    except OSError:
                        time.sleep(0.2)
                else:
                    raise RuntimeError("Не удалось подключиться к отдельному Chrome за 20 секунд.")
                connected = p.chromium.connect_over_cdp(endpoint, no_defaults=True)
                try:
                    yield connected.contexts[0]
                finally:
                    # Browser.close via CDP closes only this dedicated instance.
                    try:
                        session = connected.new_browser_cdp_session()
                        session.send("Browser.close")
                    except Exception:
                        pass
            finally:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()
            return
        context = p.chromium.launch_persistent_context(
            str(profile.resolve()), channel=channel, headless=headless,
            locale="ru-RU", viewport={"width": 1400, "height": 950},
            chromium_sandbox=True,
        )
        try:
            yield context
        finally:
            try:
                context.close()
            except Exception:
                pass  # User may already have closed the window.


def login(profile: Path, channel: str):
    from playwright.sync_api import Error, TimeoutError

    if channel == "chrome":
        # The login window is plain Chrome, without an automation connection.
        process = subprocess.Popen(chrome_args(profile) + [URL],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("LOGIN_WINDOW_OPEN: Открыт обычный Chrome с отдельным профилем Ozon.", flush=True)
        print("Войдите, откройте Избранное, затем закройте это отдельное окно.", flush=True)
        process.wait()
        print("LOGIN_WINDOW_CLOSED: Окно закрыто. Проверка сохранённого входа: scan.", flush=True)
        return
    with browser(profile, channel) as context:
        page = context.pages[0] if context.pages else context.new_page()
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        except TimeoutError:
            print("Страница загружается долго. Можно обновить её вручную.", flush=True)
        print("LOGIN_WINDOW_OPEN: Войдите в Ozon в отдельном окне Chrome.", flush=True)
        print("Откройте Избранное, затем закройте это отдельное окно Chrome.", flush=True)
        print("Сессия хранится локально. Пароли и коды скрипт не считывает.", flush=True)
        while context.pages:
            try:
                context.pages[0].wait_for_timeout(1000)
            except Error:
                break
    print("LOGIN_WINDOW_CLOSED: Профиль сохранён. Проверка входа: команда scan.", flush=True)
