import asyncio
import json
import os
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from gpm_client import DEFAULT_MCP_URL, GPMLoginClient, discover_default_token, extract_product_id
from tiktok_engine import (
    CancelledJobError,
    HumanRoutineScheduler,
    JobSettings,
    TikTokUploadRunner,
    compute_schedule_slot,
    group_videos_by_product,
    resolve_base_schedule_str,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
SETTINGS_FILE = BASE_DIR / "settings.json"


def default_settings() -> Dict[str, Any]:
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    return {
        "mcp_url": DEFAULT_MCP_URL,
        "bearer_token": discover_default_token(),
        "default_profile_id": "",
        "video_folder": r"f:\GPMLoginGlobal\TikTokAutoUploader\Video UpLoad\lamdepcungbap",
        "v_limit": 0,
        "post_mode": "schedule",
        "schedule_mode": "human_smart",
        "schedule_date": tomorrow,
        "schedule_time": "08:00",
        "schedule_start_time": "AUTO",
        "schedule_gap_minutes": 60,
        "max_posts_per_day": 10,
        "group_by_product": True,
        "auto_generate_caption": True,
        "skip_missing_product": True,
        "delete_after_upload": True,
        "visibility": "Mọi người",
        "high_quality": True,
        "allow_comment": True,
        "allow_reuse": True,
        "content_disclosure": False,
        "disclosure_your_brand": True,
        "disclosure_branded": False,
        "aigc_label": False,
        "audience_18_plus": False,
        "caption_text": "Sản phẩm tiện ích chất lượng cao, giá siêu hời! #review #tiktokshop #xuhuong ",
        "anti_bot_mode": True,
        "warmup_min_ms": 5000,
        "warmup_max_ms": 12000,
        "action_delay_min_ms": 1200,
        "action_delay_max_ms": 2800,
        "typing_delay_ms": 35,
        "post_delay_min_ms": 12000,
        "post_delay_max_ms": 24000,
        "cookie_file": r"f:\GPMLoginGlobal\TiktokUntitled\cookies_tiktok.json",
        "use_cookie_login": False,
        "auto_backup_cookie": True,
        "move_uploaded": False,
        "uploaded_folder": r"F:\Video OutPut SkillAutoVeo\uploaded_videos",
        "close_browser_after": False,
        "watch_enabled": False,
        "watch_interval_sec": 60,
    }


def load_settings() -> Dict[str, Any]:
    cfg = default_settings()
    if SETTINGS_FILE.exists():
        try:
            saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            cfg.update(saved)
        except Exception:
            pass
    if not cfg.get("bearer_token"):
        cfg["bearer_token"] = discover_default_token()
    return cfg


def save_settings(cfg: Dict[str, Any]) -> None:
    SETTINGS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


STATE: Dict[str, Any] = {
    "settings": load_settings(),
    "active_browsers": {},
    "job": {
        "status": "idle",
        "current": 0,
        "total": 0,
        "status_text": "Sẵn sàng",
        "started_at": None,
        "finished_at": None,
        "last_summary": None,
    },
    "logs": [],
    "history": [],
    "external_queue": [],
}

gpm = GPMLoginClient(
    mcp_url=STATE["settings"]["mcp_url"],
    bearer_token=STATE["settings"]["bearer_token"],
)

stop_event = asyncio.Event()
job_task: Optional[asyncio.Task] = None
watch_task: Optional[asyncio.Task] = None


def append_log(level: str, message: str) -> None:
    entry = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "level": level,
        "message": message,
    }
    STATE["logs"].append(entry)
    if len(STATE["logs"]) > 600:
        STATE["logs"] = STATE["logs"][-600:]


def update_progress(current: int, total: int, status_text: str) -> None:
    STATE["job"]["current"] = current
    STATE["job"]["total"] = total
    STATE["job"]["status_text"] = status_text


