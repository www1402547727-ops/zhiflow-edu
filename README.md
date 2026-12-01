# ZhiFlow 知序教务系统

面向独立老师与小班辅导的轻量级教务工作台，采用 **Streamlit 网页端 + 原生微信小程序 + 零额外第三方依赖 Python HTTP API + 独立 SQLite 分库架构**。

每一位通过小程序微信一键开通或后台创建的老师都拥有独立的 SQLite 数据库与图片目录，数据相互完全隔离，备份恢复与自建部署非常简单。

---

## 核心功能

### 老师端工作台
- **微信一键开通与免密直登**：新老师点「微信一键登录 → 免费开启工作台」即可获得独立教务空间，无需人工审批，随时改称呼；也支持账号密码登录与微信绑定已有账号。
- **排课与消课统计**：今日 / 本周 / 本月课表视图（支持班级请假不扣课时、一对一课时包与按次收款、按授课地点与月份自动汇总结算）。
- **学生名册与学籍升级**：支持按学校批量导入学生档案（自动区分不同学校的同名学生）；小学一年级至初三、高中高一至高三各自独立在每年 9 月自动升年级并封顶不变。
- **班课与一对一统一建档**：直接在名册建档同步分班或开设一对一，也可在班级/一对一页面从名册勾选学生。
- **成绩管理与试卷档案**：按「学校 → 年级 → 学科 → 考试分类」自动分层，支持跨学年归档与历史考试名单自动冻结；支持快速填写整段文本自动分拣错题/错因/知识点/试卷分析，以及共用试卷和个人答题卡上传管理。
- **自定义反馈与撰写接口**：内置课堂反馈模板与课次变量替换，支持老师单独配置个人的外部撰写接口与自定义提示模板。
- **家长微信邀请与名片分享**：一键生成 10 位家长绑定码转发给微信家长，支持分享不含学生隐私数据的个人公开推荐名片。

### 家长 / 学生端伴学
- **微信绑定码免密接入**：绑定后可查看孩子当日与近期课程、课堂反馈详情、历次成绩趋势、薄弱知识点与试卷/答题卡图片，支持一键生成学期学习报告。
- **多老师自动合流 / 多孩切换**：同一个微信绑定同一位孩子的多位任课老师时自动合流展示；绑定多个孩子或不同身份时可自由切换。

### 平台运营管理（Web 端 + 管理员入口）
- **多老师隔离名册 (`teachers.json`)**：按登录名路由到对应 `scores.db`，不混淆不同老师数据。
- **平台管理员看板**：查看各老师活跃度与使用统计、停用/启用账号、机构与老师导出、以及带同意记录和 30 分钟超时的临时只读查看审计。
- **独立演示体验数据**：内置与正式库完全隔离的演示端（老师端 / 家长端只读示例）。

---

## 目录结构

```text
.
├── app.py                   # Streamlit 网页端主入口（成绩、学生、登录与分库路由）
├── course_management.py     # 课程表、班级/一对一、授课与按地点结算
├── user_management.py       # 账号管理、密码校验与学生端页面
├── teacher_registry.py      # 老师名册与全局权限开关
├── admin_console.py         # 平台运营概览与机构/老师账号管理
├── impersonation.py         # 平台方临时只读查看（同意校验、超时与审计）
├── cloud_store.py           # 本地模式与云端存储（Supabase）同步适配
├── demo_org.py              # 演示机构生成与平台使用摘要
├── miniapp_api/             # 微信小程序后端 HTTP API（纯 Python 标准库）
│   ├── server.py            # 完整 REST API 服务
│   ├── demo_seed.py         # 生成独立演示/测试数据库工具
│   └── README.md            # 小程序 API 接口与启动说明
├── miniprogram/             # 原生微信小程序前端源码
│   ├── config.js            # 接口地址配置（默认连接公开体验后端，可按需修改）
│   ├── config.example.js    # 自建部署接口地址配置模板
│   └── pages/               # 登录、首页、课表、成绩、学生、反馈、我的等页面
├── deploy/                  # systemd 服务、Nginx 反代与定时备份配置示例
├── tools/                   # 备份恢复、账号运维与演练脚本
└── tests/                   # 后端 API、隔离性、权限与备份恢复自动化测试
```

