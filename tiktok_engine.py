import asyncio
import json
import os
import random
import shutil
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from playwright.async_api import async_playwright, BrowserContext, Locator, Page

from gpm_client import extract_product_id


@dataclass
class JobSettings:
    profile_id: str
    video_paths: List[str] = field(default_factory=list)
    video_folder: str = ""
    v_limit: int = 5
    post_mode: str = "post_now"  # post_now | schedule | draft
    schedule_mode: str = "auto"  # auto | custom
    schedule_date: str = ""  # YYYY-MM-DD when schedule_mode == custom
    schedule_time: str = "20:00"  # HH:MM when schedule_mode == custom
    schedule_start_time: str = "AUTO"  # fallback combined string AUTO or YYYY-MM-DD HH:mm
    schedule_gap_minutes: int = 120

    # TikTok Studio "Cài đặt" fields (matching screenshot)
    visibility: str = "Mọi người"  # "Mọi người" | "Bạn bè" | "Chỉ mình tôi"
    high_quality: bool = True  # Nội dung tải lên chất lượng cao (HD)
    allow_comment: bool = True  # Cho phép người dùng: Bình luận
    allow_reuse: bool = True  # Cho phép người dùng: Sử dụng lại nội dung
    content_disclosure: bool = False  # Khai báo nội dung bài đăng
    disclosure_your_brand: bool = True  # Thương hiệu của bạn (khi bật Khai báo)
    disclosure_branded: bool = False  # Nội dung được tài trợ (khi bật Khai báo)
    aigc_label: bool = False  # Nội dung do AI tạo (Add this label for aigc)
    audience_18_plus: bool = False  # Kiểm soát khán giả (18+)

    caption_text: str = "Sản phẩm tiện ích chất lượng cao, giá siêu hời! #review #tiktokshop #xuhuong "
    anti_bot_mode: bool = True
    warmup_min_ms: int = 5000
    warmup_max_ms: int = 12000
    action_delay_min_ms: int = 1200
    action_delay_max_ms: int = 2800
    typing_delay_ms: int = 35
    post_delay_min_ms: int = 15000
    post_delay_max_ms: int = 35000
    cookie_file: str = ""
    use_cookie_login: bool = False
    auto_backup_cookie: bool = True
    move_uploaded: bool = True
    uploaded_folder: str = r"F:\Video OutPut SkillAutoVeo\uploaded_videos"
    close_browser_after: bool = False
    remote_debugging_port: Optional[int] = None


def resolve_base_schedule_str(
    schedule_mode: str = "auto",
    schedule_date: str = "",
    schedule_time: str = "",
    schedule_start_time: str = "AUTO",
) -> str:
    if schedule_mode == "custom" and schedule_date and schedule_time:
        return f"{schedule_date.strip()} {schedule_time.strip()}"
    return (schedule_start_time or "AUTO").strip()


def compute_schedule_slot(base_str: str, index: int, gap_minutes: int) -> datetime:
    now = datetime.now()
    b = (base_str or "").strip()
    if not b or b.upper() == "AUTO":
        base_dt = now + timedelta(minutes=30)
    else:
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%d/%m/%Y %H:%M"):
            try:
                parsed = datetime.strptime(b, fmt)
                break
            except ValueError:
                continue
        base_dt = parsed if parsed else (now + timedelta(minutes=30))

    target = base_dt + timedelta(minutes=max(0, index) * max(5, gap_minutes))
    min_allowed = now + timedelta(minutes=20)
    if target < min_allowed:
        target = min_allowed

    rem = target.minute % 5
    if rem != 0:
        target = target + timedelta(minutes=(5 - rem))
    return target.replace(second=0, microsecond=0)


