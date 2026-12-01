# 1.4.0 部署清单（待确认，尚未执行）

适用前提：

- 网页端和小程序 API 同机运行；
- 两者共用 `/srv/score_tracker/data/` 下的同一份本地 SQLite；
- API 只监听 `127.0.0.1:8787`，由 Nginx 反向代理；
- 正式数据库写入只走这一台服务器，不再让 Streamlit Cloud 和服务器分别整库上传；
- 发布分支是 `release/1.4.0`，**不操作 `main`**。

本清单只用于用户确认后执行。当前未部署、未改线上数据、未执行服务器备份。

## 本轮只读核对记录（2026-11-11，未改服务器）

- 根分区：`/dev/vda2` 总容量 `40G`，已用 `6.4G`，可用 `32G`；
- 数据目录：`/srv` 约 `233M`，`/opt` 约 `481M`；
- 服务器备份目录 `/srv/score_tracker/server-backups` 约 `160M`；
- 备份目录当前有 `495` 个文件、`163,225,288` 字节；
- 现有 `manual_*` 目录 6 个；
- `systemctl list-timers --all` 当前没有看到 `jiaowu-backup.timer` 或异地备份定时器。

容量结论：

- 10 位老师 × 250MB 运行数据 = 约 `2.5GB`，运行数据本身可以放进 `32G` 可用空间；
- 当前备份实现是每日完整快照，30 天最坏情况约为 `2.5GB × 30 = 75GB`，
  再加上运行数据、平台库和系统占用，**40G 磁盘不够**；
- 在不改变备份策略前，不能把“250MB × 10 位老师”当作已满足的容量承诺；
- 上线前必须二选一：扩大磁盘到至少约 `90GB`（预留安全空间），或改为
  增量/异地方案并重新验证 30 天保留策略。

## 执行原则

1. 每一步先验证，再进入下一步；验证失败立即停止。
2. 服务器备份必须使用 SQLite `backup()` 接口，不能直接 `cp` 正在写入的 `.db` 文件。
3. 密钥只从 `/etc/jiaowu/miniapp.env` 读取，权限 `600`，不打印到终端、日志、聊天或提交记录。
4. API 使用 `SCORE_TRACKER_STORAGE_MODE=local`，`database/` 只作为旧云端存档，不再整库下载或上传覆盖。
5. 正式学生照片和试卷不拿本地假数据、审核库数据或测试账号验证。
6. 任何回滚都不覆盖唯一的人工备份；回滚前先保留现场快照。

## 第 0 步：只在服务器上做只读预检

执行人：维护者。

```bash
df -h
df -B1
sudo du -sh /srv/score_tracker/data /srv/score_tracker/server-backups 2>/dev/null || true
sudo systemctl status jiaowu-backup.timer jiaowu-offsite-backup.timer 2>/dev/null || true
sudo systemctl list-timers --all | grep jiaowu || true
```

验证：

- 记录根分区总容量、已用容量、可用容量；
- 记录 `data/`、`server-backups/` 的真实占用；
- 定时器存在且下一次触发时间可见；本轮实际没有看到 `jiaowu` 定时器，
  因此不能把自动备份视为已运行。

失败/回滚：

- 这是只读检查，不改文件；命令失败先修 SSH、权限或 systemd 查询环境，不进入备份。

## 第 1 步：部署前人工备份（第一个实际写操作）

执行人：维护者。

```bash
sudo -u jiaowu /opt/score_tracker_cloud/.venv/bin/python \
  /opt/score_tracker_cloud/tools/local_backup.py \
  --source-root /srv/score_tracker/data \
  --backup-root /srv/score_tracker/server-backups \
  --label manual_20261111_pre_1.4.0 \
  --confirm-local-data
```

验证：

```bash
BACKUP=/srv/score_tracker/server-backups/manual_20261111_pre_1.4.0
sudo test -f "$BACKUP/manifest.json"
sudo -u jiaowu /opt/score_tracker_cloud/.venv/bin/python -m json.tool \
  "$BACKUP/manifest.json" >/dev/null
sudo find "$BACKUP" -type f -printf '%s %p\n' | sort -n | tail
sudo du -sh "$BACKUP"
```

还要核对：

- `manifest.json` 中每个数据库都有 SHA256 和逐表数量；
- `scores.db`、`platform.db`、`teachers.json` 均存在；
- 照片文件数和 manifest 中 `photos.file_count` 一致；
- 在临时目录用 `tools/rehearse_backup_restore.py` 或恢复流程做一次 `quick_check`；
- 记录备份目录的文件数、总字节数、数据库数量和照片数量。

失败/回滚：

