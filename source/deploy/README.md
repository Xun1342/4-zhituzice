# 部署说明（华为云 ECS · Nginx + Gunicorn + Flask）

> 预算 300 元，单机部署，不买云数据库、不买对象存储，附件落本地目录。
> 一键脚本：`sudo ZHITU_SRC=$(pwd) bash deploy/install.sh`；手工步骤见下。

---

## 零、从零开始：在华为云控制台点哪几步

这一节是"还没买机器"时看的；已经拿到公网 IP 的，直接跳到第四节。全程约 20 分钟，其中买机器后等 1–3 分钟开机。

**0.1 买一台 ECS**（控制台 → 服务列表 → 弹性云服务器 ECS → 购买）

| 选项 | 选什么 | 为什么 |
| --- | --- | --- |
| 计费模式 | 按需计费（演示期 1 个月，用完可退订） | 不用一次付一年 |
| 规格 | 通用计算型 s6/s7，**2 vCPU / 4 GiB** | 3 worker × 4 线程够用；1 核会在导出 docx 时排队 |
| 镜像 | 公共镜像 **Ubuntu 24.04 64bit**（22.04 也可） | 脚本用 apt；**不要选 EulerOS / CentOS**，apt 装不上 |
| 系统盘 | 40 GiB 高 IO | 工程 60 MB，导出件按每份 40 MB 估 |
| 网络 | 自动分配，**公网带宽 1 Mbit/s（按带宽计费）** | 首次可只买带宽，IP 随实例送 |
| 安全组 | 默认 default（只开 22） | 80 随后单独加规则 |
| 登录凭证 | 密码（自己设一个，别用生日） | 后面用 `ssh root@IP` |
| 数量 / 时长 | 1 台 / 1 个月 | 答辩前可续 |

价格以控制台结算页为准（约 110 元/月，另有学生认证优惠的话按页面实际价）。

**0.2 等实例"运行中"，抄下弹性公网 IP**（控制台 → 实例详情 → 弹性公网 IP）。这个 IP 就是评审访问地址，演示阶段不需要域名。

**0.3 放行 80 端口**（控制台 → 网络与安全 → 安全组 → 选中实例所在安全组 → 入方向 → 添加规则）

- 协议 TCP、端口 **80**、源地址 `0.0.0.0/0`、动作允许；
- 22 端口建议把源地址改成自己常用网络的固定 IP，别长期对全网开放。

**0.4 登录服务器**（本地 PowerShell 直接敲，Windows 10 以上自带 ssh）

```powershell
ssh root@<你的公网IP>        # 首次会问 yes/no，输 yes
```

登录后先确认系统是 Ubuntu：`cat /etc/os-release | head -3`，出现 `Ubuntu` 再往下走。

**0.5 把工程传上去**

```powershell
# 本地 PowerShell，在 zip 所在目录
scp "职途智策_工程快照_R14字段外置与前端_2026-11-27.zip" root@<公网IP>:/root/
```

```bash
# 服务器上
apt-get update -qq && apt-get install -y unzip
unzip -q /root/职途智策_工程快照_R14字段外置与前端_2026-11-27.zip -d /root/zhitu
ls /root/zhitu            # 应看到 src/ deploy/ config.yaml _run5000.py，没有多一层目录
```

**0.6 一键部署**

```bash
cd /root/zhitu
sudo ZHITU_SRC=$(pwd) bash deploy/install.sh
```

脚本 8 步：装 nginx/python3-venv/rsync → 建 zhitu 账号 → 同步到 `/opt/zhitu`（排除 `data/raw` 与图片，只带 `ocr_result.jsonl`）→ 建 venv 装 `requirements.txt` → 生成评审账号 → 装 systemd → 配 Nginx → 自检四页与 health。约 2–4 分钟，最后会打印四个页面的 HTTP 码。

**0.7 打开浏览器验收**

```
http://<公网IP>/          # 弹 Basic 认证，账号 review，密码见服务器 /root/zhitu_review_credential.txt
```

`cat /root/zhitu_review_credential.txt` 拿密码；验收完把这个文件从服务器删掉（`shred -u` 或 `rm -f`）。

**0.8 以后改代码怎么更新**

```powershell
scp "<新 zip>" root@<公网IP>:/root/
```
```bash
unzip -o -q /root/<新 zip> -d /root/zhitu && cd /root/zhitu && sudo ZHITU_SRC=$(pwd) bash deploy/install.sh
```

脚本是幂等的：代码与配置会更新，**`data/zhitu.db`、导出件、上传附件不会被 `--delete` 清掉**（第 3 步的排除清单就是干这个的）。

---

## 一、架构