app = FastAPI(title="GPM TikTok Shop Auto Uploader Pro", version="2.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConfigUpdateModel(BaseModel):
    settings: Dict[str, Any]


class CreateProfileModel(BaseModel):
    name: str
    raw_proxy: str = ""
    note: str = ""


class UpdateProxyModel(BaseModel):
    raw_proxy: str


class StartBrowserModel(BaseModel):
    remote_debugging_port: Optional[int] = None
    window_size: Optional[str] = "1280,820"


class CookieActionModel(BaseModel):
    cookie_file: str


class ScanVideosModel(BaseModel):
    video_folder: str
    v_limit: int = 0
    post_mode: str = "schedule"
    schedule_mode: str = "human_smart"
    schedule_date: str = ""
    schedule_time: str = "20:55"
    schedule_start_time: str = "AUTO"
    schedule_gap_minutes: int = 60
    max_posts_per_day: int = 10
    group_by_product: bool = True


class StartJobModel(BaseModel):
    profile_id: str
    video_paths: List[str] = []
    video_folder: str = ""
    v_limit: int = 0
    post_mode: str = "schedule"
    schedule_mode: str = "human_smart"
    schedule_date: str = ""
    schedule_time: str = "20:55"
    schedule_start_time: str = "AUTO"
    schedule_gap_minutes: int = 60
    max_posts_per_day: int = 10
    group_by_product: bool = True
    auto_generate_caption: bool = False
    skip_missing_product: bool = True
    delete_after_upload: bool = False
    visibility: str = "Mọi người"
    high_quality: bool = True
    allow_comment: bool = True
    allow_reuse: bool = True
    content_disclosure: bool = False
    disclosure_your_brand: bool = True
    disclosure_branded: bool = False
    aigc_label: bool = False
    audience_18_plus: bool = False
    caption_text: str = ""
    anti_bot_mode: bool = True
    warmup_min_ms: int = 5000
    warmup_max_ms: int = 12000
    action_delay_min_ms: int = 1200
    action_delay_max_ms: int = 2800
    typing_delay_ms: int = 35
    post_delay_min_ms: int = 12000
    post_delay_max_ms: int = 24000
    cookie_file: str = ""
    use_cookie_login: bool = False
    auto_backup_cookie: bool = True
    move_uploaded: bool = True
    uploaded_folder: str = ""
    close_browser_after: bool = False
    remote_debugging_port: Optional[int] = None


class ExternalEnqueueModel(BaseModel):
    profile_id: Optional[str] = None
    video_path: Optional[str] = None
    video_paths: List[str] = []
    caption_text: Optional[str] = None
    auto_generate_caption: Optional[bool] = None
    post_mode: Optional[str] = None
    schedule_mode: Optional[str] = None
    schedule_date: Optional[str] = None
    schedule_time: Optional[str] = None
    schedule_start_time: Optional[str] = None
    max_posts_per_day: Optional[int] = None
    delete_after_upload: Optional[bool] = None
    skip_missing_product: Optional[bool] = None
    visibility: Optional[str] = None
    high_quality: Optional[bool] = None
    allow_comment: Optional[bool] = None
    allow_reuse: Optional[bool] = None
    content_disclosure: Optional[bool] = None
    aigc_label: Optional[bool] = None
    audience_18_plus: Optional[bool] = None


class WatchToggleModel(BaseModel):
    enabled: bool
    interval_sec: int = 60
    profile_id: Optional[str] = None


def _is_tcp_open(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.8)
        return s.connect_ex((host, int(port))) == 0


async def _wait_tcp_open(host: str, port: int, timeout_sec: float = 6.0) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _is_tcp_open(host, port):
            return True
        await asyncio.sleep(0.5)
    return _is_tcp_open(host, port)


async def ensure_profile_ws_url(profile_id: str, port: Optional[int] = None) -> str:
    # Tự làm sạch hậu tố :True / :False thừa ở cuối chuỗi raw_proxy (nếu user dán dư làm sai mật khẩu proxy SOCKS5/HTTP)
    try:
        prof_info = await gpm.get_profile(profile_id)
        p_data = prof_info.get("data", {}) if isinstance(prof_info, dict) else {}
        raw_px = (p_data.get("raw_proxy") or "").strip()
        if raw_px.endswith(":True") or raw_px.endswith(":False") or raw_px.endswith(":true") or raw_px.endswith(":false"):
            cleaned_px = raw_px.rsplit(":", 1)[0]
            append_log("warning", f"Tự động chuẩn hoá chuỗi proxy bị dư hậu tố '{raw_px.rsplit(':', 1)[1]}' cho profile {profile_id}.")
            await gpm.update_profile(profile_id, raw_proxy=cleaned_px)
    except Exception:
        pass

    res = await gpm.start_profile(profile_id, remote_debugging_port=port, skip_proxy_check=True)
    data = res.get("data", {}) if isinstance(res, dict) else {}
    r_port = data.get("remote_debugging_port")

    # Chờ tối đa 5s cho trình duyệt mở cổng CDP; nếu vẫn đóng (do user tắt cửa sổ tay trước đó) -> stop_profile rồi bật lại mới!
    if r_port and not await _wait_tcp_open("127.0.0.1", int(r_port), timeout_sec=5.0):
        append_log("warning", f"Phát hiện phiên trình duyệt cũ (Port {r_port}) đã đóng tay -> đang khởi chạy lại trình duyệt mới...")
        try:
            await gpm.stop_profile(profile_id)
        except Exception:
            pass
        await asyncio.sleep(1.5)
        res = await gpm.start_profile(profile_id, remote_debugging_port=port, skip_proxy_check=True)
        data = res.get("data", {}) if isinstance(res, dict) else {}
        r_port = data.get("remote_debugging_port")
        if r_port:
            await _wait_tcp_open("127.0.0.1", int(r_port), timeout_sec=12.0)

    ws_url = data.get("websocket_debugging_url") or ""
    ws_url = ws_url.replace("ws://localhost:", "ws://127.0.0.1:").replace("http://localhost:", "http://127.0.0.1:")
    p_name = data.get("addition_info", {}).get("profile_name", profile_id)
    if not ws_url and r_port:
        ws_url = f"http://127.0.0.1:{r_port}"
    if not ws_url:
        raise RuntimeError(f"GPM Login không trả về websocket_debugging_url cho profile {profile_id}: {res}")
    STATE["active_browsers"][profile_id] = {
        "port": r_port,
        "ws_url": ws_url,
        "profile_name": p_name,
    }
    return ws_url


def _build_job_settings_from_dict(d: Dict[str, Any]) -> JobSettings:
    return JobSettings(
        profile_id=d["profile_id"],
        video_paths=d.get("video_paths") or [],
        video_folder=d.get("video_folder", ""),
        v_limit=int(d.get("v_limit", 0)),
        post_mode=d.get("post_mode", "schedule"),
        schedule_mode=d.get("schedule_mode", "human_smart"),
        schedule_date=d.get("schedule_date", ""),
        schedule_time=d.get("schedule_time", "20:55"),
        schedule_start_time=d.get("schedule_start_time", "AUTO"),
        schedule_gap_minutes=int(d.get("schedule_gap_minutes", 60)),
        max_posts_per_day=int(d.get("max_posts_per_day", 10)),
        group_by_product=bool(d.get("group_by_product", True)),
        auto_generate_caption=bool(d.get("auto_generate_caption", False)),
        skip_missing_product=bool(d.get("skip_missing_product", True)),
        delete_after_upload=bool(d.get("delete_after_upload", False)),
        visibility=d.get("visibility", "Mọi người"),
        high_quality=bool(d.get("high_quality", True)),
        allow_comment=bool(d.get("allow_comment", True)),
        allow_reuse=bool(d.get("allow_reuse", True)),
        content_disclosure=bool(d.get("content_disclosure", False)),
        disclosure_your_brand=bool(d.get("disclosure_your_brand", True)),
        disclosure_branded=bool(d.get("disclosure_branded", False)),
        aigc_label=bool(d.get("aigc_label", False)),
        audience_18_plus=bool(d.get("audience_18_plus", False)),
        caption_text=d.get("caption_text", ""),
        anti_bot_mode=bool(d.get("anti_bot_mode", True)),
        warmup_min_ms=int(d.get("warmup_min_ms", 5000)),
        warmup_max_ms=int(d.get("warmup_max_ms", 12000)),
        action_delay_min_ms=int(d.get("action_delay_min_ms", 1200)),
        action_delay_max_ms=int(d.get("action_delay_max_ms", 2800)),
        typing_delay_ms=int(d.get("typing_delay_ms", 35)),
        post_delay_min_ms=int(d.get("post_delay_min_ms", 12000)),
        post_delay_max_ms=int(d.get("post_delay_max_ms", 24000)),
        cookie_file=d.get("cookie_file", ""),
        use_cookie_login=bool(d.get("use_cookie_login", False)),
        auto_backup_cookie=bool(d.get("auto_backup_cookie", True)),
        move_uploaded=bool(d.get("move_uploaded", False)),
        uploaded_folder=d.get("uploaded_folder", ""),
        close_browser_after=bool(d.get("close_browser_after", False)),
        remote_debugging_port=d.get("remote_debugging_port"),
    )


async def _execute_job(cfg: JobSettings) -> None:
    global job_task
    stop_event.clear()
    STATE["job"]["status"] = "running"
    STATE["job"]["started_at"] = datetime.now().strftime("%H:%M:%S")
    STATE["job"]["finished_at"] = None
    STATE["job"]["last_summary"] = None
    update_progress(0, 0, "Đang khởi chạy Profile GPM Login...")
    append_log("info", f"🚀 Bắt đầu phiên chạy trên Profile ID: {cfg.profile_id}")

    try:
        ws_url = await ensure_profile_ws_url(cfg.profile_id, cfg.remote_debugging_port)
        b_info = STATE["active_browsers"].get(cfg.profile_id, {})
        append_log("success", f"Đã kết nối trình duyệt '{b_info.get('profile_name')}' (Port: {b_info.get('port')})")

        runner = TikTokUploadRunner(append_log, update_progress, stop_event)
        summary = await runner.run(ws_url, cfg)

        if cfg.close_browser_after:
            append_log("info", "Đang đóng trình duyệt sau khi hoàn tất...")
            await gpm.stop_profile(cfg.profile_id)
            STATE["active_browsers"].pop(cfg.profile_id, None)

        STATE["job"]["status"] = "completed"
        STATE["job"]["last_summary"] = summary
        STATE["history"].insert(
            0,
            {
                "time": datetime.now().strftime("%d/%m %H:%M:%S"),
                "profile_id": cfg.profile_id,
                "mode": cfg.post_mode,
                "total": summary["total"],
                "succeeded": summary["succeeded"],
                "skipped": summary.get("skipped", 0),
                "failed": summary["failed"],
            },
        )
        STATE["history"] = STATE["history"][:30]
        append_log(
            "success",
            f"🎉 Hoàn tất chiến dịch! Thành công: {summary['succeeded']} | Bỏ qua SP lỗi: {summary.get('skipped', 0)} | Lỗi: {summary['failed']}",
        )
    except CancelledJobError as ce:
        STATE["job"]["status"] = "stopped"
        STATE["job"]["status_text"] = "Đã dừng bởi người dùng"
        append_log("warning", f"⏹ {ce}")
    except Exception as exc:
        STATE["job"]["status"] = "error"
        STATE["job"]["status_text"] = f"Lỗi: {exc}"
        append_log("error", f"💥 Phiên chạy dừng do lỗi: {exc}")
    finally:
        STATE["job"]["finished_at"] = datetime.now().strftime("%H:%M:%S")
        job_task = None
        if STATE["external_queue"]:
            next_cfg = STATE["external_queue"].pop(0)
            append_log("info", f"📥 Đang lấy tác vụ kế tiếp từ hàng đợi (còn {len(STATE['external_queue'])} chờ)...")
            job_task = asyncio.create_task(_execute_job(next_cfg))


async def _watch_folder_loop() -> None:
    global job_task
    append_log("info", "👁️ Đã bật chế độ Tự động Canh Thư mục (Watch Folder).")
    while STATE["settings"].get("watch_enabled"):
        try:
            interval = max(15, int(STATE["settings"].get("watch_interval_sec", 60)))
            await asyncio.sleep(interval)
            if not STATE["settings"].get("watch_enabled"):
                break
            if STATE["job"]["status"] == "running" or job_task is not None:
                continue
            s = STATE["settings"]
            pid = s.get("default_profile_id", "").strip()
            v_folder = s.get("video_folder", "").strip()
            if not pid or not v_folder or not Path(v_folder).exists():
                continue
            files = sorted(
                str(p)
                for p in Path(v_folder).iterdir()
                if p.is_file() and p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm")
            )
            if files:
                append_log("info", f"👁️ Watch Folder phát hiện {len(files)} video mới -> tự động kích hoạt Upload!")
                cfg = _build_job_settings_from_dict({**s, "profile_id": pid})
                job_task = asyncio.create_task(_execute_job(cfg))
        except asyncio.CancelledError:
            break
        except Exception as exc:
            append_log("warning", f"Watch Folder cảnh báo: {exc}")
    append_log("info", "👁️ Đã tắt chế độ Tự động Canh Thư mục.")


# ==============================================================================
# BUILT-IN STREAMABLE HTTP MCP SERVER (/mcp) FOR AI AGENTS
# ==============================================================================
MCP_TOOLS_CATALOG: List[Dict[str, Any]] = [
    {
        "name": "list_tiktok_profiles",
        "description": "Liệt kê danh sách các Profile trình duyệt TikTok trong GPM Login (ID, tên kênh, proxy đang gắn, trạng thái đang mở).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "Từ khóa tìm tên profile (tùy chọn)"},
            },
        },
    },
    {
        "name": "scan_video_folder",
        "description": "Quét thư mục chứa video (.mp4/.mov), gom cụm sản phẩm và xem trước lịch hẹn giờ thông minh.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "video_folder": {"type": "string"},
                "v_limit": {"type": "integer", "description": "0 = toàn bộ video"},
                "post_mode": {"type": "string", "enum": ["post_now", "schedule", "draft"]},
                "schedule_mode": {"type": "string", "enum": ["auto", "custom", "human_smart"]},
                "schedule_start_time": {"type": "string"},
                "schedule_gap_minutes": {"type": "integer"},
                "max_posts_per_day": {"type": "integer"},
            },
        },
    },
    {
        "name": "start_tiktok_upload",
        "description": (
            "Khởi chạy chiến dịch tự động thêm sản phẩm Trang trưng bày, gom cụm 3 video cùng sản phẩm, tự sinh Caption + Hashtag theo tên sản phẩm, "
            "bỏ qua các sản phẩm bị xoá/không tồn tại, hẹn lịch thông minh theo khung giờ sinh hoạt (tối đa N bài/ngày) và tự xoá file video sau khi đăng xong."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile_id": {"type": "string"},
                "video_paths": {"type": "array", "items": {"type": "string"}},
                "video_folder": {"type": "string"},
                "v_limit": {"type": "integer", "description": "0 = xử lý toàn bộ thư mục"},
                "caption_text": {"type": "string"},
                "auto_generate_caption": {"type": "boolean", "description": "True = Tự viết caption + hashtag biến thiên theo tên sản phẩm thực tế"},
                "group_by_product": {"type": "boolean", "description": "True = Gom các video cùng 1 sản phẩm thành cụm liên tiếp"},
                "skip_missing_product": {"type": "boolean", "description": "True = Bỏ qua video nếu sản phẩm đã bị xoá hoặc hết hàng"},
                "delete_after_upload": {"type": "boolean", "description": "True = Xoá file video ngay sau khi đăng/hẹn lịch thành công"},
                "post_mode": {"type": "string", "enum": ["post_now", "schedule", "draft"]},
                "schedule_mode": {"type": "string", "enum": ["auto", "custom", "human_smart"], "description": "human_smart = Chia giờ sinh hoạt con người ngẫu nhiên, tối đa max_posts_per_day video/ngày"},
                "schedule_start_time": {"type": "string"},
                "schedule_gap_minutes": {"type": "integer", "description": "Khoảng cách phút cơ sở giữa các video cùng cụm sản phẩm (mặc định 60 phút)"},
                "max_posts_per_day": {"type": "integer", "description": "Giới hạn số video tối đa trên 1 ngày (mặc định 10)"},
                "visibility": {"type": "string", "enum": ["Mọi người", "Bạn bè", "Chỉ mình tôi"]},
                "high_quality": {"type": "boolean"},
                "allow_comment": {"type": "boolean"},
                "allow_reuse": {"type": "boolean"},
                "content_disclosure": {"type": "boolean"},
                "aigc_label": {"type": "boolean"},
                "audience_18_plus": {"type": "boolean"},
                "anti_bot_mode": {"type": "boolean"},
                "move_uploaded": {"type": "boolean"},
            },
        },
    },
    {
        "name": "get_upload_status",
        "description": "Xem tiến độ chiến dịch đang chạy, kết quả tổng kết (last_summary) và 40 dòng nhật ký mới nhất.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "stop_upload_job",
        "description": "Dừng ngay tiến trình đăng video đang chạy.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "set_profile_proxy",
        "description": "Gắn hoặc thay đổi Proxy cho một Profile TikTok trên GPM Login.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "profile_id": {"type": "string"},
                "raw_proxy": {"type": "string"},
            },
            "required": ["profile_id", "raw_proxy"],
        },
    },
]