- 备份脚本失败：停止，不部署；
- 备份目录已存在且非空：脚本会拒绝覆盖，改为新的 `manual_*` 名称，不能删除旧备份；
- `quick_check` 失败：停止，保留现场，先排查源库或磁盘，不启动新版本。

## 第 2 步：确认发布代码与依赖

执行人：维护者。

```bash
cd /opt/score_tracker_cloud
git fetch origin release/1.4.0
git status --short
git rev-parse HEAD
git show --stat --oneline origin/release/1.4.0
/opt/score_tracker_cloud/.venv/bin/python -m unittest discover -s tests -v
/opt/score_tracker_cloud/.venv/bin/python -m py_compile \
  app.py course_management.py user_management.py cloud_store.py \
  teacher_registry.py admin_console.py miniapp_api/server.py
```

验证：

- 工作区没有未说明的本地修改；
- 测试全部通过，没有跳过关键权限测试；
- 编译命令退出码为 `0`；
- 只使用 `release/1.4.0`，不把 `main` 合并进来。

失败/回滚：

- 检查失败：不切换服务，保持旧版本运行；
- 代码已拉取但未启动服务时，使用 `git checkout -- .` 或切回上一个已验证 commit；不要删除用户数据。

## 第 3 步：确认本地主库路径和连接设置

执行人：维护者。

```bash
sudo stat -c '%U:%G %a %n' /etc/jiaowu/miniapp.env
sudo grep -E '^(SCORE_TRACKER_STORAGE_MODE|SCORE_TRACKER_DATA_ROOT|MINIAPP_TOKEN_SECRET|WECHAT_APPID|WECHAT_APPSECRET)=' \
  /etc/jiaowu/miniapp.env | sed 's/=.*$/=<已设置>/'
```

验证：

- 环境文件属主和权限为 `jiaowu:jiaowu 600`；
- `SCORE_TRACKER_STORAGE_MODE=local`；
- `SCORE_TRACKER_DATA_ROOT=/srv/score_tracker/data`；
- 所有密钥值均显示为“已设置”，不显示实际内容；
- API 的服务文件包含 `--host 127.0.0.1`。

失败/回滚：

- 不修改环境文件的内容；权限或变量不正确时停止，按部署文档修正后再继续；
- 若误改环境文件，恢复上一份权限为 `600` 的配置副本，并重启前先验证服务。

## 第 4 步：验证 SQLite WAL、busy_timeout 和 foreign_keys

执行人：维护者。

```bash
/opt/score_tracker_cloud/.venv/bin/python - <<'PY'
from pathlib import Path
from sqlite_factory import sqlite_connection
root = Path('/srv/score_tracker/data')
for path in [root / 'scores.db', root / 'platform.db']:
    conn = sqlite_connection(path)
    try:
        print(path.name, conn.execute('PRAGMA journal_mode').fetchone()[0])
        print(path.name, conn.execute('PRAGMA busy_timeout').fetchone()[0])
        print(path.name, conn.execute('PRAGMA foreign_keys').fetchone()[0])
    finally:
        conn.close()
PY
```

验证：

- `scores.db` 和 `platform.db` 的 `journal_mode` 为 `wal`；
- 新连接的 `busy_timeout` 大于 `0`；
- 新连接的 `foreign_keys` 为 `1`；
- 网页端和 API 都使用统一的 `sqlite_connection()`，不存在旧的直连入口。

失败/回滚：

- 不直接用 `sqlite3` 命令行改 WAL；
- 先停 API 和网页，保留数据库备份，修复连接工厂或配置后再启动；
- 无法确认连接设置时不上线，继续使用旧服务。

## 第 5 步：启动暂存实例并验证

执行人：维护者。

```bash
sudo systemctl daemon-reload
sudo systemctl enable jiaowu-miniapp jiaowu-web
sudo systemctl restart jiaowu-miniapp jiaowu-web
sudo systemctl status jiaowu-miniapp jiaowu-web --no-pager
curl -fsS http://127.0.0.1:8787/api/health
```

验证：

- 两个服务均为 `active (running)`；
- 健康接口返回 `"ok":true`；
- `ss -lntp` 显示 API 只监听 `127.0.0.1:8787`，没有监听公网 IP；
- 日志中不出现环境变量值、密码、微信 AppSecret 或 token。

失败/回滚：

```bash
sudo systemctl stop jiaowu-miniapp jiaowu-web
sudo journalctl -u jiaowu-miniapp -u jiaowu-web -n 100 --no-pager
```

修复代码或配置后重新执行本步；停止期间旧 Streamlit 站点仍可作为只读/临时入口，但不能同时写同一份 SQLite。

## 第 6 步：审核库、体验入口和权限验收

执行人：维护者。

