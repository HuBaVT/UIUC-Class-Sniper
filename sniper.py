from __future__ import annotations

import os
import random
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

import requests
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

try:
    import msvcrt
except ImportError:  # pragma: no cover - Windows-only pause menu support.
    msvcrt = None


SELF_SERVICE_URL = "https://apps.uillinois.edu/selfservice/"
MAX_PAGE_RECOVERY_ATTEMPTS = 10


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    value = os.getenv(name, "")
    return [item.strip() for item in value.replace(";", ",").split(",") if item.strip()]


def _mask_phone(number: str) -> str:
    if len(number) <= 4:
        return "****"
    return f"{'*' * max(len(number) - 4, 0)}{number[-4:]}"


@dataclass
class MonitorConfig:
    target_crns: list[str] = field(default_factory=lambda: _env_list("TARGET_CRNS"))
    refresh_min_seconds: float = float(os.getenv("REFRESH_INTERVAL_MIN_SECONDS", "60"))
    refresh_max_seconds: float = float(os.getenv("REFRESH_INTERVAL_MAX_SECONDS", "120"))
    enable_phone_calls: bool = _env_bool("ENABLE_PHONE_CALLS", False)
    pushplus_token: Optional[str] = os.getenv("PUSHPLUS_TOKEN")
    twilio_account_sid: Optional[str] = os.getenv("TWILIO_ACCOUNT_SID")
    twilio_auth_token: Optional[str] = os.getenv("TWILIO_AUTH_TOKEN")
    twilio_from_number: Optional[str] = os.getenv("TWILIO_FROM_NUMBER")
    alert_phone_number: Optional[str] = os.getenv("ALERT_PHONE_NUMBER")

    def validate(self) -> None:
        if self.refresh_min_seconds <= 0 or self.refresh_max_seconds <= 0:
            raise ValueError("Refresh intervals must be positive.")
        if self.refresh_min_seconds > self.refresh_max_seconds:
            raise ValueError("Minimum refresh interval cannot exceed maximum interval.")