async def _dispatch_mcp_tool(name: str, args: Dict[str, Any]) -> Any:
    global job_task
    s = dict(STATE["settings"])

    if name == "list_tiktok_profiles":
        res = await gpm.list_profiles(page=1, page_size=100, search=args.get("search", ""))
        items = res.get("data", {}).get("data", []) if isinstance(res, dict) else []
        for it in items:
            it["active_session"] = STATE["active_browsers"].get(it.get("id"))
        return {"total": len(items), "profiles": items}

    if name == "scan_video_folder":
        folder_str = (args.get("video_folder") or s.get("video_folder") or "").strip()
        req = ScanVideosModel(
            video_folder=folder_str,
            v_limit=int(args.get("v_limit", s.get("v_limit", 0))),
            post_mode=args.get("post_mode", s.get("post_mode", "schedule")),
            schedule_mode=args.get("schedule_mode", s.get("schedule_mode", "human_smart")),
            schedule_start_time=args.get("schedule_start_time", "AUTO"),
            schedule_gap_minutes=int(args.get("schedule_gap_minutes", s.get("schedule_gap_minutes", 60))),
            max_posts_per_day=int(args.get("max_posts_per_day", s.get("max_posts_per_day", 10))),
            group_by_product=bool(args.get("group_by_product", True)),
        )
        return await scan_videos(req)

    if name == "start_tiktok_upload":
        pid = (args.get("profile_id") or s.get("default_profile_id") or "").strip()
        if not pid:
            prof_res = await gpm.list_profiles(page=1, page_size=5)
            prof_list = prof_res.get("data", {}).get("data", []) if isinstance(prof_res, dict) else []
            if len(prof_list) == 1:
                pid = prof_list[0]["id"]
            else:
                raise ValueError("Vui lòng truyền profile_id (gọi list_tiktok_profiles để lấy danh sách ID).")

        merged = {**s, "profile_id": pid}
        for k, v in args.items():
            if v is not None:
                merged[k] = v

        # Đồng bộ cấu hình mới lên Dashboard UI
        for k, v in merged.items():
            if k in STATE["settings"]:
                STATE["settings"][k] = v
        STATE["settings"]["default_profile_id"] = pid
        save_settings(STATE["settings"])

        cfg = _build_job_settings_from_dict(merged)
        if STATE["job"]["status"] == "running" or job_task is not None:
            STATE["external_queue"].append(cfg)
            append_log("info", f"🤖 [MCP AI] Đã xếp vào hàng đợi #{len(STATE['external_queue'])} cho Profile {pid[:8]}")
            return {"started": False, "queued": True, "queue_position": len(STATE["external_queue"])}
        else:
            append_log(
                "info",
                f"🤖 [MCP AI] Khởi chạy chiến dịch Upload ({cfg.post_mode}/{cfg.schedule_mode}, auto_caption={cfg.auto_generate_caption}, delete_after={cfg.delete_after_upload})",
            )
            job_task = asyncio.create_task(_execute_job(cfg))
            return {
                "started": True,
                "queued": False,
                "profile_id": pid,
                "post_mode": cfg.post_mode,
                "schedule_mode": cfg.schedule_mode,
                "message": "Đã bắt đầu chạy ngầm! Gọi get_upload_status để theo dõi tiến độ.",
            }

    if name == "get_upload_status":
        return {
            "job": STATE["job"],
            "queue_size": len(STATE["external_queue"]),
            "recent_logs": STATE["logs"][-40:],
        }

    if name == "stop_upload_job":
        stop_event.set()
        append_log("warning", "🤖 [MCP AI] AI đã gửi tín hiệu dừng tiến trình.")
        return {"stopped_signal_sent": True}

    if name == "set_profile_proxy":
        pid = args["profile_id"]
        raw_proxy = args.get("raw_proxy", "").strip()
        res = await gpm.update_profile(pid, raw_proxy=raw_proxy)
        append_log("success", f"🤖 [MCP AI] Đã cập nhật Proxy cho Profile {pid[:8]}")
        return {"ok": True, "result": res}

    raise ValueError(f"Unknown MCP tool: {name}")


