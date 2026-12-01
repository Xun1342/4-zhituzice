"""Windows 本地开发起服务（评审直接用这个最省事）。

生产环境不走这里：`deploy/gunicorn.conf.py` + systemd + Nginx，见 `deploy/README.md`。
监听地址与端口从环境变量读，路径按文件自身位置推——换机器、换端口都不用改代码。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from src.web.app import app  # noqa: E402

if __name__ == "__main__":
    host = os.getenv("ZHITU_HOST", "127.0.0.1")
    port = int(os.getenv("ZHITU_PORT", "5000"))
    app.run(host=host, port=port, threaded=True, use_reloader=False, debug=False)