```bash
BASE=http://127.0.0.1:8787
curl -fsS -X POST "$BASE/api/auth/demo" \
  -H 'Content-Type: application/json' \
  -d '{"role":"teacher"}'
curl -fsS -X POST "$BASE/api/auth/demo" \
  -H 'Content-Type: application/json' \
  -d '{"role":"parent"}'
```

验证：

- 老师体验只能读取审核库，写入返回 `403 demo_read_only`；
- 家长体验首页至少有课程和成绩内容，不出现真实学生；
- 审核库已包含一个假家长、一个假孩子和已绑定关系；
- `/api/auth/demo` 连续请求超过限制时返回 `429 demo_rate_limited`；
- 绑定码 72 小时过期、任何后续接受均返回 `410 guardian_invite_used`；
- 平台管理员、停用账号、学生跨学生和跨文件请求均被拒绝。

失败/回滚：

- 只停止新 API，不改正式库；
- 恢复上一个审核库或重新生成审核假数据，禁止把真实学生数据复制进审核库；
- 体验入口不可用时先下线入口，不影响真实登录。

## 第 7 步：Nginx 和 HTTPS 分阶段验证

备案通过前：

- 80/443 未开放时不上正式证书；
- 仅允许本机 `127.0.0.1:8787` 测试，不把 HTTP 端口暴露给公网。

备案通过后：

```bash
sudo nginx -t
sudo systemctl reload nginx
curl -fsS https://api.example.com/api/health
curl -I http://api.example.com/
```

验证：

- 80 端口只返回 `301` 到 HTTPS；
- 443 返回 `200`；
- 证书链、域名、有效期正确；
- Nginx 向后端传递 `X-Real-IP`，API 不从公网直接暴露；
- `certbot renew --dry-run` 成功。

失败/回滚：

```bash
sudo nginx -t
sudo systemctl status nginx --no-pager
```

恢复上一份 Nginx 配置后 `nginx -t`，再 `reload`；证书失败时停止公网切换，保持本机验证。

## 第 8 步：微信后台和正式审核

执行人：用户 + 维护者。

检查：

- 小程序请求域名填写正式 HTTPS API 域名；
- 不使用 IP、`localhost`、带端口地址或未备案域名；
- 服务器类和隐私说明与小程序实际收集数据一致；
- 审核员账号只访问独立审核库；
- 审核库没有真实姓名、真实成绩、真实试卷或真实照片。

失败/回滚：

- 审核信息不一致时撤回提交或停在审核前，不把正式库给审核员；
- 不为了让审核通过而开放后台管理接口或关闭权限校验。

## 第 9 步：切换写入入口和停用旧 Streamlit 写站

执行人：用户确认后由维护者执行。

顺序：

1. 先在服务器完成 `manual_20261111_pre_1.4.0` 备份和恢复验证；
2. 再停止旧 Streamlit Cloud 的写入入口；
3. 确认旧站只读或已下线；
4. 确认服务器是唯一写入方；
5. 打开服务器网页端和小程序 API；
6. 用审核库完成一轮老师、家长、学生权限验收。

验证：

- 旧站不再产生 `database/` 或 `photos/` 上传；
- 服务器 `SCORE_TRACKER_STORAGE_MODE=local`；
- 网页端和小程序读到的学生、课程、成绩数量一致；
- 写一次测试课程后，网页端和小程序同时可见，但只写入服务器本地库。

失败/回滚：

- 立即停止服务器新服务，恢复旧站访问；
- 保留服务器现场和 `manual_*` 备份；
- 不允许旧站和新站同时写正式 SQLite。

## 第 10 步：正式验收和备份任务

```bash
sudo systemctl start jiaowu-backup.service
sudo systemctl status jiaowu-backup.service --no-pager
sudo systemctl list-timers --all | grep jiaowu
sudo journalctl -u jiaowu-backup.service -n 50 --no-pager
```

验证：

- 新增一份自动备份；
- manifest 中数据库数量、照片数量与实际一致；
- 30 天清理只删除自动日期目录，不删除 `manual_*`；
- 异地备份上传后用 SHA256 GET 回读一致；
- 从备份恢复到空临时目录后 `quick_check`、逐表数量、`teachers.json` 和照片聚合哈希一致。

失败/回滚：

- 备份失败不影响正常读取，但不能标记上线完成；
- 清理逻辑异常时先停 timer，保留全部备份并修复；
- 不做“为了腾空间删除最后一份人工备份”的操作。

## 上线后必须记录

- 发布 commit 和实际部署时间；
- 手动备份目录、文件数、总字节数、manifest 校验结果；
- 正式库学生/课程/成绩数量（只记数量，不打印姓名或成绩明细）；
- API、网页端、Nginx、systemd、备份 timer 的状态；
- 回滚使用的上一个 commit 和恢复步骤；
- 任何失败点，以及为什么没有继续下一步。
