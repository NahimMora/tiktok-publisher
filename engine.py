import asyncio
import re
import subprocess
import tempfile
import time
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import unquote, urlparse

from playwright.async_api import Error, async_playwright

from plataforma import BROWSER_NAME, browser_channel
from upload import mp4_duration

COVER_SECONDS = 2


BASE = "https://www.tiktok.com"
LOGIN = f"{BASE}/login"
UPLOAD = f"{BASE}/tiktokstudio/upload?lang=en"
CONTENT = f"{BASE}/tiktokstudio/content?lang=en"
ACCOUNT = re.compile(r"^/@([\w.]{1,30})/?$")
VIDEO = re.compile(r"^/@([\w.]{1,30})/video/(\d{12,25})/?$")
CHALLENGE = 'iframe[src*="captcha"], iframe[src*="challenge"], [id*="captcha-verify"], [class*="captcha_verify_container"]'


class TikTokError(Exception):
    def __init__(self, message, state="error"):
        super().__init__(message)
        self.state = state


class Studio:
    def __init__(self, profile):
        self.profile = profile

    @asynccontextmanager
    async def browser(self):
        async with async_playwright() as playwright:
            ctx = await playwright.chromium.launch_persistent_context(
                self.profile, channel=browser_channel(), headless=False, locale="en-US",
                timeout=25_000,
            )
            ctx.set_default_timeout(12_000)
            try:
                yield ctx, ctx.pages[0] if ctx.pages else await ctx.new_page()
            finally:
                try:
                    await ctx.close()
                except Error:
                    pass

    @staticmethod
    async def navigate(page, url):
        response = await page.goto(url, wait_until="domcontentloaded", timeout=25_000)
        if response and response.status in (403, 429):
            raise TikTokError("TikTok bloqueó el acceso por un momento. Esperá unos minutos y volvé a conectar TikTok.", "verification")
        if response and response.status >= 400:
            raise TikTokError("TikTok no respondió bien. Probá de nuevo en unos minutos.")

    @staticmethod
    async def username(page):
        owned = page.locator(
            'a[data-e2e="nav-profile"], [data-e2e="profile-icon"] a, a[data-e2e="profile-icon"]'
        ).or_(page.get_by_role("link", name=re.compile(r"^(View profile|Ver perfil)$", re.I)))
        avatar = page.locator('[data-e2e="profile-icon"]').first
        if not await owned.count() and await avatar.is_visible():
            try:
                await avatar.hover(timeout=2000)
            except Error:
                pass
        for path in await owned.evaluate_all("(items) => items.map(item => item.href).filter(Boolean)"):
            parsed = urlparse(path)
            match = ACCOUNT.fullmatch(unquote(parsed.path))
            if parsed.hostname == "www.tiktok.com" and match:
                return match[1]
        return None

    @staticmethod
    async def has_session(ctx):
        return any(c["name"] == "sessionid" and c["value"] for c in await ctx.cookies(BASE))

    @staticmethod
    async def avatar(page):
        image = page.locator('[data-e2e="profile-icon"] img, img[data-e2e="profile-icon"]').first
        try:
            if not await image.is_visible():
                return None
            box = await image.bounding_box(timeout=1200)
            if box and 8 <= box["width"] <= 128 and 8 <= box["height"] <= 128:
                return await image.screenshot(timeout=1200)
        except Error:
            return None
        return None

    @staticmethod
    async def challenge(page):
        return await page.locator(CHALLENGE).first.is_visible() or await page.get_by_text(
            re.compile(r"verify to continue|security verification|verificación de seguridad", re.I)
        ).first.is_visible()

    @staticmethod
    async def restricted(page):
        return await page.get_by_text(re.compile(
            r"temporarily blocked|account (is )?(suspended|restricted)|"
            r"no longer (able|allowed) to post|posting (is )?(restricted|disabled)|"
            r"cuenta suspendida|no puedes publicar", re.I
        )).first.is_visible()

    async def login(self, update):
        async with self.browser() as (ctx, page):
            await self.navigate(page, BASE if await self.has_session(ctx) else LOGIN)
            checked_home = False
            for _ in range(180):
                if await self.challenge(page):
                    update("verification", "Completá la verificación en la ventana de TikTok.")
                elif await self.has_session(ctx) and "/login" not in urlparse(page.url).path:
                    handle = await self.username(page)
                    if handle:
                        return handle, await self.avatar(page)
                    if not checked_home and urlparse(page.url).path != "/":
                        await self.navigate(page, BASE)
                        checked_home = True
                    update("authenticating", "Buscando el nombre de la cuenta.")
                else:
                    update("authenticating", "Iniciá sesión en la ventana de TikTok.")
                await asyncio.sleep(2)
        raise TikTokError("Pasó mucho tiempo sin iniciar sesión. Tocá Conectar TikTok para intentarlo de nuevo.")

    async def check(self, ctx, page):
        if not await self.has_session(ctx):
            raise TikTokError("TikTok cerró la sesión. Volvé a conectar TikTok.", "expired")
        if await self.challenge(page):
            raise TikTokError("TikTok pidió una verificación de seguridad. Volvé a conectar TikTok y completala.", "verification")
        if await self.restricted(page):
            raise TikTokError("TikTok está limitando las publicaciones de esta cuenta. Esperá antes de seguir.", "verification")
        if "/login" in urlparse(page.url).path:
            raise TikTokError("TikTok cerró la sesión. Volvé a conectar TikTok.", "expired")
        if urlparse(page.url).hostname != "www.tiktok.com":
            raise TikTokError("TikTok abrió una página inesperada. Probá de nuevo.")

    @staticmethod
    async def videos(page, handle):
        videos = {}
        for link in await page.locator('a[href*="/video/"]').evaluate_all(
            """items => items.map(a => ({url:a.href, caption:
                 (a.closest('[role=row],tr')?.innerText || a.innerText || a.title ||
                 a.querySelector('img')?.alt || '').trim()}))"""
        ):
            parsed = urlparse(link["url"])
            match = VIDEO.fullmatch(unquote(parsed.path))
            if parsed.hostname == "www.tiktok.com" and match and match[1].casefold() == handle.casefold():
                videos[match[2]] = (BASE + parsed.path, link["caption"])
        return videos

    @staticmethod
    def caption_words(caption):
        return " ".join(re.findall(r"\w+", caption.casefold()))

    @staticmethod
    async def published_description(page, video_id):
        return await page.evaluate("""id => {
            const root = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__') ||
                         document.getElementById('SIGI_STATE');
            if (!root) return null;
            let value;
            try { value = JSON.parse(root.textContent); } catch { return null; }
            const stack = [value];
            for (let n=0; stack.length && n<50000; n++) {
                const item = stack.pop();
                if (!item || typeof item !== 'object') continue;
                if (String(item.id) === id && typeof item.desc === 'string' && item.video) return item.desc;
                for (const child of Object.values(item)) {
                    if (child && typeof child === 'object') stack.push(child);
                }
            }
            return null;
        }""", video_id)

    @staticmethod
    async def enter_caption(page, editor, caption):
        if await editor.evaluate("(node) => node.matches('textarea,input')"):
            await editor.fill(caption)
            actual = await editor.input_value()
        else:
            await editor.click()
            await editor.press("Control+a")
            await editor.press("Backspace")
            lines = caption.replace("\r\n", "\n").split("\n")
            for index, line in enumerate(lines):
                if index:
                    await page.keyboard.press("Enter")
                if line:
                    await page.keyboard.insert_text(line)
            actual = await editor.inner_text()
        if " ".join(actual.split()) != " ".join(caption.split()):
            raise TikTokError("TikTok no aceptó bien la descripción. Probá de nuevo.")

    async def verify_detail(self, ctx, url, caption):
        words = self.caption_words(caption)
        if not words:
            return False
        page = await ctx.new_page()
        try:
            await self.navigate(page, url)
            if urlparse(page.url).path != urlparse(url).path:
                return False
            video_id = urlparse(url).path.rsplit("/", 1)[-1]
            for _ in range(5):
                try:
                    embedded = await self.published_description(page, video_id)
                except Error:
                    await asyncio.sleep(1)
                    continue
                if embedded is not None:
                    return " ".join(embedded.split()) == " ".join(caption.split())
                metadata = await page.locator(
                    "meta[property='og:description'],meta[name='description']"
                ).evaluate_all("(nodes) => nodes.map(node => node.content)")
                displayed = await page.locator(
                    '[data-e2e="video-desc"], [data-e2e="browse-video-desc"]'
                ).all_text_contents()
                if any(f" {words} " in f" {self.caption_words(text)} " for text in [*displayed, *metadata]):
                    return True
                await asyncio.sleep(1)
            return False
        finally:
            await page.close()

    async def privacy(self, page, requested):
        combo = page.locator('[data-e2e="video_visibility_container"] [role="combobox"]').first
        options = {
            "private": r"^(Only (you|me)|Solo (tú|yo))$",
            "public": r"^(Everyone|Public|Todo el mundo|Público)$",
        }
        wanted = re.compile(options[requested], re.I)
        if not wanted.fullmatch((await combo.inner_text()).strip()):
            await combo.click()
            await page.get_by_text(wanted).last.click()
        if not wanted.fullmatch((await combo.inner_text()).strip()):
            raise TikTokError("No se pudo elegir quién puede ver el video. Probá de nuevo.")

    async def assert_account(self, ctx, page, handle):
        await self.navigate(page, BASE)
        await self.check(ctx, page)
        for _ in range(25):
            active = await self.username(page)
            if active and active.casefold() != handle.casefold():
                raise TikTokError(f"En {BROWSER_NAME} hay otra cuenta de TikTok abierta. Volvé a conectar TikTok.", "expired")
            if active:
                return
            await asyncio.sleep(1)
        raise TikTokError("No se pudo comprobar la cuenta de TikTok. Volvé a conectar TikTok.", "expired")

    async def publish(self, path, caption, privacy, handle, update):
        async with self.browser() as (ctx, page):
            return await self.publish_in(ctx, page, path, caption, privacy, handle, update)

    @staticmethod
    async def frame_label(page):
        labels = page.get_by_text(re.compile(r"^\d{1,2}:\d{2}$"))
        for index in range(await labels.count()):
            label = labels.nth(index)
            if await label.is_visible():
                minutes, seconds = (await label.inner_text()).strip().split(":")
                return int(minutes) * 60 + int(seconds)
        return None

    @staticmethod
    def extract_frame(path, seconds):
        try:
            import imageio_ffmpeg
        except ImportError:
            return None
        target = Path(tempfile.gettempdir()) / f"tp-cover-{path.stem}.jpg"
        result = subprocess.run(
            [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-ss", str(seconds), "-i", str(path),
             "-frames:v", "1", "-q:v", "2", str(target)],
            capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return target if result.returncode == 0 and target.is_file() else None

    async def set_cover(self, page, path, seconds=COVER_SECONDS):
        """Elige como portada el fotograma del segundo indicado. Devuelve True si quedó aplicado."""
        duration = mp4_duration(path)
        if not duration or duration < seconds + 0.3:
            return False
        container = page.locator('[data-e2e="cover_container"]').first
        image = container.locator("img").first
        await image.wait_for(state="visible", timeout=180_000)
        before = await image.get_attribute("src")
        await container.get_by_text(re.compile(r"^(Edit cover|Editar portada)$", re.I)).first.click()
        save = page.get_by_role("button", name=re.compile(r"^(Save|Guardar)$", re.I)).last
        await save.wait_for(state="visible", timeout=20_000)
        applied = False
        strip = page.locator(".FramePicker__canvas").first
        try:
            await strip.wait_for(state="visible", timeout=20_000)
            await page.wait_for_timeout(1500)
            box = await strip.bounding_box()
            x = box["width"] * seconds / duration
            for _ in range(4):
                await strip.click(position={"x": max(1, min(box["width"] - 1, x)), "y": box["height"] / 2})
                await page.wait_for_timeout(700)
                shown = await self.frame_label(page)
                if shown is None or shown == seconds:
                    applied = True
                    break
                x += (seconds - shown) * box["width"] / duration
        except Error:
            applied = False
        if not applied:
            frame = await asyncio.to_thread(self.extract_frame, path, seconds)
            if frame:
                try:
                    await page.locator('.ImageUpload__uploadArea input[type="file"], input[type="file"][accept*="image"]').first.set_input_files(str(frame))
                    await page.wait_for_timeout(2500)
                    applied = True
                finally:
                    frame.unlink(missing_ok=True)
        if not applied:
            await page.get_by_role("button", name=re.compile(r"^(Cancel|Cancelar)$", re.I)).last.click()
            return False
        await save.click()
        await save.wait_for(state="hidden", timeout=20_000)
        for _ in range(20):
            if await image.get_attribute("src") != before:
                return True
            await page.wait_for_timeout(500)
        return False

    @staticmethod
    async def wait_uploaded(page):
        done = page.get_by_text(re.compile(r"^(Uploaded|Subido|Cargado)\b", re.I)).first
        try:
            await done.wait_for(state="visible", timeout=300_000)
        except Error:
            pass

    async def publish_in(self, ctx, page, path, caption, privacy, handle, update, allow_duplicate=False,
                         timings=None, dry_run=False):
        timings = {} if timings is None else timings
        started = time.monotonic()
        update("validating")
        await self.navigate(page, CONTENT)
        await self.check(ctx, page)
        try:
            await page.locator('a[href*="/video/"]').first.wait_for(state="attached", timeout=25_000)
        except Error:
            pass
        before = await self.videos(page, handle)
        if not before:
            await self.assert_account(ctx, page, handle)
        normalized = " ".join(caption.split())
        if not allow_duplicate and normalized and any(normalized in " ".join(text.split()) for _, text in before.values()):
            raise TikTokError("En TikTok ya hay un video con esta misma descripción.", "duplicate")
        await self.navigate(page, UPLOAD)
        await self.check(ctx, page)
        timings["prepare"] = round(time.monotonic() - started, 1)
        file_input = page.locator('input[type="file"]').first
        upload_started = time.monotonic()
        await file_input.set_input_files(str(path), timeout=80_000)
        update("uploading")
        editor = page.locator(
            '[contenteditable="true"][role="combobox"], [contenteditable="true"][role="textbox"]'
        ).first
        await editor.wait_for(state="visible", timeout=180_000)
        await self.wait_uploaded(page)
        upload_seconds = time.monotonic() - upload_started
        timings["upload"] = round(upload_seconds, 1)
        timings["mb"] = round(path.stat().st_size / 1_000_000, 1)
        timings["mbps"] = round(path.stat().st_size * 8 / 1_000_000 / max(upload_seconds, 0.1), 1)
        await self.check(ctx, page)
        await self.privacy(page, privacy)
        mark = time.monotonic()
        try:
            timings["cover"] = await self.set_cover(page, path)
        except Error:
            timings["cover"] = False
            cancel = page.get_by_role("button", name=re.compile(r"^(Cancel|Cancelar)$", re.I)).last
            if await cancel.is_visible():
                await cancel.click()
        post = page.locator('button[data-e2e="post_video_button"]').first
        onboarding = page.get_by_role("button", name=re.compile(r"^(Got it|Entendido)$", re.I)).first
        if await onboarding.is_visible():
            await self.check(ctx, page)
            await onboarding.click(timeout=4000)
        await self.enter_caption(page, editor, caption)
        timings["edit"] = round(time.monotonic() - mark, 1)
        mark = time.monotonic()
        await post.click(trial=True, timeout=180_000)
        timings["checks"] = round(time.monotonic() - mark, 1)
        await self.check(ctx, page)
        if dry_run:
            timings["total"] = round(time.monotonic() - started, 1)
            return None, None
        tiktok_started = time.monotonic()
        update("processing")
        await post.click()
        update("verifying")
        confirmed = False
        confirmed_dialog = False
        listing = None
        inspected = set()
        for attempt in range(30):
            await self.check(ctx, page)
            final = page.get_by_role("dialog").get_by_role(
                "button", name=re.compile(r"^(Post now|Publicar ahora)$", re.I)
            ).first
            if not confirmed_dialog and await final.is_visible():
                confirmed_dialog = True
                await final.click(timeout=8000)
            notice = page.get_by_text(re.compile(
                r"^(Video published|Your video has been (published|posted)|Video publicado|Tu video se publicó)[.!]?$", re.I
            )).first
            confirmed = confirmed or await notice.is_visible()
            if listing is None and attempt >= 4 and "/tiktokstudio/content" not in urlparse(page.url).path:
                listing = await ctx.new_page()
                await self.navigate(listing, CONTENT)
            if listing is not None and attempt in (10, 18, 25):
                await self.navigate(listing, CONTENT)
            results = page if "/tiktokstudio/content" in urlparse(page.url).path else listing
            if results and (before or confirmed):
                await self.check(ctx, results)
                for video_id, (url, text) in (await self.videos(results, handle)).items():
                    if video_id in before or not normalized:
                        continue
                    if normalized in " ".join(text.split()):
                        timings["tiktok"] = round(time.monotonic() - tiktok_started, 1)
                        timings["total"] = round(time.monotonic() - started, 1)
                        return video_id, url
                    if video_id not in inspected and len(inspected) < 4:
                        inspected.add(video_id)
                        try:
                            if await self.verify_detail(ctx, url, caption):
                                timings["tiktok"] = round(time.monotonic() - tiktok_started, 1)
                                timings["total"] = round(time.monotonic() - started, 1)
                                return video_id, url
                        except (Error, TikTokError):
                            pass
            await asyncio.sleep(2)
        raise TikTokError("TikTok no confirmó la publicación a tiempo.", "pending")