async def _handle_single_jsonrpc(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = msg.get("method", "")
    req_id = msg.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "tiktok-uploader", "version": "2.2.0"},
                "instructions": (
                    "MCP điều khiển GPM TikTok Shop Auto Uploader Pro v2.2. "
                    "Hỗ trợ gom nhóm 3 video/sản phẩm, tự viết Caption + Hashtag theo tên sản phẩm, "
                    "hẹn lịch theo giờ sinh hoạt con người (tối đa 10 video/ngày), bỏ qua sản phẩm lỗi và tự xoá file đã đăng."
                ),
            },
        }

    if req_id is None:
        return None

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS_CATALOG}}

    if method == "tools/call":
        params = msg.get("params") or {}
        t_name = params.get("name", "")
        t_args = params.get("arguments") or {}
        try:
            out = await _dispatch_mcp_tool(t_name, t_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


@app.post("/mcp")
async def mcp_post_endpoint(request: Request) -> Response:
    payload = await request.json()
    session_id = request.headers.get("mcp-session-id") or str(uuid.uuid4().hex)
    headers = {"Mcp-Session-Id": session_id}

    if isinstance(payload, list):
        responses = []
        for item in payload:
            r = await _handle_single_jsonrpc(item)
            if r is not None:
                responses.append(r)
        if not responses:
            return Response(status_code=202, headers=headers)
        return JSONResponse(content=responses, headers=headers)

    resp = await _handle_single_jsonrpc(payload)
    if resp is None:
        return Response(status_code=202, headers=headers)
    return JSONResponse(content=resp, headers=headers)


@app.get("/mcp")
async def mcp_get_endpoint() -> Response:
    return Response(status_code=405)


@app.delete("/mcp")
async def mcp_delete_endpoint() -> Response:
    return Response(status_code=200)


# ==============================================================================
# REST API ENDPOINTS
# ==============================================================================
@app.get("/api/config")
async def get_config() -> Dict[str, Any]:
    return {"ok": True, "settings": STATE["settings"]}


@app.post("/api/config")
async def update_config(body: ConfigUpdateModel) -> Dict[str, Any]:
    STATE["settings"].update(body.settings)
    save_settings(STATE["settings"])
    gpm.update_credentials(STATE["settings"]["mcp_url"], STATE["settings"]["bearer_token"])
    append_log("info", "💾 Đã lưu cấu hình hệ thống.")
    return {"ok": True, "settings": STATE["settings"]}


@app.post("/api/gpm/test")
async def test_gpm() -> Dict[str, Any]:
    try:
        info = await gpm.test_connection()
        return {"ok": True, **info}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/gpm/profiles")
async def list_gpm_profiles(search: str = "") -> Dict[str, Any]:
    try:
        res = await gpm.list_profiles(page=1, page_size=100, search=search)
        items = res.get("data", {}).get("data", []) if isinstance(res, dict) else []
        for it in items:
            pid = it.get("id")
            it["active_session"] = STATE["active_browsers"].get(pid)
        return {"ok": True, "profiles": items}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gpm/profiles/create")
async def create_gpm_profile(body: CreateProfileModel) -> Dict[str, Any]:
    try:
        res = await gpm.create_profile(name=body.name, raw_proxy=body.raw_proxy, note=body.note)
        append_log("success", f"Đã tạo Profile mới: {body.name}")
        return {"ok": True, "result": res}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gpm/profiles/{profile_id}/proxy")
async def update_gpm_profile_proxy(profile_id: str, body: UpdateProxyModel) -> Dict[str, Any]:
    try:
        res = await gpm.update_profile(profile_id, raw_proxy=body.raw_proxy.strip())
        if body.raw_proxy.strip():
            try:
                await gpm.create_proxy(body.raw_proxy.strip())
            except Exception:
                pass
        append_log("success", f"Đã cập nhật Proxy cho Profile {profile_id[:8]}...")
        return {"ok": True, "result": res}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gpm/profiles/{profile_id}/start")
async def start_gpm_profile(profile_id: str, body: StartBrowserModel) -> Dict[str, Any]:
    try:
        res = await gpm.start_profile(
            profile_id,
            remote_debugging_port=body.remote_debugging_port,
            window_size=body.window_size,
            skip_proxy_check=True,
        )
        data = res.get("data", {}) if isinstance(res, dict) else {}
        STATE["active_browsers"][profile_id] = {
            "port": data.get("remote_debugging_port"),
            "ws_url": data.get("websocket_debugging_url"),
            "profile_name": data.get("addition_info", {}).get("profile_name", profile_id),
        }
        append_log("success", f"Đã mở trình duyệt Profile '{STATE['active_browsers'][profile_id]['profile_name']}' (Port: {data.get('remote_debugging_port')})")
        return {"ok": True, "data": data}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gpm/profiles/{profile_id}/stop")
async def stop_gpm_profile(profile_id: str) -> Dict[str, Any]:
    try:
        res = await gpm.stop_profile(profile_id)
        STATE["active_browsers"].pop(profile_id, None)
        append_log("info", f"Đã đóng trình duyệt Profile {profile_id[:8]}...")
        return {"ok": True, "result": res}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gpm/profiles/{profile_id}/cookies/export")
async def export_profile_cookies(profile_id: str, body: CookieActionModel) -> Dict[str, Any]:
    try:
        ws_url = await ensure_profile_ws_url(profile_id)
        runner = TikTokUploadRunner(append_log, update_progress, asyncio.Event())
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(ws_url)
            ctx = browser.contexts[0]
            count = await runner.export_cookies(ctx, body.cookie_file)
        append_log("success", f"🍪 Đã xuất {count} cookies của Profile {profile_id[:8]} ra: {body.cookie_file}")
        return {"ok": True, "count": count, "file": body.cookie_file}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/gpm/profiles/{profile_id}/cookies/import")
async def import_profile_cookies(profile_id: str, body: CookieActionModel) -> Dict[str, Any]:
    try:
        ws_url = await ensure_profile_ws_url(profile_id)
        runner = TikTokUploadRunner(append_log, update_progress, asyncio.Event())
        from playwright.async_api import async_playwright

        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(ws_url)
            ctx = browser.contexts[0]
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            count = await runner.import_cookies(ctx, body.cookie_file)
            await page.goto("https://www.tiktok.com/", wait_until="domcontentloaded", timeout=60000)
        append_log("success", f"🍪 Đã nạp {count} cookies vào Profile {profile_id[:8]} và tải lại TikTok!")
        return {"ok": True, "count": count}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/videos/scan")
async def scan_videos(body: ScanVideosModel) -> Dict[str, Any]:
    folder = Path(body.video_folder.strip())
    if not folder.exists() or not folder.is_dir():
        return {"ok": False, "error": f"Thư mục không tồn tại: {body.video_folder}", "total_in_folder": 0, "videos": []}

    all_files = sorted(
        str(p) for p in folder.iterdir() if p.is_file() and p.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm")
    )
    total_in_folder = len(all_files)
    selected_paths = all_files[: body.v_limit] if (body.v_limit and body.v_limit > 0) else all_files

    groups = group_videos_by_product(selected_paths) if body.group_by_product else [(extract_product_id(v), [v]) for v in selected_paths]

    base_sched = resolve_base_schedule_str(
        body.schedule_mode,
        body.schedule_date,
        body.schedule_time,
        body.schedule_start_time,
    )
    human_sched = HumanRoutineScheduler(
        max_per_day=body.max_posts_per_day,
        intra_group_base_min=body.schedule_gap_minutes or 60,
        seed=42,
    )

    items = []
    idx = 0
    for raw_pid, g_vids in groups:
        pid = "" if raw_pid.startswith("__NO_PRODUCT_") else raw_pid
        for v_i, vp in enumerate(g_vids):
            idx += 1
            if idx > 100:
                break
            p_obj = Path(vp)
            sched_preview = ""
            if body.post_mode == "schedule":
                if body.schedule_mode == "human_smart":
                    dt = human_sched.next_slot(prod_id=pid, remaining_in_this_group=(len(g_vids) - v_i))
                else:
                    dt = compute_schedule_slot(base_sched, idx - 1, body.schedule_gap_minutes)
                sched_preview = dt.strftime("%d/%m/%Y %H:%M")
            items.append(
                {
                    "index": idx,
                    "name": p_obj.name,
                    "path": vp,
                    "size_mb": round(p_obj.stat().st_size / (1024 * 1024), 2),
                    "product_id": pid,
                    "pdp_url": f"https://shop.tiktok.com/vn/pdp/{pid}" if pid else "",
                    "schedule_preview": sched_preview,
                }
            )
    return {
        "ok": True,
        "total_in_folder": total_in_folder,
        "selected_count": len(selected_paths),
        "product_groups_count": len(groups),
        "videos": items,
    }


@app.get("/api/system/pick-folder")
async def pick_folder() -> Dict[str, Any]:
    def _open_dialog() -> str:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(title="Chọn thư mục Video")
        root.destroy()
        return chosen or ""

    chosen = await asyncio.to_thread(_open_dialog)
    return {"ok": True, "path": os.path.normpath(chosen) if chosen else ""}


@app.get("/api/system/pick-file")
async def pick_file() -> Dict[str, Any]:
    def _open_dialog() -> str:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askopenfilename(title="Chọn file")
        root.destroy()
        return chosen or ""

    chosen = await asyncio.to_thread(_open_dialog)
    return {"ok": True, "path": os.path.normpath(chosen) if chosen else ""}


@app.post("/api/jobs/start")
async def start_job(body: StartJobModel) -> Dict[str, Any]:
    global job_task
    if STATE["job"]["status"] == "running" or job_task is not None:
        raise HTTPException(status_code=409, detail="Đang có một phiên chạy hoạt động. Hãy đợi xong hoặc bấm Dừng trước.")

    payload = body.model_dump()
    saved_keys = [k for k in payload.keys() if k not in ("profile_id", "video_paths", "remote_debugging_port")]
    STATE["settings"]["default_profile_id"] = body.profile_id
    for k in saved_keys:
        STATE["settings"][k] = payload[k]
    save_settings(STATE["settings"])

    cfg = _build_job_settings_from_dict(payload)
    job_task = asyncio.create_task(_execute_job(cfg))
    return {"ok": True, "message": "Đã bắt đầu phiên chạy Auto Upload!"}


@app.post("/api/jobs/stop")
async def stop_job() -> Dict[str, Any]:
    stop_event.set()
    append_log("warning", "⏳ Đã gửi tín hiệu DỪNG tiến trình...")
    return {"ok": True}


@app.post("/api/logs/clear")
async def clear_logs() -> Dict[str, Any]:
    STATE["logs"] = []
    return {"ok": True}


@app.get("/api/jobs/state")
async def get_job_state() -> Dict[str, Any]:
    return {
        "ok": True,
        "job": STATE["job"],
        "logs": STATE["logs"][-150:],
        "history": STATE["history"],
        "queue_size": len(STATE["external_queue"]),
        "watch_enabled": bool(STATE["settings"].get("watch_enabled", False)),
        "active_browsers": STATE["active_browsers"],
    }


@app.post("/api/watch/toggle")
async def toggle_watch(body: WatchToggleModel) -> Dict[str, Any]:
    global watch_task
    STATE["settings"]["watch_enabled"] = body.enabled
    STATE["settings"]["watch_interval_sec"] = max(15, body.interval_sec)
    if body.profile_id:
        STATE["settings"]["default_profile_id"] = body.profile_id
    save_settings(STATE["settings"])

    if watch_task and not watch_task.done():
        watch_task.cancel()
        watch_task = None

    if body.enabled:
        watch_task = asyncio.create_task(_watch_folder_loop())

    return {"ok": True, "watch_enabled": body.enabled}


@app.post("/api/external/enqueue")
async def external_enqueue(body: ExternalEnqueueModel) -> Dict[str, Any]:
    global job_task
    s = dict(STATE["settings"])
    pid = (body.profile_id or s.get("default_profile_id") or "").strip()
    if not pid:
        raise HTTPException(status_code=400, detail="Thiếu profile_id.")

    vpaths = list(body.video_paths)
    if body.video_path:
        vpaths.insert(0, body.video_path)
    if not vpaths:
        raise HTTPException(status_code=400, detail="Thiếu đường dẫn video_path cần upload.")

    for vp in vpaths:
        if not Path(vp).exists():
            raise HTTPException(status_code=404, detail=f"Không tìm thấy file video: {vp}")

    merged = {
        **s,
        "profile_id": pid,
        "video_paths": vpaths,
        "v_limit": len(vpaths),
    }
    for k, v in body.model_dump().items():
        if v is not None and k not in ("video_path", "video_paths", "profile_id"):
            merged[k] = v

    cfg = _build_job_settings_from_dict(merged)

    if STATE["job"]["status"] == "running" or job_task is not None:
        STATE["external_queue"].append(cfg)
        append_log("info", f"📥 [API Ngoài] Đã xếp hàng đợi {len(vpaths)} video cho Profile {pid[:8]}")
        return {"ok": True, "queued": True, "queue_position": len(STATE["external_queue"])}
    else:
        append_log("info", f"⚡ [API Ngoài] Nhận lệnh upload ngay {len(vpaths)} video!")
        job_task = asyncio.create_task(_execute_job(cfg))
        return {"ok": True, "queued": False, "started": True}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def root_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))
