# 小程序 API 正式部署清单

目标结构：

```text
微信小程序
    ↓ HTTPS
Nginx（api.example.com）
    ↓ 127.0.0.1:8787
Python 小程序 API
    ↓
`/srv/score_tracker/data/` 下的
scores.db + teachers.json + platform.db + photos/
teachers/<老师标识>/scores.db + teachers/<老师标识>/photos/
```

## 服务器准备

- 使用中国大陆云服务器，并完成域名 ICP 备案
- 安装 Python 3.11 或更高版本
- 创建运行目录 `/opt/score_tracker_cloud`
- 不要把 `.streamlit/secrets.toml`、正式数据库或密钥提交到 Git

## 环境变量

创建 `/etc/jiaowu/miniapp.env`，只放服务端配置和密钥：

```text
SCORE_TRACKER_STORAGE_MODE=local
SCORE_TRACKER_DATA_ROOT=/srv/score_tracker/data
MINIAPP_TOKEN_SECRET=这里填一段随机长字符串
WECHAT_APPID=小程序 AppID
WECHAT_APPSECRET=小程序 AppSecret
```

`WECHAT_APPSECRET` 和 `MINIAPP_TOKEN_SECRET` 只保存在服务器。该文件权限应为
`600`，属主为 `jiaowu`，由 systemd `EnvironmentFile` 读取；不要写进仓库，也不要放进小程序代码或截图。

没有配置微信变量时，账号密码登录仍可用，微信登录接口会返回“暂未开通”。

异地备份凭据单独放在 `/etc/jiaowu/offsite.env`，权限同样为 `600`：

```text
OFFSITE_S3_ENDPOINT=https://对象存储服务地址
OFFSITE_S3_BUCKET=私有备份桶
OFFSITE_S3_REGION=区域
OFFSITE_S3_ACCESS_KEY=访问密钥
OFFSITE_S3_SECRET_KEY=私密密钥
OFFSITE_S3_PREFIX=zhipu/production
```

不要把该文件内容打印到终端或聊天。对象存储桶必须设为私有；当前上传包是
gzip 压缩包，不上传公网，也不依赖客户端加密。如果合规要求静态加密，应在
对象存储服务端开启 SSE，或另行增加服务端加密方案。

## systemd

把以下文件放到 `/etc/systemd/system/`：

```text
miniapp-api.service
jiaowu-web.service
jiaowu-backup.service
jiaowu-backup.timer
jiaowu-offsite-backup.service
jiaowu-offsite-backup.timer
```

然后执行：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now miniapp-api jiaowu-web
sudo systemctl status miniapp-api jiaowu-web
sudo systemctl enable --now jiaowu-backup.timer jiaowu-offsite-backup.timer
systemctl list-timers --all | grep jiaowu
```

本地备份每天约 03:20 运行；异地备份每天约 04:10 运行。`Persistent=true`
会让服务器关机错过执行时间后在开机时补跑。

## Nginx

把 `nginx-miniapp.conf.example` 里的域名和证书路径改成自己的，
放到 Nginx 的 `sites-available`，启用后再执行：

```bash
sudo nginx -t
sudo systemctl reload nginx
```

微信公众平台需要配置的服务器域名是：

```text
https://api.example.com
```

不能填写 IP、`localhost`、带端口的地址或没有 HTTPS 的地址。

## 上线前检查

```bash
curl -fsS https://api.example.com/api/health
```

返回 `"ok": true` 后，再把小程序 `miniprogram/config.js` 的
`apiBaseUrl` 改成正式 HTTPS 地址，上传代码并提交审核。

正式数据必须先备份；API 与网页端必须共用同一份本地 SQLite。服务器启用
`SCORE_TRACKER_STORAGE_MODE=local` 后，Supabase 整库下载/上传入口会被关闭，
`database/` 只作为旧云端数据的只读存档。新备份写入
`/srv/score_tracker/server-backups/`，必须使用 SQLite `backup()` 接口。

## 手动备份、异地上传与恢复

立即做一份人工备份（`manual_*` 名称永远不会被 30 天清理）：

```bash
sudo -u jiaowu /opt/score_tracker_cloud/.venv/bin/python \
  /opt/score_tracker_cloud/tools/local_backup.py \
  --source-root /srv/score_tracker/data \
  --backup-root /srv/score_tracker/server-backups \
  --label manual_20261111_pre_change \
  --confirm-local-data
```

手动上传最新一份备份：

```bash
sudo systemctl start jiaowu-offsite-backup.service
sudo journalctl -u jiaowu-offsite-backup.service -n 30 --no-pager
```

从对象存储恢复到空目录：

```bash
sudo -u jiaowu /opt/score_tracker_cloud/.venv/bin/python \
  /opt/score_tracker_cloud/tools/offsite_backup.py download \
  --key zhipu/production/备份文件名.tar.gz \
  --output /srv/score_tracker/restore-check-20261111
```

恢复脚本会安全解压，校验 `manifest.json`、数据库 SHA256、`PRAGMA quick_check`、
逐表数量、`teachers.json` 和照片聚合哈希；目标目录非空时拒绝覆盖。

## 保留策略

- 自动备份目录只认 `YYYY-MM-DD_HHMMSS`；
- 超过 30 天的自动备份会被删除；
- `manual_*` 和所有非日期目录永不自动清理；
- 备份包含 default 库、平台库、每位老师的 `teachers/<slug>/scores.db`，
  以及 default 和每位老师的 `photos/`；
- 异地备份上传后会立即 GET 回读并比较 SHA256。
