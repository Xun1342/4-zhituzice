"""Flask 应用工厂。

职责边界（计划书 5.9.1）：本文件与 src/web/api/ 归后端，只做路由注册、
服务连接、错误码处理。页面与样式在 templates/ 与 static/，由前端负责。
两边通过 docs/api.md 对接，不通过改对方代码解决分歧。
"""
from __future__ import annotations

import os
import time

from flask import Flask, g, jsonify, render_template, request

from src.common.config import cfg
from src.common.errors import E_EXTRACT_FAILED, E_FORMAT_UNSUPPORTED
from src.common.log import get_logger
from src.common.response import api_err
from src.web.api.routes import bp
from src.web.api.studio import bp as studio_bp


def create_app() -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")

    max_bytes = int(float(cfg("upload_max_mb", 20)) * 1024 * 1024)
    # 多留 1MB 余量给 multipart 头与 boundary：真正的文件大小由 upload 按
    # upload_max_mb 精确判，这里只用来在解析前挡住超大请求体（防写满盘）
    app.config["MAX_CONTENT_LENGTH"] = max_bytes + 1024 * 1024
    app.config["JSON_AS_ASCII"] = False
    app.json.ensure_ascii = False

    app.register_blueprint(bp)
    app.register_blueprint(studio_bp)

    log = get_logger("web")

    @app.before_request
    def _mark_start():
        g.t0 = time.perf_counter()

    @app.after_request
    def _log_request(resp):
        # 超过 300ms 记 WARNING，演示时一眼能看出哪一步慢（KB 首检索曾经要 1.6 秒）
        dt = (time.perf_counter() - getattr(g, "t0", time.perf_counter())) * 1000
        (log.warning if dt > 300 else log.debug)("%s %s -> %s %.0fms",
                                                 request.method, request.path, resp.status_code, dt)
        return resp

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/workbench")
    def workbench():
        return render_template("workbench.html")

    @app.get("/studio")
    def studio():
        """对话式推演：一句话起手，左边聊、右边出方案。"""
        return render_template("studio.html")

    @app.get("/market")
    def market_page():
        return render_template("market.html")

    @app.get("/mirror")
    def mirror_page():
        return render_template("mirror.html")

    @app.errorhandler(413)
    def too_large(_):
        return jsonify(api_err(E_FORMAT_UNSUPPORTED,
                               f"上传超过 {cfg('upload_max_mb', 20)}MB 限制")), 413

    @app.errorhandler(404)
    def not_found(_):
        return jsonify(api_err(E_FORMAT_UNSUPPORTED, "接口不存在，请对照 docs/api.md")), 404

    @app.errorhandler(Exception)
    def on_error(exc):
        # 绝不把堆栈返回给用户，只给错误码与可读提示
        app.logger.exception("unhandled: %s %s", request.method, request.path)
        return jsonify(api_err(E_EXTRACT_FAILED, "服务内部错误，已记录日志")), 200

    return app


app = create_app()

if __name__ == "__main__":
    # 默认不开 debug：调试器在公网等于把代码和变量暴露出去。
    # 本地要看调试信息时显式设 ZHITU_DEBUG=1。
    app.run(host=os.getenv("ZHITU_HOST", "127.0.0.1"),
            port=int(os.getenv("ZHITU_PORT", "8000")),
            debug=os.getenv("ZHITU_DEBUG") == "1")