def normalize_cookies_for_playwright(raw_cookies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for c in raw_cookies:
        if not c.get("name") or "value" not in c:
            continue
        item: Dict[str, Any] = {
            "name": str(c["name"]),
            "value": str(c["value"]),
            "domain": c.get("domain") or ".tiktok.com",
            "path": c.get("path") or "/",
            "httpOnly": bool(c.get("httpOnly", False)),
            "secure": bool(c.get("secure", True)),
        }
        exp = c.get("expires") or c.get("expirationDate")
        if isinstance(exp, (int, float)) and exp > 0:
            item["expires"] = float(exp)
        ss = str(c.get("sameSite", "")).lower()
        if ss in ("none", "no_restriction"):
            item["sameSite"] = "None"
            item["secure"] = True
        elif ss == "strict":
            item["sameSite"] = "Strict"
        elif ss == "lax":
            item["sameSite"] = "Lax"
        cleaned.append(item)
    return cleaned


class CancelledJobError(Exception):
    pass


class TikTokUploadRunner:
    def __init__(
        self,
        log_fn: Callable[[str, str], None],
        progress_fn: Callable[[int, int, str], None],
        stop_event: asyncio.Event,
    ):
        self.log = log_fn
        self.set_progress = progress_fn
        self.stop_event = stop_event
        self._last_mouse_x = 500.0
        self._last_mouse_y = 360.0

    def _check_stop(self) -> None:
        if self.stop_event.is_set():
            raise CancelledJobError("Đã dừng tiến trình theo yêu cầu của người dùng.")

    async def sleep_ms(self, min_ms: int, max_ms: Optional[int] = None) -> None:
        self._check_stop()
        hi = max(min_ms, max_ms if max_ms is not None else min_ms)
        total = random.uniform(max(50, min_ms), max(50, hi)) / 1000.0
        end_t = asyncio.get_event_loop().time() + total
        while True:
            self._check_stop()
            rem = end_t - asyncio.get_event_loop().time()
            if rem <= 0:
                break
            await asyncio.sleep(min(0.25, rem))

    async def move_and_click_box(self, page: Page, box: Dict[str, float], cfg: JobSettings, post_pause: bool = True) -> None:
        tx = box["x"] + box["width"] * random.uniform(0.32, 0.68)
        ty = box["y"] + box["height"] * random.uniform(0.32, 0.68)
        if cfg.anti_bot_mode:
            steps = random.randint(8, 16)
            ctrl_x = (self._last_mouse_x + tx) / 2 + random.uniform(-45, 45)
            ctrl_y = (self._last_mouse_y + ty) / 2 + random.uniform(-35, 35)
            for s in range(1, steps + 1):
                t = s / steps
                x = (1 - t) ** 2 * self._last_mouse_x + 2 * (1 - t) * t * ctrl_x + t ** 2 * tx
                y = (1 - t) ** 2 * self._last_mouse_y + 2 * (1 - t) * t * ctrl_y + t ** 2 * ty
                await page.mouse.move(x, y)
                await asyncio.sleep(random.uniform(0.008, 0.022))
            self._last_mouse_x, self._last_mouse_y = tx, ty
            await self.sleep_ms(180, 420)
        await page.mouse.click(tx, ty)
        if post_pause:
            await self.sleep_ms(cfg.action_delay_min_ms, cfg.action_delay_max_ms)

    async def human_click(
        self,
        page: Page,
        locator: Locator,
        cfg: JobSettings,
        timeout_ms: int = 15000,
        post_pause: bool = True,
    ) -> None:
        self._check_stop()
        await locator.wait_for(state="visible", timeout=timeout_ms)
        try:
            await locator.scroll_into_view_if_needed(timeout=4000)
        except Exception:
            pass

        if cfg.anti_bot_mode:
            box = await locator.bounding_box()
            if box and box["width"] > 4 and box["height"] > 4:
                await self.move_and_click_box(page, box, cfg, post_pause=post_pause)
                return
        await locator.click(timeout=timeout_ms)
        if post_pause:
            await self.sleep_ms(cfg.action_delay_min_ms, cfg.action_delay_max_ms)

    async def human_type(
        self,
        page: Page,
        locator: Locator,
        text: str,
        cfg: JobSettings,
        clear_first: bool = True,
    ) -> None:
        self._check_stop()
        await self.human_click(page, locator, cfg, post_pause=False)
        await self.sleep_ms(220, 450)
        if clear_first:
            await page.keyboard.press("Control+A")
            await self.sleep_ms(150, 320)
            await page.keyboard.press("Backspace")
            await self.sleep_ms(250, 500)

        base_delay = max(10, cfg.typing_delay_ms)
        for ch in text:
            self._check_stop()
            jitter = int(random.uniform(base_delay * 0.65, base_delay * 1.45))
            await page.keyboard.type(ch, delay=jitter)
            if ch in (" ", ",", "!", "#") and cfg.anti_bot_mode:
                await asyncio.sleep(random.uniform(0.04, 0.14))

    async def export_cookies(self, context: BrowserContext, cookie_file: str) -> int:
        cookies = await context.cookies(["https://www.tiktok.com", "https://shop.tiktok.com"])
        out = Path(cookie_file)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")
        return len(cookies)

    async def import_cookies(self, context: BrowserContext, cookie_file: str) -> int:
        p = Path(cookie_file)
        if not p.exists():
            raise FileNotFoundError(f"Không tìm thấy file cookie: {cookie_file}")
        raw = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError("Định dạng file cookie không hợp lệ (cần mảng JSON).")
        cleaned = normalize_cookies_for_playwright(raw)
        if cleaned:
            await context.add_cookies(cleaned)
        return len(cleaned)

    async def _set_switch_by_label(self, page: Page, label_text: str, target_checked: bool, cfg: JobSettings) -> None:
        """Locate a TikTok Studio Switch/Checkbox row by its Vietnamese label and set its state accurately."""
        self._check_stop()
        info = await page.evaluate(
            """(labelText) => {
                const norm = s => (s || '').replace(/\\s+/g, ' ').trim();
                const candidates = Array.from(document.querySelectorAll('span, div, label, p'))
                    .filter(el => el.offsetParent !== null && norm(el.textContent) === labelText);
                for (const el of candidates) {
                    let cur = el;
                    for (let depth = 0; depth < 5 && cur; depth++) {
                        const inputs = Array.from(cur.querySelectorAll('input[type="checkbox"]'));
                        if (inputs.length === 1) {
                            const inp = inputs[0];
                            const targetEl = inp.closest('label, [class*="Switch"], [class*="Checkbox"]') || inp.parentElement || inp;
                            targetEl.scrollIntoView({ block: 'center' });
                            const r = targetEl.getBoundingClientRect();
                            return {
                                found: true,
                                checked: !!inp.checked,
                                box: { x: r.x, y: r.y, width: r.width, height: r.height }
                            };
                        }
                        cur = cur.parentElement;
                    }
                }
                return { found: false };
            }""",
            label_text,
        )
        if not info.get("found"):
            self.log("warning", f"Không tìm thấy mục cài đặt '{label_text}' trên trang.")
            return

        if bool(info["checked"]) != bool(target_checked):
            await self.sleep_ms(250, 500)
            box = info["box"]
            if box["width"] > 2 and box["height"] > 2:
                await self.move_and_click_box(page, box, cfg, post_pause=False)
                await self.sleep_ms(600, 1100)
                # Handle optional one-time TikTok confirmation dialog (e.g. Bật / Xác nhận / Đồng ý)
                confirm_btn = page.locator(
                    'xpath=//div[@role="dialog"]//button[normalize-space(.)="Bật" or normalize-space(.)="Xác nhận" or normalize-space(.)="Đồng ý" or normalize-space(.)="Turn on"]'
                )
                if await confirm_btn.count() > 0 and await confirm_btn.first.is_visible():
                    await self.human_click(page, confirm_btn.first, cfg, post_pause=False)
                    await self.sleep_ms(500, 900)
                self.log("info", f"Đã {'BẬT' if target_checked else 'TẮT'} '{label_text}'.")

    async def apply_post_settings(self, upload_page: Page, cfg: JobSettings) -> None:
        """Apply all TikTok Studio 'Cài đặt' options (Visibility, HD, Comment, Reuse, Disclosure, AIGC, 18+)."""
        self._check_stop()

        # 1. Expand "Xem thêm" if collapsed so advanced toggles (Khai báo / AIGC / 18+) are visible
        show_more = upload_page.locator('xpath=//*[self::button or self::div or self::span][normalize-space(.)="Xem thêm"]')
        if await show_more.count() > 0:
            for i in range(await show_more.count()):
                cand = show_more.nth(i)
                if await cand.is_visible():
                    try:
                        await self.human_click(upload_page, cand, cfg, post_pause=False)
                        await self.sleep_ms(500, 900)
                        break
                    except Exception:
                        pass

        # 2. Visibility ("Người có thể nhìn thấy bài đăng này": Mọi người | Bạn bè | Chỉ mình tôi)
        vis_target = (cfg.visibility or "Mọi người").strip()
        vis_btn = upload_page.locator(
            'xpath=//*[contains(normalize-space(.), "Người có thể nhìn thấy bài đăng này")]/following::button[contains(@class, "Select__trigger")][1]'
        )
        if await vis_btn.count() > 0 and await vis_btn.first.is_visible():
            current_vis = (await vis_btn.first.inner_text()).strip()
            if vis_target and vis_target not in current_vis:
                await self.human_click(upload_page, vis_btn.first, cfg, post_pause=False)
                await self.sleep_ms(500, 900)
                opt = upload_page.locator(
                    f'xpath=//*[@role="option" or contains(@class, "Select__option") or contains(@class, "TUXMenuItem")][normalize-space(.)="{vis_target}"]'
                )
                if await opt.count() > 0 and await opt.first.is_visible():
                    await self.human_click(upload_page, opt.first, cfg, post_pause=False)
                    await self.sleep_ms(400, 800)
                    self.log("info", f"Đã đặt Quyền xem bài đăng: {vis_target}")

        # 3. High quality upload ("Nội dung tải lên chất lượng cao")
        await self._set_switch_by_label(upload_page, "Nội dung tải lên chất lượng cao", cfg.high_quality, cfg)

        # 4. Allow users ("Bình luận" & "Sử dụng lại nội dung")
        await self._set_switch_by_label(upload_page, "Bình luận", cfg.allow_comment, cfg)
        await self._set_switch_by_label(upload_page, "Sử dụng lại nội dung", cfg.allow_reuse, cfg)

        # 5. Content disclosure ("Khai báo nội dung bài đăng")
        await self._set_switch_by_label(upload_page, "Khai báo nội dung bài đăng", cfg.content_disclosure, cfg)
        if cfg.content_disclosure:
            await self._set_switch_by_label(upload_page, "Thương hiệu của bạn", cfg.disclosure_your_brand, cfg)
            await self._set_switch_by_label(upload_page, "Nội dung được tài trợ", cfg.disclosure_branded, cfg)

        # 6. AI-generated content ("Nội dung do AI tạo")
        await self._set_switch_by_label(upload_page, "Nội dung do AI tạo", cfg.aigc_label, cfg)

        # 7. Audience control 18+ ("Kiểm soát khán giả")
        await self._set_switch_by_label(upload_page, "Kiểm soát khán giả", cfg.audience_18_plus, cfg)

    async def add_single_product_in_open_drawer(self, page: Page, prod_id: str, cfg: JobSettings) -> bool:
        prod_url = f"https://shop.tiktok.com/vn/pdp/{prod_id}"
        url_inp = page.locator('xpath=//input[contains(@placeholder, "Vui lòng nhập URL sản phẩm")]').first
        await self.human_type(page, url_inp, prod_url, cfg, clear_first=True)
        await self.sleep_ms(600, 1100)

        fetch_btn = page.locator('xpath=//div[contains(@class, "arco-drawer")]//button[normalize-space(.)="URL sản phẩm"]').first
        await self.human_click(page, fetch_btn, cfg, post_pause=False)
        await self.sleep_ms(2200, 3600)

        unchecked = page.locator(
            'xpath=//div[contains(@class, "arco-drawer")]//div[contains(@class, "arco-tabs-content-item-active")]'
            '//label[contains(@class, "arco-checkbox") and not(contains(@class, "arco-checkbox-checked")) and not(contains(@class, "arco-checkbox-disabled"))]'
        )
        if await unchecked.count() > 0 and await unchecked.first.is_visible():
            await self.human_click(page, unchecked.first, cfg, post_pause=False)
            await self.sleep_ms(500, 900)

        add_btn = page.locator(
            'xpath=//div[contains(@class, "arco-drawer")]//button[contains(@class, "pc_add_product") and not(contains(@class, "arco-btn-disabled"))]'
        )
        if await add_btn.count() > 0 and await add_btn.first.is_visible():
            await self.human_click(page, add_btn.first, cfg, post_pause=False)
            await self.sleep_ms(2000, 3400)
            self.log("success", f"Đã thêm sản phẩm ID {prod_id} vào Trang trưng bày.")
            return True
        else:
            self.log("info", f"Sản phẩm ID {prod_id} đã có sẵn trong Trang trưng bày (bỏ qua thêm trùng).")
            return False

    async def pre_add_showcase_batch(self, showcase_page: Page, unique_ids: List[str], cfg: JobSettings) -> None:
        if not unique_ids:
            self.log("info", "Không có mã sản phẩm cần thêm trước vào Trang trưng bày.")
            return

        self.log("info", f"Đang mở Trang trưng bày để kiểm tra/thêm trước {len(unique_ids)} sản phẩm...")
        await showcase_page.bring_to_front()
        await showcase_page.goto("https://shop.tiktok.com/streamer/showcase/product/list", wait_until="domcontentloaded", timeout=60000)
        await self.sleep_ms(3000, 4800)

        add_new_btn = showcase_page.locator('xpath=//button[normalize-space(.)="Thêm sản phẩm mới"]').first
        await self.human_click(showcase_page, add_new_btn, cfg)

        url_tab = showcase_page.locator('xpath=//div[contains(@class, "arco-drawer")]//div[@role="tab"][normalize-space(.)="URL sản phẩm"]').first
        await self.human_click(showcase_page, url_tab, cfg)

        for idx, pid in enumerate(unique_ids, start=1):
            self._check_stop()
            self.log("info", f"[Showcase {idx}/{len(unique_ids)}] Xử lý sản phẩm ID: {pid}")
            try:
                await self.add_single_product_in_open_drawer(showcase_page, pid, cfg)
            except CancelledJobError:
                raise
            except Exception as exc:
                self.log("warning", f"Không thể thêm trước sản phẩm {pid} (sẽ thử lại lúc upload): {exc}")

        cancel_btn = showcase_page.locator('xpath=//div[contains(@class, "arco-drawer")]//button[normalize-space(.)="Hủy"]')
        if await cancel_btn.count() > 0 and await cancel_btn.first.is_visible():
            await self.human_click(showcase_page, cancel_btn.first, cfg)

    async def attach_product_to_video(
        self,
        upload_page: Page,
        showcase_page: Page,
        product_id: str,
        cfg: JobSettings,
    ) -> bool:
        self.log("info", f"Đang gắn liên kết sản phẩm ID {product_id} vào video...")
        add_link_btn = upload_page.locator('xpath=//button[normalize-space(.)="Thêm"]').first
        await self.human_click(upload_page, add_link_btn, cfg)

        next_btn_1 = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Tiếp"]').first
        await self.human_click(upload_page, next_btn_1, cfg)

        showcase_tab = upload_page.locator('xpath=//button[normalize-space(.)="Trưng bày sản phẩm"]').first
        await self.human_click(upload_page, showcase_tab, cfg)

        search_inp = upload_page.locator('xpath=//input[@placeholder="Tìm kiếm sản phẩm"]').first
        await self.human_type(upload_page, search_inp, product_id, cfg, clear_first=True)
        await self.sleep_ms(500, 900)
        await upload_page.keyboard.press("Enter")
        await self.sleep_ms(1800, 3000)

        radio_loc = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//input[contains(@class, "TUXRadioStandalone-input")]')
        if await radio_loc.count() == 0:
            self.log("warning", f"Chưa thấy ID {product_id} trên danh sách Trưng bày -> chuyển qua tab Showcase thêm bổ sung ngay...")
            await showcase_page.bring_to_front()
            add_new_btn = showcase_page.locator('xpath=//button[normalize-space(.)="Thêm sản phẩm mới"]').first
            await self.human_click(showcase_page, add_new_btn, cfg)
            url_tab = showcase_page.locator('xpath=//div[contains(@class, "arco-drawer")]//div[@role="tab"][normalize-space(.)="URL sản phẩm"]').first
            await self.human_click(showcase_page, url_tab, cfg)
            await self.add_single_product_in_open_drawer(showcase_page, product_id, cfg)
            cancel_btn = showcase_page.locator('xpath=//div[contains(@class, "arco-drawer")]//button[normalize-space(.)="Hủy"]')
            if await cancel_btn.count() > 0 and await cancel_btn.first.is_visible():
                await self.human_click(showcase_page, cancel_btn.first, cfg, post_pause=False)

            await upload_page.bring_to_front()
            await self.sleep_ms(1200, 2000)
            await self.human_click(upload_page, search_inp, cfg, post_pause=False)
            await upload_page.keyboard.press("Enter")
            await self.sleep_ms(2000, 3200)

        if await radio_loc.count() > 0:
            await self.human_click(upload_page, radio_loc.first, cfg)
            next_btn_2 = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Tiếp"]').first
            await self.human_click(upload_page, next_btn_2, cfg)

            confirm_add = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Thêm"]').first
            await self.human_click(upload_page, confirm_add, cfg)
            self.log("success", f"Đã gắn thành công sản phẩm {product_id} vào video!")
            return True
        else:
            self.log("error", f"Không tìm thấy sản phẩm {product_id} sau khi thêm bổ sung -> đóng hộp thoại liên kết.")
            for _ in range(2):
                cancel_dlg = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Hủy"]')
                if await cancel_dlg.count() > 0 and await cancel_dlg.first.is_visible():
                    await cancel_dlg.first.click()
                    await self.sleep_ms(600, 1000)
            return False

    async def apply_schedule_and_submit(self, upload_page: Page, slot_dt: datetime, cfg: JobSettings) -> None:
        self.log("info", f"Đang thiết lập lịch hẹn giờ đăng: {slot_dt.strftime('%d/%m/%Y %H:%M')} (GMT+7)")
        sched_radio = upload_page.locator('xpath=//label[.//input[@name="postSchedule" and @value="schedule"]]').first
        await sched_radio.scroll_into_view_if_needed()
        await self.human_click(upload_page, sched_radio, cfg)

        date_picker = upload_page.locator('xpath=//div[@aria-label="Select date"]').first
        await date_picker.scroll_into_view_if_needed()
        await self.human_click(upload_page, date_picker, cfg, post_pause=False)
        await self.sleep_ms(700, 1200)

        day_xpath = (
            f'xpath=//button[contains(@class, "DatePicker__day") and @data-disabled="false" '
            f'and contains(@aria-label, "ngày {slot_dt.day} tháng {slot_dt.month} năm {slot_dt.year}")]'
        )
        picked_day = False
        for _ in range(12):
            day_btn = upload_page.locator(day_xpath)
            if await day_btn.count() > 0 and await day_btn.first.is_visible():
                await self.human_click(upload_page, day_btn.first, cfg, post_pause=False)
                await self.sleep_ms(600, 1000)
                picked_day = True
                break
            next_month = upload_page.locator('xpath=//button[@aria-label="Next month"]').first
            await self.human_click(upload_page, next_month, cfg, post_pause=False)
            await self.sleep_ms(450, 800)

        if not picked_day:
            raise RuntimeError(f"Không chọn được ngày hẹn {slot_dt.strftime('%d/%m/%Y')} trên lịch TikTok (lưu ý TikTok giới hạn hẹn tối đa ~10 ngày).")

        time_picker = upload_page.locator('xpath=//div[@aria-label="Select time"]').first
        await self.human_click(upload_page, time_picker, cfg, post_pause=False)
        await self.sleep_ms(700, 1200)

        hh_str = f"{slot_dt.hour:02d}"
        mm_str = f"{slot_dt.minute:02d}"

        hour_btn = upload_page.locator(f'xpath=//button[@aria-label="Hours {hh_str}"]').first
        await hour_btn.scroll_into_view_if_needed()
        await self.sleep_ms(300, 600)
        await self.human_click(upload_page, hour_btn, cfg, post_pause=False)
        await self.sleep_ms(450, 800)

        min_btn = upload_page.locator(f'xpath=//button[@aria-label="Minutes {mm_str}"]').first
        await min_btn.scroll_into_view_if_needed()
        await self.sleep_ms(300, 600)
        await self.human_click(upload_page, min_btn, cfg)

        submit_sched_btn = upload_page.locator('xpath=//button[normalize-space(.)="Lên lịch"]').first
        await submit_sched_btn.scroll_into_view_if_needed()
        await self.sleep_ms(600, 1100)
        await self.human_click(upload_page, submit_sched_btn, cfg, post_pause=False)
        await self.sleep_ms(3500, 5500)

        confirm_dlg = upload_page.locator('xpath=//div[@role="dialog"]//button[normalize-space(.)="Lên lịch" or normalize-space(.)="Đăng ngay"]')
        if await confirm_dlg.count() > 0 and await confirm_dlg.first.is_visible():
            await self.human_click(upload_page, confirm_dlg.first, cfg, post_pause=False)
            await self.sleep_ms(3000, 4500)

    async def run(self, ws_url: str, cfg: JobSettings) -> Dict[str, Any]:
        videos = list(cfg.video_paths)
        if not videos and cfg.video_folder:
            folder = Path(cfg.video_folder)
            if not folder.exists():
                raise FileNotFoundError(f"Thư mục video không tồn tại: {cfg.video_folder}")
            videos = sorted(
                str(p)
                for p in folder.iterdir()
                if p.is_file() and p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm")
            )

        if not videos:
            raise RuntimeError("Không tìm thấy file video nào để xử lý.")

        if cfg.v_limit and cfg.v_limit > 0:
            videos = videos[: cfg.v_limit]

        total = len(videos)
        self.log(
            "info",
            f"Sẵn sàng xử lý {total} video | Chế độ: {cfg.post_mode} | Quyền xem: {cfg.visibility} | AIGC: {'BẬT' if cfg.aigc_label else 'TẮT'}",
        )
        self.set_progress(0, total, "Đang kết nối trình duyệt GPM...")

        if cfg.move_uploaded and cfg.uploaded_folder:
            Path(cfg.uploaded_folder).mkdir(parents=True, exist_ok=True)

        unique_product_ids: List[str] = []
        seen_pids = set()
        for vp in videos:
            pid = extract_product_id(vp)
            if pid and pid not in seen_pids:
                seen_pids.add(pid)
                unique_product_ids.append(pid)

        base_sched_str = resolve_base_schedule_str(
            cfg.schedule_mode,
            cfg.schedule_date,
            cfg.schedule_time,
            cfg.schedule_start_time,
        )

        succeeded = 0
        failed = 0
        results: List[Dict[str, Any]] = []

        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(ws_url)
            if not browser.contexts:
                raise RuntimeError("Không tìm thấy BrowserContext trên trình duyệt GPM.")
            context = browser.contexts[0]
            pages = context.pages
            main_page = pages[0] if pages else await context.new_page()

            # Step 1: TikTok Entry, Cookie Login/Backup & Human Warm-up
            self.set_progress(0, total, "Kiểm tra phiên đăng nhập TikTok & Cookie...")
            await main_page.bring_to_front()
            await main_page.goto("https://www.tiktok.com/", wait_until="domcontentloaded", timeout=60000)
            await self.sleep_ms(2000, 3500)

            if cfg.use_cookie_login and cfg.cookie_file:
                n_imp = await self.import_cookies(context, cfg.cookie_file)
                self.log("success", f"Đã nạp {n_imp} cookies từ file {cfg.cookie_file}. Đang tải lại trang...")
                await main_page.reload(wait_until="domcontentloaded", timeout=60000)
                await self.sleep_ms(2500, 4200)
            elif cfg.auto_backup_cookie and cfg.cookie_file:
                try:
                    n_exp = await self.export_cookies(context, cfg.cookie_file)
                    self.log("info", f"Đã tự động sao lưu {n_exp} cookies ra {cfg.cookie_file}.")
                except Exception as exc:
                    self.log("warning", f"Không thể sao lưu cookie: {exc}")

            if cfg.anti_bot_mode:
                self.set_progress(0, total, "Đang lướt dạo làm ấm tài khoản (Anti-Bot Warm-up)...")
                self.log("info", f"Anti-Bot: Đang mô phỏng người thật lướt dạo TikTok ({cfg.warmup_min_ms}-{cfg.warmup_max_ms} ms)...")
                for _ in range(random.randint(2, 4)):
                    await main_page.mouse.wheel(0, random.randint(280, 650))
                    await self.sleep_ms(int(cfg.warmup_min_ms / 3), int(cfg.warmup_max_ms / 3))

            # Step 2: Pre-add all unique products to Showcase
            self.set_progress(0, total, "Đang thêm trước danh sách sản phẩm vào Trang trưng bày...")
            showcase_page = main_page
            await self.pre_add_showcase_batch(showcase_page, unique_product_ids, cfg)

            # Step 3: Open Parallel Upload Tab & Process Each Video
            upload_page = None
            for p in context.pages:
                if p != showcase_page and "tiktok.com" in (p.url or ""):
                    upload_page = p
                    break
            if upload_page is None:
                upload_page = await context.new_page()

            for idx, video_path in enumerate(videos):
                self._check_stop()
                fname = os.path.basename(video_path)
                prod_id = extract_product_id(video_path)
                step_num = idx + 1
                self.set_progress(idx, total, f"[{step_num}/{total}] Đang tải lên {fname}...")
                self.log("info", f"━━━ [{step_num}/{total}] Bắt đầu video: {fname} (ID SP: {prod_id or 'Không có'}) ━━━")

                try:
                    await upload_page.bring_to_front()
                    await upload_page.goto(
                        "https://www.tiktok.com/tiktokstudio/upload?from=creator_center&tab=video",
                        wait_until="domcontentloaded",
                        timeout=60000,
                    )
                    await self.sleep_ms(2500, 4200)

                    file_inp = upload_page.locator('xpath=//input[@type="file"]').first
                    await file_inp.wait_for(state="attached", timeout=30000)
                    await file_inp.set_input_files(video_path)
                    self.log("info", f"Đã chọn file video: {fname}. Đang tải lên nền...")
                    await self.sleep_ms(3000, 4800)

                    add_link_btn = upload_page.locator('xpath=//button[normalize-space(.)="Thêm"]').first
                    await add_link_btn.wait_for(state="visible", timeout=45000)

                    if prod_id:
                        await self.attach_product_to_video(upload_page, showcase_page, prod_id, cfg)

                    caption = (cfg.caption_text or "").strip()
                    if caption:
                        if "#" in caption and not caption.endswith(" "):
                            caption += " "
                        editor_div = upload_page.locator('xpath=//div[contains(@class, "public-DraftEditor-content")]').first
                        self.log("info", "Đang xóa tên file mặc định và gõ mô tả + hashtag tự nhiên...")
                        await self.human_type(upload_page, editor_div, caption, cfg, clear_first=True)
                        await self.sleep_ms(cfg.action_delay_min_ms, cfg.action_delay_max_ms)

                    # Apply all TikTok Studio "Cài đặt" options while / after uploading
                    await self.apply_post_settings(upload_page, cfg)

                    self.log("info", "Đang chờ video tải lên hoàn tất 100% ('Đã tải lên')...")
                    uploaded_badge = upload_page.locator('xpath=//*[contains(text(), "Đã tải lên")]').first
                    await uploaded_badge.wait_for(state="visible", timeout=300000)
                    self.log("success", "Video đã tải lên 100%!")

                    if cfg.post_mode == "schedule":
                        slot_dt = compute_schedule_slot(base_sched_str, idx, cfg.schedule_gap_minutes)
                        await self.apply_schedule_and_submit(upload_page, slot_dt, cfg)
                        action_summary = f"Đã hẹn giờ đăng lúc {slot_dt.strftime('%d/%m/%Y %H:%M')}"
                    elif cfg.post_mode == "draft":
                        draft_btn = upload_page.locator('xpath=//button[normalize-space(.)="Lưu bản nháp"]').first
                        await draft_btn.scroll_into_view_if_needed()
                        await self.human_click(upload_page, draft_btn, cfg, post_pause=False)
                        await self.sleep_ms(3200, 5000)
                        confirm_draft = upload_page.locator('xpath=//div[@role="dialog"]//button[normalize-space(.)="Lưu bản nháp"]')
                        if await confirm_draft.count() > 0 and await confirm_draft.first.is_visible():
                            await self.human_click(upload_page, confirm_draft.first, cfg, post_pause=False)
                            await self.sleep_ms(2500, 4000)
                        action_summary = "Đã lưu vào Bản nháp"
                    else:
                        post_now_radio = upload_page.locator('xpath=//label[.//input[@name="postSchedule" and @value="post_now"]]')
                        if await post_now_radio.count() > 0 and await post_now_radio.first.is_visible():
                            await self.human_click(upload_page, post_now_radio.first, cfg, post_pause=False)
                        post_btn = upload_page.locator('xpath=//button[normalize-space(.)="Đăng"]').first
                        await post_btn.scroll_into_view_if_needed()
                        await self.sleep_ms(600, 1200)
                        await self.human_click(upload_page, post_btn, cfg, post_pause=False)
                        await self.sleep_ms(3500, 5500)
                        post_anyway = upload_page.locator('xpath=//div[@role="dialog"]//button[normalize-space(.)="Đăng ngay"]')
                        if await post_anyway.count() > 0 and await post_anyway.first.is_visible():
                            await self.human_click(upload_page, post_anyway.first, cfg, post_pause=False)
                            await self.sleep_ms(3000, 4500)
                        action_summary = "Đã đăng công khai thành công"

                    self.log("success", f"✅ [{step_num}/{total}] {fname}: {action_summary}!")
                    succeeded += 1
                    results.append({"video": fname, "product_id": prod_id, "status": "ok", "detail": action_summary})

                    if cfg.move_uploaded and cfg.uploaded_folder:
                        dest = Path(cfg.uploaded_folder) / fname
                        if dest.exists():
                            stem = dest.stem
                            dest = Path(cfg.uploaded_folder) / f"{stem}_{int(datetime.now().timestamp())}{dest.suffix}"
                        shutil.move(video_path, str(dest))
                        self.log("info", f"Đã dời file sang: {dest}")

                    if step_num < total:
                        if cfg.anti_bot_mode:
                            try:
                                await upload_page.mouse.wheel(0, random.randint(180, 420))
                            except Exception:
                                pass
                        self.log("info", f"Nghỉ ngẫu nhiên {cfg.post_delay_min_ms}-{cfg.post_delay_max_ms} ms trước khi qua video kế tiếp...")
                        await self.sleep_ms(cfg.post_delay_min_ms, cfg.post_delay_max_ms)

                except CancelledJobError:
                    raise
                except Exception as exc:
                    failed += 1
                    self.log("error", f"❌ [{step_num}/{total}] Lỗi khi xử lý {fname}: {exc}")
                    results.append({"video": fname, "product_id": prod_id, "status": "error", "detail": str(exc)})
                    await self.sleep_ms(2000, 4000)

        self.set_progress(total, total, f"Hoàn tất: Thành công {succeeded}/{total} video (Lỗi: {failed})")
        return {"total": total, "succeeded": succeeded, "failed": failed, "results": results}
