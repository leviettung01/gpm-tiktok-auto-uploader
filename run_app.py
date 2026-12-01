import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

import uvicorn
from server import app


def is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def start_uvicorn(host: str, port: int) -> None:
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main() -> None:
    parser = argparse.ArgumentParser(description="GPM TikTok Shop Auto Uploader Pro")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mode", choices=["desktop", "browser", "headless"], default="desktop")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    already_running = is_port_in_use(args.host, args.port)

    if args.mode == "desktop":
        try:
            import webview

            if not already_running:
                srv_thread = threading.Thread(target=start_uvicorn, args=(args.host, args.port), daemon=True)
                srv_thread.start()
                for _ in range(20):
                    if is_port_in_use(args.host, args.port):
                        break
                    time.sleep(0.15)
            webview.create_window(
                "GPM TikTok Shop Auto Uploader Pro",
                url,
                width=1380,
                height=880,
                min_size=(1024, 700),
            )
            webview.start()
            return
        except Exception as exc:
            print(f"[Info] Opening in default browser ({exc})...")

    if args.mode in ("desktop", "browser"):
        if already_running:
            print(f"Server is already running. Opening {url} ...")
            webbrowser.open(url)
            return
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()

    if already_running:
        print(f"Server is already running at {url}")
        return

    print("============================================================")
    print(f" GPM TikTok Shop Auto Uploader Pro is running at: {url}")
    print(f" External API: POST {url}/api/external/enqueue")
    print("============================================================")
    start_uvicorn(args.host, args.port)


if __name__ == "__main__":
    main()
