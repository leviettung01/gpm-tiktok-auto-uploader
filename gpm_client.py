import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
import httpx


DEFAULT_MCP_URL = "http://127.0.0.1:9495/mcp"


def discover_default_token() -> str:
    """Auto-discover gpmlogin Bearer token from Antigravity mcp_config.json if available."""
    candidates = [
        Path.home() / ".gemini" / "config" / "mcp_config.json",
    ]
    for path in candidates:
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                srv = data.get("mcpServers", {}).get("gpmlogin", {})
                auth = srv.get("headers", {}).get("Authorization", "")
                if auth.lower().startswith("bearer "):
                    return auth[7:].strip()
        except Exception:
            pass
    return ""


class GPMLoginClient:
    """Client for GPM Login Streamable HTTP MCP Server (http://127.0.0.1:9495/mcp)."""

    def __init__(self, mcp_url: str = DEFAULT_MCP_URL, bearer_token: str = ""):
        self.mcp_url = mcp_url.strip() or DEFAULT_MCP_URL
        self.bearer_token = bearer_token.strip()
        self._session_id: Optional[str] = None
        self._req_id: int = 0

    def update_credentials(self, mcp_url: str, bearer_token: str) -> None:
        new_url = mcp_url.strip() or DEFAULT_MCP_URL
        new_tok = bearer_token.strip()
        if new_url != self.mcp_url or new_tok != self.bearer_token:
            self.mcp_url = new_url
            self.bearer_token = new_tok
            self._session_id = None

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _headers(self, include_session: bool = True) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.bearer_token:
            tok = self.bearer_token
            if not tok.lower().startswith("bearer "):
                tok = f"Bearer {tok}"
            headers["Authorization"] = tok
        if include_session and self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    @staticmethod
    def _parse_mcp_response(resp: httpx.Response) -> Any:
        ctype = resp.headers.get("content-type", "").lower()
        text = resp.text.strip()
        if not text:
            return {}
        if "text/event-stream" in ctype or text.startswith("event:") or text.startswith("data:"):
            last_data = None
            for line in text.splitlines():
                line = line.strip()
                if line.startswith("data:"):
                    payload = line[5:].strip()
                    if payload:
                        last_data = payload
            if last_data:
                return json.loads(last_data)
            return {}
        return json.loads(text)

    async def _ensure_session(self, client: httpx.AsyncClient, force: bool = False) -> None:
        if self._session_id and not force:
            return
        self._session_id = None
        init_payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "GPM-TikTok-Auto-Uploader", "version": "1.0.0"},
            },
        }
        resp = await client.post(self.mcp_url, json=init_payload, headers=self._headers(include_session=False))
        if resp.status_code == 401:
            raise RuntimeError("Sai hoặc thiếu Bearer Token của GPM Login (HTTP 401 Unauthorized). Hãy kiểm tra lại trong Cài đặt MCP của GPM Login.")
        resp.raise_for_status()
        sid = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id")
        if sid:
            self._session_id = sid
        notif_payload = {
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
        }
        await client.post(self.mcp_url, json=notif_payload, headers=self._headers(include_session=True))

    async def call_tool(self, tool_name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
        args = arguments or {}
        async with httpx.AsyncClient(timeout=35.0, trust_env=False) as client:
            for attempt in range(2):
                await self._ensure_session(client, force=(attempt > 0))
                payload = {
                    "jsonrpc": "2.0",
                    "id": self._next_id(),
                    "method": "tools/call",
                    "params": {
                        "name": tool_name,
                        "arguments": args,
                    },
                }
                resp = await client.post(self.mcp_url, json=payload, headers=self._headers(include_session=True))
                if resp.status_code in (400, 404) and attempt == 0:
                    continue
                if resp.status_code == 401:
                    raise RuntimeError("Bearer Token không hợp lệ (HTTP 401). Vui lòng cập nhật lại Token từ GPM Login.")
                resp.raise_for_status()
                body = self._parse_mcp_response(resp)
                if "error" in body:
                    err_msg = body["error"].get("message", str(body["error"]))
                    if ("session" in err_msg.lower() or "mismatch" in err_msg.lower()) and attempt == 0:
                        continue
                    raise RuntimeError(f"GPM MCP Error: {err_msg}")
                result = body.get("result", {})
                content = result.get("content", [])
                if content and isinstance(content, list):
                    first_text = content[0].get("text", "")
                    if first_text:
                        try:
                            return json.loads(first_text)
                        except Exception:
                            return {"raw": first_text, "isError": result.get("isError", False)}
                return result
        raise RuntimeError("Không thể kết nối tới GPM Login MCP.")

    async def test_connection(self) -> Dict[str, Any]:
        res = await self.call_tool("list_profiles", {"page": 1, "page_size": 5})
        data = res.get("data", {}) if isinstance(res, dict) else {}
        return {
            "ok": True,
            "total_profiles": data.get("total", 0),
            "sample_profiles": data.get("data", []),
        }

    async def list_profiles(self, page: int = 1, page_size: int = 100, search: str = "") -> Dict[str, Any]:
        args: Dict[str, Any] = {"page": page, "page_size": page_size, "sort": 0}
        if search.strip():
            args["search"] = search.strip()
        return await self.call_tool("list_profiles", args)

    async def get_profile(self, profile_id: str) -> Dict[str, Any]:
        return await self.call_tool("get_profile", {"id": profile_id})

    async def create_profile(self, name: str, raw_proxy: str = "", group_id: Optional[str] = None, note: str = "") -> Dict[str, Any]:
        args: Dict[str, Any] = {
            "name": name,
            "raw_proxy": raw_proxy.strip(),
            "timezone_base_on_ip": True,
            "is_language_base_on_ip": False,
            "fixed_language": "vi",
        }
        if group_id:
            args["group_id"] = group_id
        if note:
            args["note"] = note
        return await self.call_tool("create_profile", args)

    async def update_profile(self, profile_id: str, **kwargs: Any) -> Dict[str, Any]:
        args = {"id": profile_id, **kwargs}
        return await self.call_tool("update_profile", args)

    async def start_profile(
        self,
        profile_id: str,
        remote_debugging_port: Optional[int] = None,
        window_size: Optional[str] = None,
        window_pos: Optional[str] = None,
        skip_proxy_check: bool = False,
    ) -> Dict[str, Any]:
        args: Dict[str, Any] = {"id": profile_id}
        if remote_debugging_port:
            args["remote_debugging_port"] = int(remote_debugging_port)
        if window_size:
            args["window_size"] = window_size
        if window_pos:
            args["window_pos"] = window_pos
        if skip_proxy_check:
            args["skip_proxy_check"] = True
        return await self.call_tool("start_profile", args)

    async def stop_profile(self, profile_id: str) -> Dict[str, Any]:
        return await self.call_tool("stop_profile", {"id": profile_id})

    async def list_groups(self) -> Dict[str, Any]:
        return await self.call_tool("list_groups", {"page": 1, "page_size": 100})

    async def list_proxies(self) -> Dict[str, Any]:
        return await self.call_tool("list_proxies", {"page": 1, "page_size": 100})

    async def create_proxy(self, raw_proxy: str) -> Dict[str, Any]:
        return await self.call_tool("create_proxy", {"raw_proxy": raw_proxy.strip()})


def extract_product_id(video_path: str) -> str:
    """Extract leading product ID digits from filename e.g. 1732913216234489255_nv1_v1.mp4."""
    fname = os.path.basename(video_path)
    m = re.match(r"^(\d+)(?:_|\.mp4$|\.mov$|\.mkv$)", fname, flags=re.IGNORECASE)
    return m.group(1) if m else ""