```
浏览器 ── 80 ──► Nginx（Basic 认证 / 静态直出 / 反代 / 24MB 上传上限）
                    │
                    └─ 127.0.0.1:8001 ► Gunicorn（3 worker × 4 thread，gthread）
                                            │
                                            └─ Flask（7 接口 + 5 工具 + 4 页面）
                                                    │
                                                    └─ data/processed|real|mock（本地 JSON/CSV）
                                                       data/raw/uploads（上传附件）
                                                       data/processed/exports（导出的 docx）
```

- **进程**：`zhitu-web.service`（systemd，开机自启，挂了 5 秒后重启）
- **静态资源**：Nginx 直接出 `src/web/static/`，7 天缓存——首屏 3 秒的硬约束主要靠这条
- **上传**：Nginx 24MB（应用层 `MAX_CONTENT_LENGTH` 20MB，来自 `config.yaml: upload_max_mb`）
- **导出**：`/api/export` 单独放宽到 200 秒（首次要等 Word 算目录页码 25–30 秒）

## 二、关于"MySQL 与向量库装本机"的取舍

计划书写的是 MySQL + 向量库装本机。**当前实现没有关系库依赖**，如实说明：

| 组件 | 是否使用 | 原因 |
| --- | --- | --- |
| MySQL | 未启用 | 全部业务数据是版本化的 JSON/CSV（`data/processed`、`data/real`），没有事务、并发写、复杂查询需求。为了"有数据库"而硬加一层，只会让可复现性变差——换一份数据就要重新导库。 |
| 向量库 | 未启用在线服务 | 技能簇用的是离线算好的 `data/processed/skill_clusters/embeddings.npz`，查询时按记忆内积算，不需要在线向量数据库。 |
| 对象存储 | 不用 | 附件与导出件按计划书要求落本地目录（`data/raw/uploads`、`data/processed/exports`）。 |

若课程验收要求"必须看到 MySQL/向量库进程"，按附录 A 补装即可，但**不接入主链路**：
只做访问留痕，避免为了验收给可复现性增加变量。

## 三、资源配置与预算（300 元）

| 项 | 规格 | 费用 |
| --- | --- | --- |
| ECS | 2 核 4G，40G 系统盘，Ubuntu 24.04 | 约 110 元/月 × 2 个月 = 220 元 |
| 弹性公网 IP | 按带宽计费 1Mbps | 约 20 元/月 × 2 = 40 元 |
| 对象存储 / 云数据库 | 不买 | 0 |
| 合计 | | ≈ 260 元（留 40 元余量） |

磁盘占用：工程不含 `data/raw` 约 60MB；含上传/导出件按每份 40MB 估算，40G 盘足够。

## 四、一键部署

```bash
# 1) 把工程传到服务器（scp / git clone 均可），进入工程根
sudo ZHITU_SRC=$(pwd) bash deploy/install.sh
```

脚本会依次完成：装系统依赖 → 建 `zhitu` 服务账号 → rsync 工程到 `/opt/zhitu`（**排除 `data/raw` 的 278MB 原始文件**）→ 建 venv 装 `requirements.txt` → 生成评审 htpasswd → 装 systemd → 配 Nginx → 自检四页与 health。

完成后脚本把评审账号密码写到 `/root/zhitu_review_credential.txt`（600 权限），并提醒你下载后删除。

### 接大模型（可选，默认关）

课程评分表里"大模型"单占一分，要用就把 key 放到 systemd 的环境文件里，**不要写进 `config.yaml`，也不要提交进仓库**：

```bash
sudo mkdir -p /etc/zhitu
echo 'DEEPSEEK_API_KEY=sk-xxxxxxxx' | sudo tee /etc/zhitu/env >/dev/null
sudo chmod 600 /etc/zhitu/env
sudo -u zhitu /opt/zhitu/.venv/bin/pip install -r /opt/zhitu/requirements-llm.txt
sudo sed -i 's/^\(  enabled: \).*/\1true/' /opt/zhitu/config.yaml   # 或手工改 llm.enabled: true
sudo systemctl restart zhitu-web
sudo -u zhitu /opt/zhitu/.venv/bin/python /opt/zhitu/scripts/smoke_llm.py   # 自检 + 看调用统计
```

- service 里已写 `EnvironmentFile=-/etc/zhitu/env`，**文件不存在也能正常启动**（此时大模型层自动视为未启用）。
- 调用记录落 `data/processed/llm_calls.jsonl`，验收要的"使用次数与用途"直接 `tail` 这个文件，或跑 `smoke_llm.py` 看汇总。
- 换火山方舟：`config.yaml` 里 `provider: ark`、`base_url: https://ark.cn-beijing.volces.com/api/v3`、`model: <推理接入点 ID>`、`api_key_env: ARK_API_KEY`，其余不动。
- 容器/代理环境要放行到 `api.deepseek.com:443` 的出站；华为云默认安全组允许出站，无需加规则。

