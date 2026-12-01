#!/usr/bin/env bash
# 职途智策 · 华为云 ECS 一键部署（Ubuntu 22.04 / 24.04，2 核 4G）
#
# 用法（在工程根执行）：
#   sudo ZHITU_SRC=$(pwd) bash deploy/install.sh
#
# 做的事：建服务账号 → 拷工程 → 建 venv 装依赖 → 生成评审 htpasswd →
#        装 Gunicorn systemd 单元 → 配 Nginx 反代 → 自检 → 打印访问方式与密码位置。
# 幂等：重复执行只会更新代码与配置，不会清掉 data/raw/uploads 里已上传的文件。
set -euo pipefail

APP_DIR=${APP_DIR:-/opt/zhitu}
APP_USER=${APP_USER:-zhitu}
APP_PORT=${APP_PORT:-8001}
SRC=${ZHITU_SRC:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
REVIEW_USER=${REVIEW_USER:-review}
REVIEW_PASS=${REVIEW_PASS:-}
CRED_FILE=/root/zhitu_review_credential.txt

if [[ $EUID -ne 0 ]]; then
  echo "请用 sudo 执行：sudo ZHITU_SRC=$(pwd) bash deploy/install.sh" >&2
  exit 1
fi

echo "== 1/8 安装系统依赖 =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq nginx python3 python3-venv python3-pip apache2-utils rsync curl

echo "== 2/8 建服务账号 =="
id -u "$APP_USER" >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin "$APP_USER"

echo "== 3/8 同步工程到 $APP_DIR =="
mkdir -p "$APP_DIR"
# 原始采集文件（data/raw 里 278MB 的智联原始 CSV、年报 PDF）不进服务器：
# 线上只用 processed/real/mock 三份落库数据，原样拷过去只是白占磁盘。
#
# 运行时产物必须排除，否则 --delete 会把服务器上评审期间产生的数据清掉：
#   data/zhitu.db               决策日志/回填/纠错的 sqlite（最要紧，删了就丢档案）
#   data/processed/exports      导出的 docx
#   data/processed/crops        OCR 裁片
#   data/processed/calibration.json / llm_calls.jsonl / llm_semantic_cache.json
#   data/raw/uploads            上传的附件
# data/images 只带 ocr_result.jsonl（18KB 的统计产物），图片本身不带。
rsync -a --delete \
  --exclude 'data/raw' \
  --include 'data/images/ocr_result.jsonl' \
  --exclude 'data/images/*' \
  --exclude 'data/zhitu.db' \
  --exclude 'data/processed/exports' \
  --exclude 'data/processed/crops' \
  --exclude 'data/processed/tmp' \
  --exclude 'data/processed/calibration.json' \
  --exclude 'data/processed/llm_calls.jsonl' \
  --exclude 'data/processed/llm_semantic_cache.json' \
  --exclude '__pycache__' \
  --exclude '.venv' \
  --exclude '_srv.pid' \
  "$SRC"/ "$APP_DIR"/
mkdir -p "$APP_DIR/data/raw/uploads" "$APP_DIR/data/processed/exports"
chown -R "$APP_USER:$APP_USER" "$APP_DIR/data"

echo "== 4/8 建虚拟环境并装依赖 =="
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
"$APP_DIR/.venv/bin/python" -c "import flask, yaml, docx; print('依赖 OK')"

echo "== 5/8 生成评审账号 =="
if [[ -z "$REVIEW_PASS" ]]; then
  REVIEW_PASS=$(python3 - <<'PY'
import secrets, string
alphabet = string.ascii_letters + string.digits
print(''.join(secrets.choice(alphabet) for _ in range(12)))
PY
)
fi
htpasswd -bc /etc/nginx/.htpasswd_zhitu "$REVIEW_USER" "$REVIEW_PASS" >/dev/null
# nginx worker 以 www-data 身份运行。文件若是 root:root 640，nginx 打不开，
# 所有需要认证的请求会直接 500（error.log 写 Permission denied），只有免认证的 /api/health 正常。
chown root:www-data /etc/nginx/.htpasswd_zhitu
chmod 640 /etc/nginx/.htpasswd_zhitu
cat > "$CRED_FILE" <<EOF
职途智策评审入口（只读浏览用）
地址：http://<ECS 公网 IP>/
账号：$REVIEW_USER
密码：$REVIEW_PASS
生成时间：$(date '+%F %T')
EOF
chmod 600 "$CRED_FILE"

echo "== 6/8 装 systemd 单元 =="
install -m 644 "$APP_DIR/deploy/systemd/zhitu-web.service" /etc/systemd/system/zhitu-web.service
systemctl daemon-reload
systemctl enable --now zhitu-web
sleep 3
systemctl --no-pager --full status zhitu-web | head -n 12 || true

echo "== 7/8 配 Nginx =="
install -m 644 "$APP_DIR/deploy/nginx/zhitu.conf" /etc/nginx/conf.d/zhitu.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl enable --now nginx
systemctl reload nginx

echo "== 8/8 自检 =="
curl -fsS "http://127.0.0.1:$APP_PORT/api/health" | head -c 200; echo
for p in / /workbench /market /mirror; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -u "$REVIEW_USER:$REVIEW_PASS" "http://127.0.0.1$p")
  echo "  页面 $p -> HTTP $code"
done

cat <<EOF

部署完成。
  访问：http://<ECS 公网 IP>/        账号密码见 $CRED_FILE
  日志：journalctl -u zhitu-web -f
  静态资源直出、上传上限 24MB（应用层 20MB）、导出接口读超时 200s
  数据目录：$APP_DIR/data  （上传落 raw/uploads，导出落 processed/exports）

上线后请立刻做两件事：
  1) 华为云安全组只放 80 端口，22 端口限制来源 IP；
  2) 把 $CRED_FILE 下载到本地后从服务器删除，避免密码留在机器上。
EOF