class UIUCCourseAvailabilityMonitor:
    """Monitor manually opened UIUC registration search results for CRN availability.

    This tool does not register for courses or bypass authentication. It waits for the
    user to sign in through the official UIUC self-service portal, then refreshes the
    search results page at a configurable interval and sends optional alerts.
    """

    def __init__(self, config: MonitorConfig):
        config.validate()
        self.config = config
        self.driver: Optional[webdriver.Chrome] = None
        self.wait: Optional[WebDriverWait] = None
        self.targets = list(config.target_crns)
        self.paused = False
        self.page_recovery_attempts = 0

        if config.enable_phone_calls and config.alert_phone_number:
            print(f"[setup] Phone alerts enabled for {_mask_phone(config.alert_phone_number)}.")
        elif config.enable_phone_calls:
            print("[setup] Phone alerts requested, but ALERT_PHONE_NUMBER is not configured.")

    def init_driver(self) -> None:
        options = webdriver.ChromeOptions()
        options.add_argument("--disable-gpu")
        options.add_argument("--no-sandbox")
        options.page_load_strategy = "eager"
        self.driver = webdriver.Chrome(
            service=Service(ChromeDriverManager().install()),
            options=options,
        )
        self.wait = WebDriverWait(self.driver, 10)

    def send_pushplus_alert(self, title: str, content: str) -> None:
        if not self.config.pushplus_token:
            return

        try:
            requests.post(
                "https://www.pushplus.plus/send",
                json={
                    "token": self.config.pushplus_token,
                    "title": title,
                    "content": content,
                    "template": "html",
                },
                timeout=5,
            )
        except requests.RequestException as exc:
            print(f"[warning] PushPlus alert failed: {exc}")

    def make_phone_call(self, crn: str) -> None:
        if not self.config.enable_phone_calls:
            return

        required_values = [
            self.config.twilio_account_sid,
            self.config.twilio_auth_token,
            self.config.twilio_from_number,
            self.config.alert_phone_number,
        ]
        if any(value is None for value in required_values):
            print("[warning] Phone alert skipped because Twilio settings are incomplete.")
            return

        print(f"[alert] Calling {_mask_phone(self.config.alert_phone_number or '')}...")
        url = f"https://api.twilio.com/2010-04-01/Accounts/{self.config.twilio_account_sid}/Calls.json"
        payload = {
            "To": self.config.alert_phone_number,
            "From": self.config.twilio_from_number,
            "Twiml": f"<Response><Say loop=\"3\">Course {crn} appears to have an open seat.</Say></Response>",
        }

        try:
            requests.post(
                url,
                data=payload,
                auth=(self.config.twilio_account_sid, self.config.twilio_auth_token),
                timeout=10,
            )
        except requests.RequestException as exc:
            print(f"[warning] Phone alert failed: {exc}")

    def wait_for_loading_to_finish(self) -> None:
        if self.driver is None:
            return
        try:
            WebDriverWait(self.driver, 2).until(
                EC.invisibility_of_element_located((By.CSS_SELECTOR, ".loading, .blockUI"))
            )
        except Exception:
            pass

    def check_keyboard(self) -> None:
        if msvcrt is None or not msvcrt.kbhit():
            return

        key = msvcrt.getch().lower()
        if key == b"p":
            self.paused = not self.paused
            state = "paused" if self.paused else "resumed"
            print(f"\n\n>>> Monitor {state}. <<<\n")
            if self.paused:
                self.handle_menu()

    def handle_menu(self) -> None:
        while self.paused:
            print(f"Current CRNs: {self.targets}")
            command = input("Command (add [CRN] / del [CRN] / Enter to continue): ").strip()
            if command == "":
                self.paused = False
                print(">>> Monitoring resumed.")
                break
            if command.startswith("add "):
                crn = command.split()[1]
                if crn not in self.targets:
                    self.targets.append(crn)
            elif command.startswith("del "):
                crn = command.split()[1]
                if crn in self.targets:
                    self.targets.remove(crn)

    def run(self) -> None:
        self.init_driver()
        assert self.driver is not None

        print("=== UIUC Course Availability Monitor ===")
        print(f"Refresh interval: {self.config.refresh_min_seconds:.0f}-{self.config.refresh_max_seconds:.0f} seconds")
        print("Press 'p' while the console is focused to pause and edit the CRN list.")

        try:
            self.driver.get(SELF_SERVICE_URL)
        except Exception as exc:
            print(f"[warning] Could not open self-service automatically: {exc}")

        print("\nSign in manually, open Register for Classes, and navigate to the search results page.")
        input("Press Enter when the results page is ready.")

        self.driver.switch_to.window(self.driver.window_handles[-1])

        while True:
            try:
                self.check_keyboard()
                if self.paused:
                    time.sleep(0.5)
                    continue

                if not self.targets:
                    print("\n[status] CRN list is empty. Press 'p' to add courses.")
                    self.paused = True
                    continue

                if self._scan_results_page():
                    continue

                if self._submit_search_page():
                    continue

                self._recover_page_if_needed()
                time.sleep(2)

            except KeyboardInterrupt:
                print("\n[status] Monitor stopped by user.")
                break
            except Exception as exc:
                print(f"\n[warning] Monitor loop recovered from an unexpected error: {exc}")
                time.sleep(2)

    def _scan_results_page(self) -> bool:
        assert self.driver is not None

        search_again_buttons = self.driver.find_elements(By.XPATH, "//button[contains(., 'Search Again')]")
        if not search_again_buttons or not search_again_buttons[0].is_displayed():
            return False

        self.page_recovery_attempts = 0
        self.scan_results()
        self.wait_for_loading_to_finish()

        button = self.driver.find_element(By.XPATH, "//button[contains(., 'Search Again')]")
        self.driver.execute_script("arguments[0].click();", button)
        return True

    def _submit_search_page(self) -> bool:
        assert self.driver is not None
        assert self.wait is not None

        search_buttons = self.driver.find_elements(By.ID, "search-go")
        if not search_buttons or not search_buttons[0].is_displayed():
            return False

        self.page_recovery_attempts = 0
        self.wait_for_loading_to_finish()
        time.sleep(0.5)
        search_buttons[0].click()
        self.wait.until(EC.presence_of_element_located((By.TAG_NAME, "tbody")))
        return True

    def _recover_page_if_needed(self) -> None:
        assert self.driver is not None

        self.page_recovery_attempts += 1
        timestamp = datetime.now().strftime("%H:%M:%S")
        print(f"[{timestamp}] Waiting for a recognizable registration page... "
              f"({self.page_recovery_attempts}/{MAX_PAGE_RECOVERY_ATTEMPTS})", end="\r")

        if self.page_recovery_attempts >= MAX_PAGE_RECOVERY_ATTEMPTS:
            print(f"\n[{timestamp}] Page recovery threshold reached. Refreshing the current page.")
            self.driver.refresh()
            self.page_recovery_attempts = 0
            time.sleep(3)

    def scan_results(self) -> None:
        assert self.wait is not None

        try:
            table_body = self.wait.until(EC.presence_of_element_located((By.TAG_NAME, "tbody")))
            page_text = table_body.text
            timestamp = datetime.now().strftime("%H:%M:%S")
            print(f"[{timestamp}] Scanning {len(self.targets)} target CRN(s)...", end="\r")

            for crn in list(self.targets):
                if crn in page_text:
                    self.analyze_row(crn)

            self._sleep_between_scans()
        except Exception as exc:
            print(f"\n[warning] Could not scan results table: {exc}")

    def _sleep_between_scans(self) -> None:
        sleep_time = random.uniform(
            self.config.refresh_min_seconds,
            self.config.refresh_max_seconds,
        )
        steps = int(sleep_time * 10)
        for _ in range(steps):
            time.sleep(0.1)
            self.check_keyboard()
            if self.paused:
                return

    def analyze_row(self, crn: str) -> None:
        assert self.driver is not None

        try:
            row = self.driver.find_element(By.XPATH, f"//td[contains(text(), '{crn}')]/..")
            text = row.text.upper()
            is_closed = "FULL" in text or "0 OF" in text or "CLOSED" in text

            if not is_closed:
                self.trigger_success(crn, text)
        except Exception as exc:
            print(f"\n[warning] Could not analyze row for CRN {crn}: {exc}")

    def trigger_success(self, crn: str, row_text: str) -> None:
        print(f"\n\n{'=' * 48}")
        print(f"Open seat detected for CRN {crn}")
        print(f"{'=' * 48}")
        print(row_text)

        self.send_pushplus_alert(
            title=f"UIUC course availability alert: {crn}",
            content=f"CRN {crn} appears to have an open seat. Please verify in Self-Service.",
        )
        self.make_phone_call(crn)

        for _ in range(3):
            print("\a")
            time.sleep(0.3)

        print(">>> Monitoring is paused so you can review the course manually. <<<")
        while True:
            command = input(f"Command: 'd' to remove {crn}, Enter to keep monitoring it: ").strip().lower()
            if command == "d":
                if crn in self.targets:
                    self.targets.remove(crn)
                break
            if command == "":
                break

        print(">>> Monitoring resumed.")
        time.sleep(3)


if __name__ == "__main__":
    monitor = UIUCCourseAvailabilityMonitor(MonitorConfig())
    monitor.run()