## 五、手工部署（不想用脚本时）

```bash
# 依赖
sudo apt update && sudo apt install -y nginx python3-venv apache2-utils rsync

# 账号与目录
sudo useradd --system --create-home --shell /usr/sbin/nologin zhitu
sudo mkdir -p /opt/zhitu
sudo rsync -a --exclude 'data/raw' --exclude 'data/images' ./ /opt/zhitu/
sudo mkdir -p /opt/zhitu/data/raw/uploads /opt/zhitu/data/processed/exports
sudo chown -R zhitu:zhitu /opt/zhitu/data

# 依赖安装（Linux 下 gunicorn 生效；winocr/pywin32 不会装）
sudo python3 -m venv /opt/zhitu/.venv
sudo /opt/zhitu/.venv/bin/pip install -r /opt/zhitu/requirements.txt

# 评审账号（仅浏览用，勿复用其他系统密码）
sudo htpasswd -bc /etc/nginx/.htpasswd_zhitu review '改成你的密码'
# 必须把组给 www-data，否则 nginx 读不到，四页全部 500
sudo chown root:www-data /etc/nginx/.htpasswd_zhitu && sudo chmod 640 /etc/nginx/.htpasswd_zhitu

# 服务
sudo install -m 644 /opt/zhitu/deploy/systemd/zhitu-web.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now zhitu-web

# Nginx
sudo install -m 644 /opt/zhitu/deploy/nginx/zhitu.conf /etc/nginx/conf.d/zhitu.conf
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

## 六、验收清单（部署完逐条打勾）

```bash
curl -s http://127.0.0.1:8001/api/health            # {"code":0,"status":"ok","limits":{...}}
for p in / /workbench /market /mirror; do
  curl -s -o /dev/null -w "$p -> %{http_code}\n" -u review:密码 http://127.0.0.1$p
done
```

- [ ] 四个页面都 200，未登录访问被 401 拦下
- [ ] `/api/health` 返回 `limits.upload_max_mb = 20`
- [ ] 上传一份 docx → 抽取出字段 → 进工作台能看到工具调用轨迹
- [ ] 工作台点「预算分配」能在依据抽屉里高亮「总成本」出处
- [ ] 导出建议书 docx 能下载，中文字体不乱码、表格不跨页
- [ ] `journalctl -u zhitu-web` 无 500 堆栈

## 七、常见故障

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| **四页全 500，但 `/api/health` 200** | htpasswd 属主是 root:root，nginx worker（www-data）读不到 | `chown root:www-data /etc/nginx/.htpasswd_zhitu && chmod 640 … && systemctl reload nginx`；`/var/log/nginx/error.log` 会写 `Permission denied` |
| 413 | 文件超过 24MB | 改 `nginx.conf` 的 `client_max_body_size`，同时改 `config.yaml: upload_max_mb` |
| 504（导出） | 导出超 200 秒或 Word COM 卡死 | 看 `journalctl`；无 Word 环境会跳过目录页码，属正常 |
| 502 | Gunicorn 没起来 | `systemctl status zhitu-web`，多为端口占用或依赖缺失 |
| 403 | 认证被拒（密码错或 htpasswd 内容不对） | 重新 `htpasswd -bc`，再 `chown root:www-data` + `chmod 640` |
| 首屏慢 | 静态资源没走 Nginx | 确认 `/static/` 的 `alias` 指向 `/opt/zhitu/src/web/static/` |

## 八、回滚

```bash
sudo systemctl stop zhitu-web
sudo rsync -a --delete /opt/zhitu.bak/ /opt/zhitu/     # 部署前先 cp -a /opt/zhitu /opt/zhitu.bak
sudo systemctl start zhitu-web
```

回滚只涉及代码与配置；`data/raw/uploads` 与 `data/processed/exports` 不进备份替换范围，避免丢评审期间的演示文件。

## 附录 A：若验收强制要求 MySQL / 向量库

```bash
sudo apt install -y mysql-server
sudo mysql -e "CREATE DATABASE zhitu_log; CREATE USER 'zhitu'@'localhost' IDENTIFIED BY '<密码>';
               GRANT INSERT ON zhitu_log.* TO 'zhitu'@'localhost';"
```

只建一张访问留痕表（`access_log`），由 Nginx `log_by_lua` 或日志轮转脚本写入；
**不进入 Flask 主链路**，也不在 `requirements.txt` 增加驱动依赖。
