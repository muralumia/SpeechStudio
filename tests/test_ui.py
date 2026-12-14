"""Opt-in browser coverage with disposable 1.0.1-compatible rows and real audio."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid
import wave

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from studio.config import ROOT, Settings
from studio.store import Store


def seed(s, media):
    # A 42-second PCM sample for an actual seek beyond the first cue.
    sample = s.data.parent / "seek.wav"
    with wave.open(str(sample), "wb") as audio:
        audio.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(42 * 8000 * 2))
    film = s.data.parent / "clip.mkv"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=320x180:r=4:duration=42",
            "-i",
            str(sample),
            "-c:v",
            "ffv1",
            "-c:a",
            "flac",
            str(film),
        ],
        check=True,
    )
    db = Store(s)
    texts = [
        "Сегодня мы поговорим о том, как устроено внимание и почему иногда нам сложно сосредоточиться.",
        "Для начала разберём простой пример. Представьте, что вы читаете книгу в шумном кафе.",
        "Вокруг разговаривают люди, играет музыка, но вы всё равно понимаете смысл текста.",
        "Так работает избирательное внимание. Мозг выделяет важную информацию и подавляет фоновый шум.",
        "А теперь попробуем провести небольшой эксперимент. Возьмите лист бумаги и ручку.",
        "Запишите три звука, которые вы замечаете прямо сейчас. Затем вернитесь к чтению.",
    ]
    segments = [dict(start_ms=i * 7000, end_ms=(i + 1) * 7000, text=t) for i, t in enumerate(texts)]
    segments[4]["end_ms"] = 33500  # Quiet gap before the final cue.
    result = json.dumps(dict(language="ru", backend="CPU", model="test", rtf=1, segments=segments))
    names = [
        "Как работает внимание.wav",
        "Встреча с командой.mp4",
        "Заметки к проекту.m4a",
        "Семинар по экономике.mkv",
        "Интервью с дизайнером.mp3",
        "История архитектуры.wav",
    ]
    try:
        for i in range(61):
            ident = uuid.uuid4().hex
            name = names[i] if i < len(names) else f"Семинар {i}.wav"
            state = "failed" if i == 2 else "completed"
            content = sample.read_bytes() if i in (0, 60) else media
            if i == 3:
                content = film.read_bytes()
            db.path(ident).write_bytes(content)
            db.change(
                """INSERT INTO jobs (id,name,fingerprint,lang,track,bytes,state,created,updated,
                ended,duration,result,error) VALUES (:id,:name,:id,'ru',0,:size,:state,:ts,:ts,
                :ts,42,:result,:error)""",
                id=ident,
                name=name,
                state=state,
                size=len(content),
                ts=time.time() - i * 3700,
                result=result if i != 2 else None,
                error="invalid_media" if i == 2 else None,
            )
    finally:
        db.close()


def check_movie(page, shot):
    loc = page.locator
    expect(loc("#picture")).to_be_hidden()
    loc(".jobrow").nth(3).click()
    expect(loc("#picture")).to_be_visible(timeout=15000)
    video = loc("#player")
    expect(video).to_have_js_property("videoWidth", 320)
    expect(loc("#caption")).to_be_hidden()
    loc("#subtitles").click()
    expect(loc("#caption")).to_contain_text("Сегодня")
    loc("#speed").select_option("1.5")
    loc(".seg button").nth(1).click()
    expect(loc("#caption")).to_contain_text("пример")
    video.hover()
    page.mouse.down()
    expect(video).to_have_js_property("playbackRate", 2)
    page.mouse.up()
    expect(video).to_have_js_property("playbackRate", 1.5)
    loc("#play").click()
    expect(video).to_have_js_property("paused", True)
    loc("#segments textarea").nth(1).fill("Тест <b>без HTML</b>")
    expect(loc("#caption")).to_have_text("Тест <b>без HTML</b>")
    assert loc("#caption b").count() == 0
    shot("picture")
    loc("#expand").click()
    expect(loc("#cinema:fullscreen")).to_have_count(1)
    expect(loc("#caption")).to_be_visible()
    loc("#expand").click()
    expect(loc("#cinema:fullscreen")).to_have_count(0)
    loc("#undo").click()
    loc("#accept").click()
    expect(loc("#caption")).to_contain_text("пример")
    video.evaluate("v=>{v.currentTime=34}")
    expect(loc("#caption")).to_be_hidden()
    video.evaluate("v=>{v.currentTime=36}")
    expect(loc("#caption")).to_contain_text("три звука")
    loc("#subtitles").click()
    expect(loc("#caption")).to_be_hidden()
    page.set_viewport_size({"width": 375, "height": 740})
    assert loc("#editor").evaluate("e=>e.scrollWidth<=e.clientWidth")
    shot("picture375")
    page.set_viewport_size({"width": 1280, "height": 820})
    loc("#speed").select_option("1")
    loc(".jobrow").first.click()
    expect(loc("#picture")).to_be_hidden()


def check_volume(page, shot):
    volume, level, panel = map(page.locator, ("#volume", "#level", "#sound"))
    expect(panel).to_be_hidden()
    assert page.evaluate("matchMedia('(any-hover:hover)').matches")
    volume.hover()
    expect(volume).to_have_attribute("aria-expanded", "true")
    expect(level).to_be_visible()
    # Briefly stray outside the control, then cross the transparent bridge slowly.
    box = volume.bounding_box()
    page.mouse.move(box["x"] - 6, box["y"] + 10)
    page.wait_for_timeout(180)
    expect(volume).to_have_attribute("aria-expanded", "true")
    page.mouse.move(box["x"] + 10, box["y"] - 2)
    page.wait_for_timeout(520)
    expect(volume).to_have_attribute("aria-expanded", "true")
    level.hover()
    shot("volume-open")
    page.mouse.move(5, 5)
    expect(panel).to_be_hidden()
    # Click keeps it open after leaving and transfers keyboard focus.
    volume.click()
    page.mouse.move(5, 5)
    page.wait_for_timeout(550)
    expect(level).to_be_focused()
    level.press("Home")
    level.press("ArrowRight")
    expect(page.locator("#volumeValue")).to_have_text("1%")
    assert page.locator("#player").evaluate("e=>e.volume") == 0.01
    level.press("Escape")
    expect(volume).to_be_focused()
    expect(panel).to_be_hidden()
    volume.press("Enter")
    expect(level).to_be_focused()
    level.press("End")
    expect(page.locator("#volumeValue")).to_have_text("100%")
    level.press("Tab")
    expect(page.locator("#speed")).to_be_focused()
    expect(panel).to_be_hidden()
    volume.press("Space")
    expect(level).to_be_focused()
    volume.click()
    expect(panel).to_be_hidden()
    page.mouse.move(5, 5)
    volume.hover()
    level.click()
    assert 0.45 <= page.locator("#player").evaluate("e=>e.volume") <= 0.55
    page.mouse.down()
    page.mouse.move(5, 5)
    page.wait_for_timeout(550)
    expect(volume).to_have_attribute("aria-expanded", "true")
    page.mouse.up()
    expect(panel).to_be_hidden()
    volume.click()
    page.locator("#position").click()
    expect(panel).to_be_hidden()


def check_playback(page, shot):
    loc = page.locator
    audio = loc("#player")
    slider = loc("#seek")
    play = loc("#play")
    rows = loc(".seg")

    def active(index):
        expect(loc('.seg[aria-current="time"]')).to_have_count(1)
        expect(rows.nth(index)).to_have_class("seg playing")
        expect(loc(".seg.playing")).to_have_count(1)

    expect(audio).to_have_js_property("duration", 42)
    before = loc(".seg textarea").evaluate_all("items=>items.map(i=>i.offsetTop)")
    slider.click()
    assert abs(audio.evaluate("e=>e.currentTime") - 21) < 0.15
    active(3)
    slider.press("Home")
    active(0)
    # Test the half-open boundary with a paused seek in either direction.
    for time_s, index in [(7, 1), (6.99, 0), (21, 3), (14, 2), (6.75, 0)]:
        audio.evaluate("(a,t)=>{a.currentTime=t}", time_s)
        active(index)
    loc("#speed").select_option("2")
    play.click()
    expect(play).to_have_attribute("aria-label", "Пауза")
    # Measure the audio position on the frame that first marks the next cue.
    transition = page.evaluate("""async () => {
      const player = document.getElementById('player');
      for(let frame=0;frame<150;frame++){
        await new Promise(requestAnimationFrame);
        if(document.querySelectorAll('.seg')[1].classList.contains('playing'))
          return player.currentTime;
      }
      return -1;
    }""")
    assert 7 <= transition < 7.35
    active(1)
    play.click()
    expect(play).to_have_attribute("aria-label", "Слушать")
    assert audio.evaluate("e=>e.paused")
    active(1)
    assert loc(".seg textarea").evaluate_all("items=>items.map(i=>i.offsetTop)") == before
    shot("playing")
    loc(".seg button").nth(4).click()
    active(4)
    play.click()
    audio.evaluate("e=>{e.currentTime=34}")
    expect(loc(".seg.playing")).to_have_count(0)
    audio.evaluate("e=>{e.currentTime=41.8}")
    active(5)
    play.click()
    expect(audio).to_have_js_property("ended", True)
    expect(loc(".seg.playing")).to_have_count(0)
    page.emulate_media(reduced_motion="reduce")
    slider.press("Home")
    active(0)
    loc("#volume").hover()
    expect(loc("#level")).to_be_visible()
    assert page.evaluate("""() => ['.volumePanel', '.seg.playing', '#play', '#new'].every(
      sel => getComputedStyle(document.querySelector(sel)).transitionDuration==='0s')""")
    assert page.evaluate("getComputedStyle(document.querySelector('#play svg')).animationName==='none'")
    page.keyboard.press("Escape")
    expect(loc("#sound")).to_be_hidden()
    for _ in range(2):
        loc("#theme").click()
        assert not page.evaluate(
            "document.getAnimations().some(a => ['bloom','fold'].includes(a.animationName))"
        )
    page.emulate_media(reduced_motion="no-preference")


def check_theme(page, shot, dark):
    expect(page.locator("#play")).to_be_visible()
    # Pause the decoration and operate the actual player mid-transition.
    page.locator("#theme").click()
    assert page.locator("html").evaluate("el=>el.classList.contains('dark')") == dark
    name = page.evaluate("""() => {
        const motion = document.getAnimations().find(a => ["bloom","fold"].includes(a.animationName));
        if (!motion) return null;
        motion.pause();
        motion.currentTime = motion.effect.getTiming().duration * (motion.animationName==="fold" ? .56 : .26);
        return motion.animationName;
    }""")
    assert name == ("bloom" if dark else "fold")
    shot("bloom-in" if dark else "bloom-out")
    page.locator("#play").click()
    expect(page.locator("#player")).to_have_js_property("paused", False)
    page.locator("#play").click()
    expect(page.locator("#player")).to_have_js_property("paused", True)
    page.evaluate("""() => document.getAnimations()
      .filter(a => ["bloom","fold"].includes(a.animationName)).forEach(a => a.finish())""")
    expect(page.locator("html")).to_have_class("dark" if dark else "")


def check_touch(browser, url):
    context = browser.new_context(has_touch=True, viewport={"width": 375, "height": 730})
    try:
        context.route(
            "**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort()
        )
        page = context.new_page()
        page.set_default_timeout(5000)
        page.goto(url)
        assert page.evaluate("matchMedia('(hover:none)').matches")
        page.locator(".jobrow").first.tap()
        volume = page.locator("#volume")
        volume.tap()
        level = page.locator("#level")
        expect(level).to_be_visible()
        level.tap()
        assert 0.45 <= page.locator("#player").evaluate("e=>e.volume") <= 0.55
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#position").tap()
        expect(level).to_be_hidden()
        volume.tap()
        expect(level).to_be_visible()
        volume.tap()
        expect(level).to_be_hidden()
    finally:
        context.close()


def test_studio_ui(tmp_path, media):
    chromium = os.environ.get("STUDIO_CHROMIUM")
    if not chromium:
        pytest.skip("Set STUDIO_CHROMIUM to a compatible Chromium executable")
    s = Settings(data=tmp_path / "data", model=tmp_path / "missing.bin", backend="cpu")
    config = tmp_path / "test.json"
    config.write_text(s.model_dump_json(), encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "studio", "start", "--port", str(port), "--parent-pipe"],
        cwd=ROOT,
        env={**os.environ, "STUDIO_CONFIG": str(config)},
        stdin=subprocess.PIPE,
    )
    try:
        with httpx.Client(base_url=url, trust_env=False) as client:
            for _ in range(150):
                try:
                    if client.get("/api/v1/health").is_success:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("studio start timed out")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=chromium,
                args=["--disable-background-networking", "--disable-component-update"],
            )
            context = browser.new_context(viewport={"width": 1280, "height": 820}, color_scheme="light")
            context.route(
                "**/*",
                lambda route: (
                    route.continue_() if route.request.url.startswith(url + "/") else route.abort()
                ),
            )
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.set_default_timeout(6000)
            page.goto(url)

            def shot(name):
                if os.getenv("STUDIO_TEST_SHOTS"):
                    page.screenshot(path=str(Path(os.environ["STUDIO_TEST_SHOTS"]) / (name + ".png")))

            loc = page.locator
            expect(loc("#detail")).to_have_class("empty")
            shot("empty")
            loc("#new").click()
            shot("dialog")
            page.keyboard.press("Escape")
            page.evaluate("""() => {
                const data = new DataTransfer();
                data.items.add(new File(["test"], "тест.wav"));
                window.dispatchEvent(new DragEvent("drop",{dataTransfer:data}));
            }""")
            expect(loc("#chosen")).to_have_text("тест.wav")
            page.keyboard.press("Escape")
            seed(s, media)
            page.reload()
            expect(loc("#name")).to_have_text("Как работает внимание.wav")
            shot("editor")
            loc("#system").click()
            expect(loc("#metrics")).to_contain_text(
                page.request.get(url + "/api/v1/openapi.json").json()["info"]["version"]
            )
            page.keyboard.press("Escape")
            check_volume(page, shot)
            check_playback(page, shot)
            check_touch(browser, url)
            check_movie(page, shot)
            loc("#next").click()
            expect(loc("#count")).to_have_text("51–61")
            loc("#prev").click()
            expect(loc("#count")).to_have_text("1–50")
            loc("#filter").fill("сЕмИнАр 60")
            expect(loc(".jobrow")).to_have_count(1)
            loc(".jobrow").first.click()
            expect(loc("#name")).to_have_text("Семинар 60.wav")
            loc("#filter").fill("Несуществующая запись")
            expect(loc("#reset")).to_be_visible()
            loc("#reset").click()
            expect(loc(".jobrow")).to_have_count(50)
            page.keyboard.press("Control+f")
            expect(loc("#find")).to_be_focused()
            loc("#find").fill("ВНИМАНИЕ")
            expect(loc("#hits")).to_have_text("1 / 2")
            loc("#only").click()
            expect(loc(".seg:visible")).to_have_count(2)
            loc("#later").click()
            expect(loc("#hits")).to_have_text("2 / 2")
            expect(loc("textarea").nth(3)).to_be_focused()
            page.keyboard.press("Shift+F3")
            expect(loc("textarea").first).to_be_focused()
            loc("#find").fill(".*")
            expect(loc("#hits")).to_have_text("Нет совпадений")
            loc("#find").fill("")
            expect(loc(".seg:visible")).to_have_count(6)
            loc("#volume").click()
            loc("#level").press("Home")
            expect(loc("#volumeValue")).to_have_text("0%")
            page.keyboard.press("Escape")
            loc("#speed").select_option("1.5")
            loc(".seg button").nth(2).click()
            expect(loc(".seg").nth(2)).to_have_attribute("aria-current", "time")
            expect(loc(".seg").nth(2)).to_have_class("seg playing")
            loc("#play").click()
            assert loc("#player").evaluate("e=>e.playbackRate") == 1.5
            loc("textarea").first.fill("Изменённый текст")
            expect(loc("#export")).to_have_attribute("aria-disabled", "true")
            loc(".jobrow").first.click()
            expect(loc("#confirm")).to_be_visible()
            page.keyboard.press("Escape")
            expect(loc("textarea").first).to_have_value("Изменённый текст")
            loc("#undo").click()
            loc("#accept").click()
            expect(loc("#save")).to_be_disabled()
            loc("textarea").first.fill("Текст после обновления")
            page.keyboard.press("Control+s")
            expect(loc("#notice")).to_have_text("Правки сохранены")
            for fmt in ["TXT", "SRT", "VTT", "MD", "DOCX", "JSON"]:
                loc("#format").select_option(fmt)
                with page.expect_download() as pending:
                    loc("#export").click()
                file = pending.value
                assert file.suggested_filename.endswith("." + fmt.lower())
                assert file.path().stat().st_size > 0
                if fmt != "DOCX":
                    assert "Текст после обновления" in file.path().read_text("utf-8")
            context.grant_permissions(["clipboard-write", "clipboard-read"], origin=url)
            loc("#copy").click()
            expect(loc("#notice")).to_have_text("Текст скопирован")
            check_theme(page, shot, True)
            shot("dark")
            assert "Текст после обновления" in page.evaluate("navigator.clipboard.readText()")
            # Simulate a browser policy denying programmatic clipboard writes.
            page.evaluate(
                "Object.defineProperty(navigator, 'clipboard', {value:{writeText:async()=>{throw new Error('denied')}}})"
            )
            loc("#copy").click()
            expect(loc("#manualCopy")).to_be_visible()
            assert loc("#copyText").input_value().startswith("Текст после обновления")
            page.keyboard.press("Escape")
            page.reload()
            expect(loc("html")).to_have_class("dark")
            check_theme(page, shot, False)
            for width in [1024, 851, 768, 375, 320]:
                page.set_viewport_size({"width": width, "height": 740})
                if width <= 850:
                    loc(".jobrow").first.click()
                expect(loc("#editor")).to_be_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert loc("#editor").evaluate("e=>e.scrollWidth<=e.clientWidth")
                shot("editor" + str(width))
                if width <= 850:
                    loc("#back").click()
                    expect(loc("#jobs")).to_be_visible()
                    shot("list" + str(width))
            page.set_viewport_size({"width": 640, "height": 400})
            loc(".jobrow").first.click()
            expect(loc("#editor")).to_be_visible()
            assert loc("#editor").evaluate("e=>e.scrollWidth<=e.clientWidth")
            loc("#back").click()
            loc('[data-group="other"]').click()
            expect(loc(".jobrow")).to_have_count(1)
            loc(".jobrow").first.click()
            expect(loc("#issue")).to_contain_text("FFprobe")
            loc("#remove").click()
            loc("#accept").click()
            expect(loc("#reset")).to_be_visible()
            assert not errors, errors
            browser.close()
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=35)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise
