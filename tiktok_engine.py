import asyncio
import json
import os
import random
import re
import shutil
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from playwright.async_api import async_playwright, BrowserContext, Locator, Page

from gpm_client import extract_product_id


@dataclass
class JobSettings:
    profile_id: str
    video_paths: List[str] = field(default_factory=list)
    video_folder: str = ""
    v_limit: int = 5  # 0 = all videos in folder
    post_mode: str = "post_now"  # post_now | schedule | draft
    schedule_mode: str = "custom"  # auto | custom | human_smart
    schedule_date: str = ""
    schedule_time: str = "20:55"
    schedule_start_time: str = "AUTO"
    schedule_gap_minutes: int = 60
    max_posts_per_day: int = 10  # Giới hạn tối đa số video hẹn lịch / 1 ngày
    group_by_product: bool = True  # Gom nhóm video cùng 1 sản phẩm (vd 3 video/SP) up liên tiếp
    auto_generate_caption: bool = False  # Tự động viết Caption & Hashtag riêng theo tên sản phẩm thật
    skip_missing_product: bool = True  # Bỏ qua các video mà sản phẩm đã bị xoá / hết hàng / không tồn tại
    delete_after_upload: bool = False  # Xoá thẳng file video gốc ngay sau khi đăng/hẹn lịch thành công

    # TikTok Studio "Cài đặt" fields
    visibility: str = "Mọi người"
    high_quality: bool = True
    allow_comment: bool = True
    allow_reuse: bool = True
    content_disclosure: bool = False
    disclosure_your_brand: bool = True
    disclosure_branded: bool = False
    aigc_label: bool = False
    audience_18_plus: bool = False

    caption_text: str = "Sản phẩm tiện ích chất lượng cao, giá siêu hời! #review #tiktokshop #xuhuong "
    anti_bot_mode: bool = True
    warmup_min_ms: int = 5000
    warmup_max_ms: int = 12000
    action_delay_min_ms: int = 1200
    action_delay_max_ms: int = 2800
    typing_delay_ms: int = 35
    post_delay_min_ms: int = 12000
    post_delay_max_ms: int = 25000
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


def snap_to_5min(dt: datetime) -> datetime:
    rem = dt.minute % 5
    if rem != 0:
        dt = dt + timedelta(minutes=(5 - rem))
    return dt.replace(second=0, microsecond=0)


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
    return snap_to_5min(target)


class HumanRoutineScheduler:
    """
    Bộ chia lịch thông minh mô phỏng nhịp sinh hoạt con người:
    - Chỉ hẹn trong khung giờ thức & lướt TikTok sôi nổi (07:35 -> 22:25).
    - Trong cùng 1 nhóm sản phẩm (3 video cùng SP): cách nhau ~1 tiếng ngẫu nhiên (55, 60, 65 hoặc 70 phút).
    - Chuyển sang sản phẩm mới: nhảy sang khung giờ sinh hoạt kế tiếp (Sáng / Trưa / Chiều tối / Giờ vàng tối).
    - Giới hạn chặt tối đa `max_per_day` video/ngày (mặc định 10 video/ngày).
    - Không cắt lẻ nhóm 3 video cùng sản phẩm qua đêm nếu trong ngày không còn đủ chỗ.
    """

    def __init__(
        self,
        max_per_day: int = 10,
        intra_group_base_min: int = 60,
        seed: Optional[int] = None,
        start_override: str = "AUTO",
    ):
        self.max_per_day = max(1, max_per_day)
        self.intra_base = max(15, intra_group_base_min)
        self.rng = random.Random(seed)
        self.counts_by_day: Dict[date, int] = {}
        self.last_dt: Optional[datetime] = None
        self.last_prod_id: Optional[str] = None
        self.start_override = (start_override or "AUTO").strip()

    def _morning_start(self, target_date: date) -> datetime:
        # Khung sáng tự nhiên 07:35 - 08:20 (bội số 5 phút)
        minute_offset = self.rng.choice([35, 40, 45, 50, 55, 60, 65, 70, 75, 80])
        base = datetime.combine(target_date, time(7, 0)) + timedelta(minutes=minute_offset)
        return snap_to_5min(base)

    def _day_end(self, target_date: date) -> datetime:
        return datetime.combine(target_date, time(22, 25))

    def peek_slot(self, prod_id: str, remaining_in_this_group: int = 1) -> datetime:
        now = datetime.now()
        min_valid = snap_to_5min(now + timedelta(minutes=30))

        if self.last_dt is None:
            # Nếu có chỉ định mốc bắt đầu cụ thể (YYYY-MM-DD HH:MM)
            parsed_override: Optional[datetime] = None
            if self.start_override and self.start_override.upper() != "AUTO":
                try:
                    parsed_override = snap_to_5min(datetime.strptime(self.start_override, "%Y-%m-%d %H:%M"))
                except Exception:
                    parsed_override = None

            if parsed_override and parsed_override >= min_valid:
                cand = parsed_override
            elif min_valid.hour >= 21 or min_valid.hour < 7:
                # Dùng min_valid.date() để không bị lệch ngày khi qua 23:30 đêm sang 00:xx hôm sau
                start_date = (min_valid + timedelta(days=1)).date() if min_valid.hour >= 21 else min_valid.date()
                cand = self._morning_start(start_date)
            else:
                jitter = self.rng.choice([0, 5, 10, 15])
                cand = snap_to_5min(min_valid + timedelta(minutes=jitter))
        else:
            cur_day = self.last_dt.date()
            used_today = self.counts_by_day.get(cur_day, 0)
            same_group = bool(prod_id and prod_id == self.last_prod_id)

            if same_group:
                # Cùng 1 sản phẩm -> cách ~1 tiếng kèm dao động tự nhiên (55 - 70 phút)
                deltas = [
                    max(15, self.intra_base - 5),
                    self.intra_base,
                    self.intra_base + 5,
                    self.intra_base + 10,
                ]
                gap = self.rng.choice(deltas)
                cand = snap_to_5min(self.last_dt + timedelta(minutes=gap))
                if used_today >= self.max_per_day or cand > self._day_end(cur_day):
                    next_day = cur_day + timedelta(days=1)
                    cand = self._morning_start(next_day)
            else:
                # Đổi sang nhóm sản phẩm mới -> kiểm tra xem cả cụm (vd 3 video) có vừa trong ngày không
                needed = max(1, remaining_in_this_group)
                inter_gap = self.rng.choice([85, 95, 105, 120, 135])
                cand = snap_to_5min(self.last_dt + timedelta(minutes=inter_gap))

                # Ưu tiên kéo nhẹ về các khung giờ vàng sinh hoạt nếu đang rơi vào vùng trũng
                if 14 <= cand.hour < 16 and (used_today + needed) <= self.max_per_day:
                    evening_cand = datetime.combine(cur_day, time(16, 0)) + timedelta(
                        minutes=self.rng.choice([15, 25, 35, 45, 55])
                    )
                    if evening_cand + timedelta(minutes=(needed - 1) * 65) <= self._day_end(cur_day):
                        cand = snap_to_5min(evening_cand)

                est_group_finish = cand + timedelta(minutes=(needed - 1) * (self.intra_base + 5))
                if (used_today + needed) > self.max_per_day or est_group_finish > self._day_end(cur_day):
                    next_day = cur_day + timedelta(days=1)
                    cand = self._morning_start(next_day)

        if cand < min_valid:
            cand = min_valid

        # Khoá chặt khung giờ sinh hoạt ban ngày/tối (07:35 -> 22:25), không hẹn giờ nửa đêm/rạng sáng
        if cand.hour < 7:
            cand = self._morning_start(cand.date())
        elif cand > self._day_end(cand.date()):
            cand = self._morning_start(cand.date() + timedelta(days=1))

        # Đảm bảo không bao giờ vượt quá max_per_day của ngày được chọn
        while self.counts_by_day.get(cand.date(), 0) >= self.max_per_day:
            cand = self._morning_start(cand.date() + timedelta(days=1))

        return cand

    def commit_slot(self, cand: datetime, prod_id: str) -> None:
        self.counts_by_day[cand.date()] = self.counts_by_day.get(cand.date(), 0) + 1
        self.last_dt = cand
        self.last_prod_id = prod_id

    def next_slot(self, prod_id: str, remaining_in_this_group: int = 1) -> datetime:
        cand = self.peek_slot(prod_id=prod_id, remaining_in_this_group=remaining_in_this_group)
        self.commit_slot(cand, prod_id)
        return cand


def clean_product_short_name(raw_title: str) -> str:
    if not raw_title:
        return "món đồ chân ái này"
    s = raw_title.strip()
    # Bỏ các nhãn ngoặc vuông/tròn/ngoặc kép đầu & cuối câu kiểu 【Giảm giá...】, [CHÍNH HÃNG], (MẪU MỚI), [COD]
    s = re.sub(r"^(?:[\[【(][^\]】)]+[\]】)]\s*)+", "", s)
    s = re.sub(r"(?:\s*[\[【(][^\]】)]+[\]】)])+$", "", s)
    s = re.sub(r"^[A-Z0-9]{2,8}\s*[-_]\s*", "", s)
    s = re.sub(r"\s+", " ", s).strip(" -–|,.")
    # Lấy cụm ý chính gọn gàng tự nhiên (~55-72 ký tự, cắt theo từ/dấu phẩy)
    parts = [p.strip() for p in re.split(r"[,|–-]\s+", s) if p.strip()]
    if parts and 16 <= len(parts[0]) <= 72:
        short = parts[0]
    else:
        words = s.split()
        short = ""
        for w in words:
            if len(short) + len(w) + 1 > 66:
                break
            short = f"{short} {w}".strip()
    return short or "sản phẩm xịn sò này"


def infer_category_hashtags(raw_title: str, rng: random.Random) -> List[str]:
    low = (raw_title or "").lower()
    tags: List[str] = []

    if any(k in low for k in ["kem", "serum", "da", "mụn", "trắng", "nám", "dưỡng", "sữa rửa mặt", "toner", "chống nắng", "mặt nạ", "tẩy tế bào", "tẩy trang", "son", "phấn", "makeup", "trang điểm", "mi", "mày"]):
        pool = ["#lamdep", "#skincare", "#chamsocda", "#mypham", "#goclamdep", "#depcungtiktok"]
        tags.extend(rng.sample(pool, k=3))
    elif any(k in low for k in ["tóc", "gội", "xả", "ủ tóc", "mọc tóc", "sữa tắm", "body", "nước hoa", "thơm", "khử mùi", "cạo", "răng"]):
        pool = ["#chamsoccothe", "#chamsoctoc", "#thommat", "#lamdep", "#bodycare"]
        tags.extend(rng.sample(pool, k=3))
    elif any(k in low for k in ["áo", "quần", "váy", "đầm", "chân váy", "túi", "balo", "giày", "dép", "mũ", "nón", "khăn", "kính", "vớ", "tất"]):
        pool = ["#thoitrang", "#phoido", "#ootd", "#thoitrangnu", "#macdep"]
        tags.extend(rng.sample(pool, k=3))
    elif any(k in low for k in ["trà", "hạt", "bột", "kẹo", "bánh", "ngũ cốc", "collagen", "vitamin", "thảo mộc", "giảm cân", "healthy"]):
        pool = ["#suckhoe", "#songkhoe", "#chamsocbanthan", "#eatclean"]
        tags.extend(rng.sample(pool, k=3))
    else:
        pool = ["#dogiadung", "#tienich", "#decor", "#reviewchat", "#monngonmoingay"]
        tags.extend(rng.sample(pool, k=2))

    common_pool = ["#lamdepcungbaps", "#tiktokshop", "#review", "#xuhuong", "#sansale", "#dealhoi"]
    tags.append("#lamdepcungbaps")
    for ct in rng.sample(common_pool[1:], k=3):
        if ct not in tags:
            tags.append(ct)
    return tags[:6]


def generate_smart_caption(product_title: str, variant_idx: int = 0, prod_id: str = "") -> str:
    """Sinh caption & hashtag tiếng Việt tự nhiên, khác nhau giữa từng video v1/v2/v3 của cùng 1 sản phẩm."""
    seed_val = sum(ord(c) for c in (prod_id + str(variant_idx))) + variant_idx * 97
    rng = random.Random(seed_val)
    short_name = clean_product_short_name(product_title)

    templates_v1 = [
        f"Lên sóng cận cảnh em {short_name} đang được hỏi quá trời bữa giờ nè, chất lượng ưng thực sự nha cả nhà ơi! Giỏ hàng góc trái đang có giá siêu yêu nhé",
        f"Test thực tế {short_name} cho mọi người dễ hình dung nha, điểm cộng to đùng là cực dễ dùng mà xịn hơn mong đợi nhiều luôn ạ",
        f"Review thật lòng em {short_name} sau khi trải nghiệm nè, xứng đáng 10 điểm trong tầm giá luôn, mình để sẵn link chính hãng bên dưới nha",
    ]
    templates_v2 = [
        f"Ai đang tìm {short_name} chuẩn xịn mà giá mềm thì bấm ngay vào giỏ hàng góc trái nha, đợt này đang được trợ giá hời lắm đó mọi người ơi",
        f"Một món cực kỳ đáng có luôn nè: {short_name} vừa tiện vừa bền, tranh thủ lúc TikTok Shop còn mã giảm sâu ở link bên dưới nha cả nhà",
        f"Phải công nhận em {short_name} này dùng mê thiệt sự luôn á, đang có deal ưu đãi kèm freeship trong giỏ hàng bên dưới nhé mọi người",
    ]
    templates_v3 = [
        f"Góc gợi ý đồ tốt giá hời mỗi ngày: {short_name} chỉn chu từng chi tiết luôn, cả nhà bấm liên kết sản phẩm bên dưới để tham khảo liền nha",
        f"Bí kíp nhỏ mà có võ của mình đây nha: {short_name} ai cầm trên tay cũng ưng hết nấc, ghé giỏ hàng góc trái chốt đơn kẻo lỡ giá tốt nhé",
        f"Thêm một góc quay chi tiết của em {short_name} cho mấy bà còn phân vân nè, hàng chuẩn đẹp y hình, link mua mình gắn ngay góc trái video nha",
    ]

    buckets = [templates_v1, templates_v2, templates_v3]
    chosen_bucket = buckets[variant_idx % len(buckets)]
    body = rng.choice(chosen_bucket)
    hashtags = " ".join(infer_category_hashtags(product_title, rng))
    return f"{body} {hashtags} "


def group_videos_by_product(videos: List[str]) -> List[Tuple[str, List[str]]]:
    """Gom các video có cùng mã ID sản phẩm thành từng cụm liên tiếp (giữ đúng thứ tự v1, v2, v3)."""
    groups: "OrderedDict[str, List[str]]" = OrderedDict()
    no_id_counter = 0
    for vp in sorted(videos):
        pid = extract_product_id(vp)
        if not pid:
            no_id_counter += 1
            pid = f"__NO_PRODUCT_{no_id_counter}__"
        groups.setdefault(pid, []).append(vp)
    return list(groups.items())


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


class ProductDeletedOrMissingError(Exception):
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

    async def cdp_set_file_input(self, page: Page, video_path: str) -> None:
        """Gán đường dẫn file cục bộ trực tiếp qua Chrome DevTools Protocol (DOM.setFileInputFiles).
        Vượt hoàn toàn giới hạn 50MB và lỗi timeout của Playwright khi kết nối connect_over_cdp!
        """
        abs_path = str(Path(video_path).resolve())
        file_inp = page.locator('xpath=//input[@type="file"]').first
        await file_inp.wait_for(state="attached", timeout=30000)

        cdp = await page.context.new_cdp_session(page)
        try:
            await cdp.send("DOM.enable")
            eval_res = await cdp.send(
                "Runtime.evaluate",
                {
                    "expression": "document.evaluate('//input[@type=\"file\"]', document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue",
                },
            )
            obj_id = (eval_res.get("result") or {}).get("objectId")
            if not obj_id:
                raise RuntimeError("Không lấy được objectId của input[type=file] qua CDP.")
            await cdp.send(
                "DOM.setFileInputFiles",
                {
                    "files": [abs_path],
                    "objectId": obj_id,
                },
            )
        finally:
            try:
                await cdp.detach()
            except Exception:
                pass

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
            await locator.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
            await asyncio.sleep(0.15)
        except Exception:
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
                await asyncio.sleep(random.uniform(0.04, 0.12))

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
            return

        if bool(info["checked"]) != bool(target_checked):
            await self.sleep_ms(250, 500)
            box = info["box"]
            if box["width"] > 2 and box["height"] > 2:
                await self.move_and_click_box(page, box, cfg, post_pause=False)
                await self.sleep_ms(600, 1100)
                confirm_btn = page.locator(
                    'xpath=//div[@role="dialog"]//button[normalize-space(.)="Bật" or normalize-space(.)="Xác nhận" or normalize-space(.)="Đồng ý" or normalize-space(.)="Turn on"]'
                )
                if await confirm_btn.count() > 0 and await confirm_btn.first.is_visible():
                    await self.human_click(page, confirm_btn.first, cfg, post_pause=False)
                    await self.sleep_ms(500, 900)
                self.log("info", f"Đã {'BẬT' if target_checked else 'TẮT'} '{label_text}'.")

    async def apply_post_settings(self, upload_page: Page, cfg: JobSettings) -> None:
        self._check_stop()
        need_advanced = bool(cfg.content_disclosure or cfg.aigc_label or cfg.audience_18_plus)
        if need_advanced:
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

        await self._set_switch_by_label(upload_page, "Nội dung tải lên chất lượng cao", cfg.high_quality, cfg)
        await self._set_switch_by_label(upload_page, "Bình luận", cfg.allow_comment, cfg)
        await self._set_switch_by_label(upload_page, "Sử dụng lại nội dung", cfg.allow_reuse, cfg)

        if need_advanced:
            await self._set_switch_by_label(upload_page, "Khai báo nội dung bài đăng", cfg.content_disclosure, cfg)
            if cfg.content_disclosure:
                await self._set_switch_by_label(upload_page, "Thương hiệu của bạn", cfg.disclosure_your_brand, cfg)
                await self._set_switch_by_label(upload_page, "Nội dung được tài trợ", cfg.disclosure_branded, cfg)
            await self._set_switch_by_label(upload_page, "Nội dung do AI tạo", cfg.aigc_label, cfg)
            await self._set_switch_by_label(upload_page, "Kiểm soát khán giả", cfg.audience_18_plus, cfg)

    async def _inspect_url_drawer_result(self, page: Page, prod_id: str) -> Dict[str, Any]:
        """Kiểm tra kết quả tìm URL sản phẩm trong ngăn URL sản phẩm: trả về {status, title}."""
        return await page.evaluate(
            """(prodId) => {
                const drawer = document.querySelector('.arco-drawer');
                if (!drawer) return { status: 'no_drawer', title: '' };
                const pane = drawer.querySelector('.arco-tabs-content-item-active') || drawer;
                const paneText = (pane.innerText || '').trim();
                const inp = pane.querySelector(`input[type="checkbox"][value="${prodId}"]`)
                    || Array.from(pane.querySelectorAll('tbody tr input[type="checkbox"]'))[0];

                if (!inp) {
                    if (/Không tìm thấy kết quả|The list is empty|không tồn tại|không khả dụng/i.test(paneText)) {
                        return { status: 'not_found', title: '' };
                    }
                    return { status: 'empty', title: '' };
                }

                const row = inp.closest('tr') || inp.parentElement?.parentElement;
                const rowLines = (row?.innerText || '')
                    .split('\\n')
                    .map(s => s.trim())
                    .filter(Boolean);

                let title = '';
                for (const ln of rowLines) {
                    if (ln === 'Đã thêm' || ln === 'Hết hàng' || ln === 'Còn hàng') continue;
                    if (ln.length >= 10 && !/^\\d+[.,\\d]*₫$/.test(ln)) {
                        title = ln;
                        break;
                    }
                }
                const rowText = rowLines.join(' ');
                const alreadyAdded = rowLines.includes('Đã thêm') || /Đã thêm/i.test(rowText);
                const outOfStock = /Hết hàng|Ngừng bán|Không khả dụng|Out of stock/i.test(rowText);
                return {
                    status: outOfStock ? 'unavailable' : (alreadyAdded ? 'already_added' : 'ready'),
                    title
                };
            }""",
            prod_id,
        )

    async def ensure_single_product_in_showcase(self, showcase_page: Page, prod_id: str, cfg: JobSettings) -> Tuple[bool, str]:
        """
        Đảm bảo 1 sản phẩm có trong Trang trưng bày.
        Trả về (is_valid_available, product_title).
        Nếu sản phẩm bị xoá / hết hàng / không tồn tại -> trả về (False, "").
        """
        self._check_stop()
        await showcase_page.bring_to_front()
        if "showcase/product/list" not in (showcase_page.url or ""):
            await showcase_page.goto(
                "https://shop.tiktok.com/streamer/showcase/product/list",
                wait_until="domcontentloaded",
                timeout=60000,
            )
            await self.sleep_ms(3000, 4800)

        # Mở ngăn URL sản phẩm nếu chưa mở
        url_inp_loc = showcase_page.locator('xpath=//input[contains(@placeholder, "Vui lòng nhập URL sản phẩm")]')
        if await url_inp_loc.count() == 0 or not await url_inp_loc.first.is_visible():
            add_new_btn = showcase_page.locator('xpath=//button[normalize-space(.)="Thêm sản phẩm mới"]').first
            await self.human_click(showcase_page, add_new_btn, cfg)
            url_tab = showcase_page.locator(
                'xpath=//div[contains(@class, "arco-drawer")]//div[@role="tab"][normalize-space(.)="URL sản phẩm"]'
            ).first
            await self.human_click(showcase_page, url_tab, cfg)

        prod_url = f"https://shop.tiktok.com/vn/pdp/{prod_id}"
        await self.human_type(showcase_page, url_inp_loc.first, prod_url, cfg, clear_first=True)
        await self.sleep_ms(600, 1000)

        fetch_btn = showcase_page.locator(
            'xpath=//div[contains(@class, "arco-drawer")]//button[normalize-space(.)="URL sản phẩm"]'
        ).first
        await self.human_click(showcase_page, fetch_btn, cfg, post_pause=False)
        await self.sleep_ms(2500, 3800)

        res = await self._inspect_url_drawer_result(showcase_page, prod_id)
        if res["status"] == "empty":
            await self.sleep_ms(1800, 2600)
            res = await self._inspect_url_drawer_result(showcase_page, prod_id)

        status = res.get("status")
        title = res.get("title") or ""

        if status in ("not_found", "empty", "unavailable"):
            self.log(
                "warning",
                f"⚠️ Sản phẩm ID {prod_id} không còn tồn tại / hết hàng / bị xoá ({status}) -> sẽ BỎ QUA!",
            )
            return False, ""

        if status == "already_added":
            self.log("info", f"✓ Sản phẩm ID {prod_id} đã có sẵn trên Trang trưng bày: {title[:65]}")
            return True, title

        # Tick chọn nếu chưa tự tick
        unchecked = showcase_page.locator(
            'xpath=//div[contains(@class, "arco-drawer")]//div[contains(@class, "arco-tabs-content-item-active")]'
            '//label[contains(@class, "arco-checkbox") and not(contains(@class, "arco-checkbox-checked")) and not(contains(@class, "arco-checkbox-disabled"))]'
        )
        if await unchecked.count() > 0 and await unchecked.first.is_visible():
            await self.human_click(showcase_page, unchecked.first, cfg, post_pause=False)
            await self.sleep_ms(500, 900)

        add_btn = showcase_page.locator(
            'xpath=//div[contains(@class, "arco-drawer")]//button[contains(@class, "pc_add_product") and not(contains(@class, "arco-btn-disabled"))]'
        )
        if await add_btn.count() > 0 and await add_btn.first.is_visible():
            await self.human_click(showcase_page, add_btn.first, cfg, post_pause=False)
            await self.sleep_ms(2200, 3500)
            # Kiểm tra sau khi bấm có lên "Đã thêm" không
            after = await self._inspect_url_drawer_result(showcase_page, prod_id)
            if after.get("status") == "already_added":
                self.log("success", f"✅ Đã thêm sản phẩm ID {prod_id} vào Trang trưng bày: {title[:65]}")
                return True, title or after.get("title", "")
            # Vẫn cho qua để bước gắn link kiểm tra lần cuối nếu toast không báo lỗi cứng
            self.log("info", f"Đã gửi lệnh thêm sản phẩm {prod_id}: {title[:65]}")
            return True, title
        else:
            self.log("warning", f"⚠️ Sản phẩm ID {prod_id} không đủ điều kiện thêm (nút Thêm bị khoá) -> BỎ QUA!")
            return False, ""

    async def close_showcase_drawer_if_open(self, showcase_page: Page, cfg: JobSettings) -> None:
        cancel_btn = showcase_page.locator('xpath=//div[contains(@class, "arco-drawer")]//button[normalize-space(.)="Hủy"]')
        if await cancel_btn.count() > 0 and await cancel_btn.first.is_visible():
            await self.human_click(showcase_page, cancel_btn.first, cfg, post_pause=False)
            await self.sleep_ms(600, 1000)

    async def discard_current_upload(self, upload_page: Page, cfg: JobSettings) -> None:
        """Hủy bỏ bài đăng đang dở trên TikTok Studio nếu sản phẩm bị lỗi/xoá."""
        try:
            for _ in range(2):
                cancel_dlg = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Hủy"]')
                if await cancel_dlg.count() > 0 and await cancel_dlg.first.is_visible():
                    await cancel_dlg.first.click()
                    await self.sleep_ms(500, 900)
            discard_btn = upload_page.locator('xpath=//button[normalize-space(.)="Hủy bỏ"]')
            if await discard_btn.count() > 0 and await discard_btn.first.is_visible():
                await discard_btn.first.scroll_into_view_if_needed()
                await self.human_click(upload_page, discard_btn.first, cfg, post_pause=False)
                await self.sleep_ms(800, 1400)
                confirm_discard = upload_page.locator(
                    'xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Hủy bỏ" or normalize-space(.)="Xác nhận"]'
                )
                if await confirm_discard.count() > 0 and await confirm_discard.first.is_visible():
                    await self.human_click(upload_page, confirm_discard.first, cfg, post_pause=False)
                    await self.sleep_ms(1000, 1800)
        except Exception:
            pass

    async def attach_product_to_video(
        self,
        upload_page: Page,
        showcase_page: Page,
        product_id: str,
        cfg: JobSettings,
    ) -> Tuple[bool, str]:
        """Gắn link sản phẩm vào video; trả về (attached_ok, detected_product_title)."""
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
        await self.sleep_ms(2000, 3200)

        radio_loc = upload_page.locator(
            'xpath=(//div[@role="dialog"])[last()]//input[contains(@class, "TUXRadioStandalone-input") and not(@disabled)]'
        )
        if await radio_loc.count() == 0:
            self.log("warning", f"Chưa thấy sản phẩm {product_id} khả dụng -> thử kiểm tra lại bên tab Trang trưng bày...")
            ok_added, _ = await self.ensure_single_product_in_showcase(showcase_page, product_id, cfg)
            await self.close_showcase_drawer_if_open(showcase_page, cfg)
            await upload_page.bring_to_front()
            await self.sleep_ms(1000, 1800)
            if ok_added:
                await self.human_click(upload_page, search_inp, cfg, post_pause=False)
                await upload_page.keyboard.press("Enter")
                await self.sleep_ms(2200, 3400)

        if await radio_loc.count() > 0:
            detected_title = (await radio_loc.first.get_attribute("value")) or (await radio_loc.first.get_attribute("name")) or ""
            # Kiểm tra dòng sản phẩm không bị trạng thái Hết hàng / Ngừng hoạt động
            row_status_bad = await upload_page.evaluate(
                """() => {
                    const dialogs = Array.from(document.querySelectorAll('[role="dialog"]'));
                    const d = dialogs[dialogs.length - 1];
                    const r = d?.querySelector('input.TUXRadioStandalone-input:not([disabled])');
                    const row = r?.closest('tr');
                    if (!row) return false;
                    const txt = row.innerText || '';
                    return /Hết hàng|Không khả dụng|Đã xóa|Ngừng bán/i.test(txt);
                }"""
            )
            if row_status_bad:
                self.log("warning", f"⚠️ Sản phẩm {product_id} ở trạng thái Hết hàng / Không khả dụng trên TikTok Studio!")
                return False, detected_title

            await self.human_click(upload_page, radio_loc.first, cfg)
            next_btn_2 = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Tiếp"]').first
            await self.human_click(upload_page, next_btn_2, cfg)

            confirm_add = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//button[normalize-space(.)="Thêm"]').first
            await confirm_add.wait_for(state="visible", timeout=15000)

            # Làm sạch ô "Tên sản phẩm sẽ hiển thị trên video" (tối đa 30 ký tự, cắt bỏ nhãn khuyến mãi 【...】/[...] và ký tự đặc biệt +, –, |, %)
            anchor_inp = upload_page.locator('xpath=(//div[@role="dialog"])[last()]//input[not(@type="radio") and not(@type="checkbox") and not(@type="hidden")]')
            if await anchor_inp.count() > 0 and await anchor_inp.first.is_visible():
                cur_anchor = (await anchor_inp.first.input_value()) or ""
                base_title = re.sub(r"[\[【(][^\]】)]*[\]】)]", " ", detected_title or cur_anchor)
                base_title = re.sub(r"(?i)\b(giảm giá|khuyến mãi|miễn phí|freeship|flash sale|sale|cod|hàng có sẵn)\b", " ", base_title)
                cleaned_anchor = re.sub(r"[^\w\s]", " ", base_title, flags=re.UNICODE)
                cleaned_anchor = re.sub(r"_+", " ", cleaned_anchor)
                cleaned_anchor = re.sub(r"\s+", " ", cleaned_anchor).strip()[:30].strip()
                if len(cleaned_anchor) < 4:
                    cleaned_anchor = "San pham tien ich"
                if cleaned_anchor != cur_anchor.strip():
                    self.log("info", f"Làm sạch tên hiển thị giỏ hàng (30 ký tự): '{cleaned_anchor}'")
                    await anchor_inp.first.click()
                    await self.sleep_ms(150, 300)
                    await upload_page.keyboard.press("Control+A")
                    await upload_page.keyboard.press("Backspace")
                    await anchor_inp.first.fill(cleaned_anchor)
                    await self.sleep_ms(500, 900)

            await self.human_click(upload_page, confirm_add, cfg)
            await self.sleep_ms(800, 1400)

            # Xác nhận hộp thoại Thêm liên kết sản phẩm đã đóng hẳn (nếu vẫn bị TikTok bắt lỗi từ khoá -> dùng tên trung tính an toàn)
            if await confirm_add.count() > 0 and await confirm_add.is_visible():
                if await anchor_inp.count() > 0 and await anchor_inp.first.is_visible():
                    await anchor_inp.first.click()
                    await upload_page.keyboard.press("Control+A")
                    await upload_page.keyboard.press("Backspace")
                    await anchor_inp.first.fill("San pham chinh hang")
                    await self.sleep_ms(500, 800)
                await confirm_add.click(force=True)
                await self.sleep_ms(1000, 1600)

            self.log("success", f"Đã gắn thành công sản phẩm: {detected_title[:60] or product_id}")
            return True, detected_title
        else:
            self.log("warning", f"⚠️ Không tìm thấy sản phẩm {product_id} khả dụng để gắn link -> huỷ lượt video này!")
            return False, ""

    async def wait_submission_confirmed(self, upload_page: Page, submit_btn_text: str) -> None:
        """Xác nhận TikTok Studio đã nhận bài đăng/hẹn lịch thành công trước khi xoá file gốc."""
        for _ in range(30):
            self._check_stop()
            cur_url = upload_page.url or ""
            if "/tiktokstudio/content" in cur_url:
                return
            done_indicator = await upload_page.evaluate(
                """(btnText) => {
                    const bodyTxt = document.body?.innerText || '';
                    if (/Tải lên video khác|Quản lý bài đăng của bạn|đã được lên lịch|Upload another video/i.test(bodyTxt)) {
                        return 'success_modal';
                    }
                    const btns = Array.from(document.querySelectorAll('button')).filter(b => b.offsetParent !== null && b.innerText.trim() === btnText);
                    if (btns.length === 0) return 'form_gone';
                    return '';
                }""",
                submit_btn_text,
            )
            if done_indicator:
                return
            await asyncio.sleep(1.0)
        raise RuntimeError(f"Quá thời gian chờ xác nhận '{submit_btn_text}' từ TikTok Studio (giữ nguyên file video gốc an toàn).")

    async def apply_schedule_and_submit(self, upload_page: Page, slot_dt: datetime, cfg: JobSettings) -> None:
        self.log("info", f"📅 Đang hẹn lịch đăng lúc: {slot_dt.strftime('%d/%m/%Y %H:%M')} (GMT+7)")
        try:
            await upload_page.keyboard.press("Escape")
        except Exception:
            pass
        await self.sleep_ms(250, 450)

        sched_radio = upload_page.locator('xpath=//label[.//input[@name="postSchedule" and @value="schedule"]]').first
        date_picker = upload_page.locator('xpath=//div[@aria-label="Select date"]').first
        await sched_radio.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
        await asyncio.sleep(0.2)

        # Click vào đúng tâm nút tròn bên trái label (tránh bấm nhầm icon ⓘ bên phải hoặc bị thanh sticky đáy che)
        for attempt in range(4):
            if await date_picker.count() > 0 and await date_picker.first.is_visible():
                break
            if attempt == 0:
                box = await sched_radio.bounding_box()
                if box and box["width"] > 16 and box["height"] > 8:
                    target_box = {
                        "x": box["x"] + 6,
                        "y": box["y"] + 2,
                        "width": min(24.0, box["width"] * 0.4),
                        "height": max(8.0, box["height"] - 4),
                    }
                    await self.move_and_click_box(upload_page, target_box, cfg, post_pause=False)
                else:
                    await sched_radio.click(position={"x": 10, "y": 10}, force=True)
            else:
                try:
                    await upload_page.keyboard.press("Escape")
                except Exception:
                    pass
                await upload_page.evaluate(
                    """() => {
                        const inp = document.querySelector('input[name="postSchedule"][value="schedule"]');
                        if (inp) {
                            inp.click();
                            const lbl = inp.closest('label');
                            if (lbl) lbl.click();
                        }
                    }"""
                )
            await self.sleep_ms(700, 1100)

        await date_picker.wait_for(state="visible", timeout=15000)
        await date_picker.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
        await asyncio.sleep(0.2)

        # Đảm bảo bảng lịch thực sự mở (data-open="true") trước khi tìm ngày/tháng
        for attempt in range(4):
            if await date_picker.get_attribute("data-open") == "true":
                break
            if attempt == 0:
                await self.human_click(upload_page, date_picker, cfg, post_pause=False)
            else:
                await date_picker.click(force=True)
            await self.sleep_ms(650, 1050)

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
            raise RuntimeError(f"Không chọn được ngày hẹn {slot_dt.strftime('%d/%m/%Y')} trên lịch TikTok (vượt quá giới hạn ngày cho phép của TikTok).")

        time_picker = upload_page.locator('xpath=//div[@aria-label="Select time"]').first
        await time_picker.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
        await asyncio.sleep(0.2)

        for attempt in range(4):
            if await time_picker.get_attribute("data-open") == "true":
                break
            if attempt == 0:
                await self.human_click(upload_page, time_picker, cfg, post_pause=False)
            else:
                await time_picker.click(force=True)
            await self.sleep_ms(650, 1050)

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
        await self.sleep_ms(2500, 4000)

        confirm_dlg = upload_page.locator('xpath=//div[@role="dialog"]//button[normalize-space(.)="Lên lịch" or normalize-space(.)="Đăng ngay"]')
        if await confirm_dlg.count() > 0 and await confirm_dlg.first.is_visible():
            await self.human_click(upload_page, confirm_dlg.first, cfg, post_pause=False)
            await self.sleep_ms(2000, 3500)

        await self.wait_submission_confirmed(upload_page, "Lên lịch")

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
        product_groups = group_videos_by_product(videos) if cfg.group_by_product else [(extract_product_id(v), [v]) for v in videos]

        self.log(
            "info",
            f"Sẵn sàng xử lý {total} video ({len(product_groups)} cụm sản phẩm) | Chế độ: {cfg.post_mode} ({cfg.schedule_mode}) | Tối đa {cfg.max_posts_per_day} bài/ngày",
        )
        self.set_progress(0, total, "Đang kết nối trình duyệt GPM...")

        if cfg.move_uploaded and not cfg.delete_after_upload and cfg.uploaded_folder:
            Path(cfg.uploaded_folder).mkdir(parents=True, exist_ok=True)

        base_sched_str = resolve_base_schedule_str(
            cfg.schedule_mode,
            cfg.schedule_date,
            cfg.schedule_time,
            cfg.schedule_start_time,
        )
        human_scheduler = HumanRoutineScheduler(
            max_per_day=cfg.max_posts_per_day,
            intra_group_base_min=cfg.schedule_gap_minutes or 60,
            start_override=cfg.schedule_start_time,
        )

        succeeded = 0
        skipped = 0
        failed = 0
        processed_idx = 0
        linear_sched_idx = 0
        results: List[Dict[str, Any]] = []
        product_titles: Dict[str, str] = {}
        dead_products = set()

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
                    self.log("info", f"Đã tự động sao lưu {n_exp} cookies.")
                except Exception as exc:
                    self.log("warning", f"Không thể sao lưu cookie: {exc}")

            if cfg.anti_bot_mode:
                self.set_progress(0, total, "Đang lướt dạo làm ấm tài khoản (Anti-Bot Warm-up)...")
                self.log("info", f"Anti-Bot: Đang mô phỏng người thật lướt dạo TikTok ({cfg.warmup_min_ms}-{cfg.warmup_max_ms} ms)...")
                for _ in range(random.randint(2, 4)):
                    await main_page.mouse.wheel(0, random.randint(280, 650))
                    await self.sleep_ms(int(cfg.warmup_min_ms / 3), int(cfg.warmup_max_ms / 3))

            showcase_page = main_page
            upload_page = None
            for p in context.pages:
                if p != showcase_page and "tiktok.com" in (p.url or ""):
                    upload_page = p
                    break
            if upload_page is None:
                upload_page = await context.new_page()
            upload_page.on("dialog", lambda d: asyncio.create_task(d.accept()))
            await self.discard_current_upload(upload_page, cfg)

            # Step 2: Duyệt theo từng cụm sản phẩm (mỗi cụm thường gồm 3 video v1, v2, v3)
            for grp_idx, (raw_pid, grp_videos) in enumerate(product_groups, start=1):
                self._check_stop()
                prod_id = "" if raw_pid.startswith("__NO_PRODUCT_") else raw_pid
                self.log(
                    "info",
                    f"📦 [Cụm SP {grp_idx}/{len(product_groups)}] Sản phẩm ID: {prod_id or 'Không gắn SP'} ({len(grp_videos)} video)",
                )

                # Kiểm tra & thêm sản phẩm vào Trang trưng bày trước khi up 3 video của cụm này
                if prod_id:
                    if prod_id in dead_products:
                        is_ok = False
                    else:
                        self.set_progress(processed_idx, total, f"Kiểm tra sản phẩm {prod_id} trên Trang trưng bày...")
                        is_ok, fetched_title = await self.ensure_single_product_in_showcase(showcase_page, prod_id, cfg)
                        await self.close_showcase_drawer_if_open(showcase_page, cfg)
                        if is_ok and fetched_title:
                            product_titles[prod_id] = fetched_title
                        if not is_ok:
                            dead_products.add(prod_id)

                    if not is_ok and cfg.skip_missing_product:
                        for vp in grp_videos:
                            processed_idx += 1
                            skipped += 1
                            fn = os.path.basename(vp)
                            self.log("warning", f"⏭️ [{processed_idx}/{total}] Bỏ qua {fn} do sản phẩm {prod_id} đã bị xoá hoặc không còn tồn tại.")
                            results.append({
                                "video": fn,
                                "product_id": prod_id,
                                "status": "skipped",
                                "detail": "Sản phẩm bị xoá / hết hàng / không tồn tại",
                            })
                        self.set_progress(processed_idx, total, f"Đã bỏ qua SP lỗi {prod_id}")
                        continue

                # Tiến hành upload lần lượt từng video trong cụm (vd 3 video v1, v2, v3)
                for v_idx_in_grp, video_path in enumerate(grp_videos):
                    self._check_stop()
                    processed_idx += 1
                    fname = os.path.basename(video_path)
                    remaining_in_grp = len(grp_videos) - v_idx_in_grp

                    if prod_id and prod_id in dead_products and cfg.skip_missing_product:
                        skipped += 1
                        self.log("warning", f"⏭️ [{processed_idx}/{total}] Bỏ qua {fname} (sản phẩm {prod_id} không khả dụng).")
                        results.append({"video": fname, "product_id": prod_id, "status": "skipped", "detail": "Sản phẩm không khả dụng"})
                        continue

                    self.set_progress(processed_idx - 1, total, f"[{processed_idx}/{total}] Đang tải lên {fname}...")
                    self.log("info", f"━━━ [{processed_idx}/{total}] Video {v_idx_in_grp + 1}/{len(grp_videos)} của SP {prod_id}: {fname} ━━━")

                    try:
                        await upload_page.bring_to_front()
                        await upload_page.goto(
                            "https://www.tiktok.com/tiktokstudio/upload?from=creator_center&tab=video",
                            wait_until="domcontentloaded",
                            timeout=60000,
                        )
                        await self.sleep_ms(2500, 4200)

                        await self.cdp_set_file_input(upload_page, video_path)
                        self.log("info", f"Đã chọn file video (CDP Direct): {fname}. Đang tải lên nền...")
                        await self.sleep_ms(3000, 4800)

                        add_link_btn = upload_page.locator('xpath=//button[normalize-space(.)="Thêm"]').first
                        await add_link_btn.wait_for(state="visible", timeout=45000)

                        if prod_id:
                            attached_ok, radio_title = await self.attach_product_to_video(upload_page, showcase_page, prod_id, cfg)
                            if radio_title:
                                product_titles[prod_id] = radio_title
                            if not attached_ok and cfg.skip_missing_product:
                                dead_products.add(prod_id)
                                await self.discard_current_upload(upload_page, cfg)
                                skipped += 1
                                self.log("warning", f"⏭️ Đã huỷ đăng & bỏ qua {fname} vì sản phẩm {prod_id} không gắn được giỏ hàng.")
                                results.append({
                                    "video": fname,
                                    "product_id": prod_id,
                                    "status": "skipped",
                                    "detail": "Không gắn được link sản phẩm (đã bị xoá/ẩn)",
                                })
                                continue

                        # Sinh hoặc lấy Caption + Hashtag
                        if cfg.auto_generate_caption:
                            p_title = product_titles.get(prod_id, "")
                            caption = generate_smart_caption(p_title, variant_idx=v_idx_in_grp, prod_id=prod_id)
                        else:
                            caption = (cfg.caption_text or "").strip()

                        if caption:
                            if "#" in caption and not caption.endswith(" "):
                                caption += " "
                            editor_div = upload_page.locator('xpath=//div[contains(@class, "public-DraftEditor-content")]').first
                            self.log("info", f"✍️ Caption: {caption[:95]}...")
                            await self.human_type(upload_page, editor_div, caption, cfg, clear_first=True)
                            try:
                                await upload_page.keyboard.press("Escape")
                            except Exception:
                                pass
                            await self.sleep_ms(cfg.action_delay_min_ms, cfg.action_delay_max_ms)

                        await self.apply_post_settings(upload_page, cfg)

                        self.log("info", "Đang chờ video tải lên hoàn tất 100% ('Đã tải lên')...")
                        uploaded_badge = upload_page.locator('xpath=//*[contains(text(), "Đã tải lên")]').first
                        await uploaded_badge.wait_for(state="visible", timeout=300000)
                        self.log("success", "Video đã tải lên 100%!")

                        if cfg.post_mode == "schedule":
                            if cfg.schedule_mode == "human_smart":
                                slot_dt = human_scheduler.peek_slot(prod_id=prod_id, remaining_in_this_group=remaining_in_grp)
                            else:
                                slot_dt = compute_schedule_slot(base_sched_str, linear_sched_idx, cfg.schedule_gap_minutes)
                            await self.apply_schedule_and_submit(upload_page, slot_dt, cfg)
                            if cfg.schedule_mode == "human_smart":
                                human_scheduler.commit_slot(slot_dt, prod_id)
                            else:
                                linear_sched_idx += 1
                            action_summary = f"Hẹn lịch {slot_dt.strftime('%d/%m/%Y %H:%M')}"
                        elif cfg.post_mode == "draft":
                            draft_btn = upload_page.locator('xpath=//button[normalize-space(.)="Lưu bản nháp"]').first
                            await draft_btn.scroll_into_view_if_needed()
                            await self.human_click(upload_page, draft_btn, cfg, post_pause=False)
                            await self.sleep_ms(3200, 5000)
                            confirm_draft = upload_page.locator('xpath=//div[@role="dialog"]//button[normalize-space(.)="Lưu bản nháp"]')
                            if await confirm_draft.count() > 0 and await confirm_draft.first.is_visible():
                                await self.human_click(upload_page, confirm_draft.first, cfg, post_pause=False)
                            await self.wait_submission_confirmed(upload_page, "Lưu bản nháp")
                            action_summary = "Đã lưu vào Bản nháp"
                        else:
                            post_now_radio = upload_page.locator('xpath=//label[.//input[@name="postSchedule" and @value="post_now"]]')
                            if await post_now_radio.count() > 0 and await post_now_radio.first.is_visible():
                                await self.human_click(upload_page, post_now_radio.first, cfg, post_pause=False)
                            post_btn = upload_page.locator('xpath=//button[normalize-space(.)="Đăng"]').first
                            await post_btn.scroll_into_view_if_needed()
                            await self.sleep_ms(600, 1200)
                            await self.human_click(upload_page, post_btn, cfg, post_pause=False)
                            await self.sleep_ms(3000, 4800)
                            post_anyway = upload_page.locator('xpath=//div[@role="dialog"]//button[normalize-space(.)="Đăng ngay"]')
                            if await post_anyway.count() > 0 and await post_anyway.first.is_visible():
                                await self.human_click(upload_page, post_anyway.first, cfg, post_pause=False)
                            await self.wait_submission_confirmed(upload_page, "Đăng")
                            action_summary = "Đã đăng công khai"

                        self.log("success", f"✅ [{processed_idx}/{total}] {fname}: {action_summary}!")
                        succeeded += 1
                        results.append({
                            "video": fname,
                            "product_id": prod_id,
                            "product_title": product_titles.get(prod_id, ""),
                            "caption": caption.strip(),
                            "status": "ok",
                            "detail": action_summary,
                        })

                        # Xử lý file video gốc sau khi đã thành công 100%
                        if cfg.delete_after_upload:
                            try:
                                os.remove(video_path)
                                self.log("info", f"🗑️ Đã xoá file video vừa đăng xong: {fname}")
                            except Exception as del_err:
                                self.log("warning", f"Không thể xoá file {fname}: {del_err}")
                        elif cfg.move_uploaded and cfg.uploaded_folder:
                            dest = Path(cfg.uploaded_folder) / fname
                            if dest.exists():
                                dest = Path(cfg.uploaded_folder) / f"{dest.stem}_{int(datetime.now().timestamp())}{dest.suffix}"
                            shutil.move(video_path, str(dest))
                            self.log("info", f"Đã dời file sang: {dest}")

                        if processed_idx < total:
                            if cfg.anti_bot_mode:
                                try:
                                    await upload_page.mouse.wheel(0, random.randint(180, 420))
                                except Exception:
                                    pass
                            self.log("info", f"Nghỉ tự nhiên {cfg.post_delay_min_ms}-{cfg.post_delay_max_ms} ms trước video kế tiếp...")
                            await self.sleep_ms(cfg.post_delay_min_ms, cfg.post_delay_max_ms)

                    except CancelledJobError:
                        raise
                    except Exception as exc:
                        failed += 1
                        self.log("error", f"❌ [{processed_idx}/{total}] Lỗi khi xử lý {fname}: {exc}")
                        results.append({"video": fname, "product_id": prod_id, "status": "error", "detail": str(exc)})
                        await self.discard_current_upload(upload_page, cfg)
                        await self.sleep_ms(2500, 4500)

        self.set_progress(
            total,
            total,
            f"Hoàn tất: Thành công {succeeded} | Bỏ qua SP lỗi {skipped} | Lỗi {failed} (Tổng {total})",
        )
        return {
            "total": total,
            "succeeded": succeeded,
            "skipped": skipped,
            "failed": failed,
            "dead_products": sorted(dead_products),
            "results": results,
        }
