"""PyInstaller 打包入口。启动后端服务并在原生桌面窗口中打开。"""

import os, sys, threading

if getattr(sys, 'frozen', False):
    sys.path.insert(0, sys._MEIPASS)
else:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.main import app
import uvicorn

def _bounded_cli_args(max_args: int = 8, max_len: int = 512) -> list[str]:
    source = list(getattr(sys, "argv", [])[1:])
    if len(source) > max_args:
        raise ValueError("too many command line arguments")
    result = []
    for item in source:
        text = str(item)
        if len(text) > max_len:
            raise ValueError("command line argument is too long")
        result.append(text)
    return result

if __name__ == "__main__":
    host = "127.0.0.1"
    port = 8001
    cli_args = _bounded_cli_args()
    for i, arg in enumerate(cli_args):
        if arg == "--port" and i + 1 < len(cli_args):
            port = int(cli_args[i + 1])
        elif arg == "--host" and i + 1 < len(cli_args):
            host = cli_args[i + 1]
    if not (1 <= port <= 65535):
        raise ValueError("port out of range")
    if host not in {"127.0.0.1", "localhost", "0.0.0.0"}:
        raise ValueError("unsupported host")

    url = f"http://{host}:{port}" if port != 80 else f"http://{host}"

    # uvicorn 跑后台线程，主线程留给 pywebview（Windows GUI 要求）
    def _start_server():
        uvicorn.run(app, host=host, port=port, log_config={
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"default": {"format": "%(asctime)s %(levelname)s %(message)s"}},
            "handlers": {"default": {"class": "logging.StreamHandler", "formatter": "default"}},
            "loggers": {"uvicorn": {"handlers": ["default"], "level": "INFO"}},
        })

    threading.Thread(target=_start_server, daemon=True).start()

    # 主线程：等后端就绪后打开原生窗口
    import time
    time.sleep(3)
    import webview
    webview.create_window("无源侦察数据分析系统", url, width=1280, height=800, min_size=(960, 600))
    webview.start()
