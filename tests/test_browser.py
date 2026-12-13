"""Opt-in real browser/real engine acceptance. Uses only loopback and a new data directory."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from studio.config import ROOT, Settings


def test_real_browser_and_worker_restart(tmp_path):
    config = os.environ.get("STUDIO_REAL_CONFIG")
    audio = os.environ.get("STUDIO_REAL_SAMPLE")
    if not config or not audio:
        pytest.skip("Set STUDIO_REAL_CONFIG and STUDIO_REAL_SAMPLE to run real inference")
    cfg = Settings.model_validate_json(Path(config).read_text("utf-8-sig"))
    cfg = cfg.model_copy(update={"data": tmp_path / "data"})
    config_path = tmp_path / "config.json"
    config_path.write_text(cfg.model_dump_json(), "utf-8")
    env = {**os.environ, "STUDIO_CONFIG": str(config_path)}
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    api = base + "/api/v1"

    def launch():
        proc = subprocess.Popen(
            [sys.executable, "-m", "studio", "start", "--port", str(port)], cwd=ROOT, env=env
        )
        try:
            for _ in range(120):
                if proc.poll() is not None:
                    pytest.fail("service failed to start")
                try:
                    if httpx.get(api + "/ready", trust_env=False).status_code == 200:
                        return proc
                except httpx.ConnectError:
                    pass
                time.sleep(0.15)
            pytest.fail("readiness failed")
        except BaseException:
            proc.terminate()
            proc.wait(timeout=25)
            raise

    def stop(proc):
        subprocess.run(
            [sys.executable, "-m", "studio", "stop"], env=env, cwd=ROOT, check=True, timeout=50
        )
        assert proc.wait(timeout=15) == 0

    proc = launch()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ.get("STUDIO_CHROMIUM") or None,
                args=["--disable-background-networking", "--disable-component-update"],
            )
            context = browser.new_context(viewport={"width": 1150, "height": 800})
            context.route(
                "**/*",
                lambda route: (
                    route.continue_() if route.request.url.startswith(base + "/") else route.abort()
                ),
            )
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base)
            page.get_by_role("button", name="Добавить файлы").click()
            rejected = tmp_path / "not-a-recording.wav"
            rejected.write_text("Ordinary text", encoding="utf-8")
            page.locator("#files").set_input_files([rejected, audio])
            page.locator("#lang").select_option(os.environ.get("STUDIO_REAL_LANG", "auto"))
            page.locator("#upload").click()
            expect(page.locator("#stage")).to_contain_text("Распознавание", timeout=60000)
            page.close()
            stop(proc)
            proc = launch()
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base)
            page.get_by_role("button", name="Повторить").click()
            page.close()
            # No open pages while the independent worker runs.
            with httpx.Client(base_url=api, trust_env=False) as client:
                deadline = time.monotonic() + 900
                while time.monotonic() < deadline:
                    j = client.get("jobs").json()[0]
                    if j["state"] == "completed":
                        break
                    assert j["state"] not in ("failed", "cancelled", "interrupted"), j
                    time.sleep(1)
                else:
                    pytest.fail("real_job_timeout")
                result = client.get("jobs/" + j["id"]).json()["result"]
                history = client.get("jobs").json()
                assert len(history) == 2
                assert history[1]["error"] == "invalid_media"
            assert result["segments"]
            expected = os.getenv("STUDIO_EXPECT_WORD")
            if expected:
                assert expected.casefold() in " ".join(x["text"] for x in result["segments"]).casefold()
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base)
            field = page.locator("#segments textarea").first
            field.wait_for()
            field.fill("Проверено в браузере")
            page.locator("#save").click()
            expect(page.locator("#save")).to_be_disabled()
            page.locator("#format").select_option("SRT")
            with page.expect_download() as pending:
                page.locator("#export").click()
            assert "Проверено в браузере" in pending.value.path().read_text("utf-8")
            page.reload()
            assert page.locator("#segments textarea").first.input_value() == "Проверено в браузере"
            page.set_viewport_size({"width": 375, "height": 740})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.locator("#system").click()
            expect(page.get_by_role("dialog")).to_be_visible()
            assert not errors, errors
            browser.close()
    finally:
        if proc.poll() is None:
            stop(proc)