---

## 快速开始

### 1. 运行环境要求
- Python 3.11+
- 依赖包仅 4 个（见 [requirements.txt](requirements.txt)）：`streamlit`、`pandas`、`pillow`、`requests`
- 如需运行小程序前端自动化检查，需要 Node.js 18+

```bash
pip install -r requirements.txt
```

### 2. 启动网页端（Streamlit）

```bash
streamlit run app.py
```

如需连接 Supabase 同步数据库快照与照片，请复制 [.streamlit/secrets.toml.example](.streamlit/secrets.toml.example) 为 `.streamlit/secrets.toml` 并填入你自己的 Supabase 项目配置（切勿将 `.streamlit/secrets.toml` 提交到 Git）。

### 3. 本地启动小程序后端 API（独立演示数据）

先用内置脚本生成一份全新临时演示数据（不会接触任何正式库）：

```bash
python -m miniapp_api.demo_seed --root ./.local-cache/demo --slug demo
```

启动后端 API 服务：

```bash
python miniapp_api/server.py   --db ./.local-cache/demo/scores.db   --data-root ./.local-cache/demo   --platform-db ./.local-cache/demo/platform.db   --roster ./.local-cache/demo/teachers.json   --host 127.0.0.1 --port 8787
```

Windows PowerShell 也可以直接运行：

```powershell
powershell.exe -ExecutionPolicy Bypass -File ./miniapp_api/start_local.ps1
```

健康检查：访问 `http://127.0.0.1:8787/api/health`，返回 `{"ok": true, ...}` 即正常。

### 4. 在微信开发者工具中运行小程序

1. 打开「微信开发者工具」，选择 **导入项目**，目录指向本仓库下的 `miniprogram/`。
2. 编辑 `miniprogram/project.config.json`，将 `appid` 替换为你的小程序 AppID（或暂时使用「测试号」调试）。
3. 接口地址配置（`miniprogram/config.js`）：
   - 默认保留了公开体验服务地址 `https://api.zhixubox.cn`，导入后可直接在体验环境浏览或测试；
   - **自建服务端时**，请参考 `miniprogram/config.example.js`，将 `apiBaseUrl` 改为你自己的本地测试地址（如 `http://127.0.0.1:8787`）或正式 HTTPS 域名。
4. 本地联调时在微信开发者工具「详情 → 本地设置」勾选「不校验合法域名」，或直接在小程序登录页连续点击左上角「序」字图标 **5 次**展开服务器地址栏切换。

### 5. 生产环境自建部署

生产部署（云服务器 + HTTPS Nginx + systemd 守护进程 + 每日 SQLite 热备份与对象存储异地备份）请参考：
- [deploy/README.md](deploy/README.md)
- [.env.example](.env.example)

> 注意：`WECHAT_APPID`、`WECHAT_APPSECRET`、`MINIAPP_TOKEN_SECRET` 只能保存在服务端环境变量文件中，绝不要写进小程序前端或提交到 Git 仓库。

---

## 运行测试

### 后端自动化测试

```bash
python -m unittest discover -s tests -v
# 或单独运行小程序 API 完整测试套件
python -m unittest tests.test_miniapp_api
```

### 小程序逻辑与页面测试

```bash
for f in miniprogram/tests/*.test.js; do node "$f"; done
```

---

## 体验与交流

- 如果你想先直接在微信里体验这套教务工作台，或交流独立老师使用场景与二开部署问题，欢迎添加微信 `mi0_0nt`（请注明来自 GitHub）。

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎学习、使用与二次开发。
