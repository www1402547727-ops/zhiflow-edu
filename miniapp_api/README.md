# 教务工作台小程序 API

这是微信小程序的第一版后端，直接读取现有 SQLite 表结构，不修改正式网页端代码，也不新增第三方依赖。

## 已实现

- 老师 / 学生账号密码登录
- 微信一键登录（支持新老师自助开通工作台、已有账号绑定、家长绑定码接入）
- 一个微信只能绑定一个账号，一个账号只能绑定一个微信
- 按 `teachers.json` 自动路由到该账号所属老师的数据库
- 今日、本周、本月课程
- 老师新增、修改、删除课程并确认“已上课”
- 重复确认不重复生成课时记录
- 学生档案、班级名单、一对一学生和授课地点
- 一对一课时续费、调整和流水
- 授课统计与按地点结算
- 考试分类、考试新建、编辑、删除
- 批量成绩录入、缺考/未录入状态、单学生详细录入
- 快速填写文本解析
- 共用试卷、学生答题卡上传、查看和删除
- 学生账号创建、重置密码、停用、启用、删除
- 学生只能查看自己的课程、成绩和文件
- 媒体文件 basename 校验与越权拦截
- HMAC 签名登录令牌
- 登录失败锁定并写平台审计
- 平台管理员不能通过 API 读取课程、成绩或试卷内容
- 老师无需确认体验版说明，登录不再受说明同意记录限制
- 老师创建学生账号时不再要求或记录监护人同意

平台总后台、机构管理和“代入查看”仍只在 Streamlit 网站提供。小程序当前
对齐老师和学生的日常教学功能，不扩大平台管理员的数据访问权限。

## 主要接口

```text
POST   /api/auth/login
POST   /api/auth/wechat
POST   /api/auth/wechat/bind
POST   /api/auth/wechat/register-teacher
GET    /api/home
GET    /api/courses
POST   /api/courses
PUT    /api/courses/{id}
DELETE /api/courses/{id}
POST   /api/courses/{id}/complete

GET    /api/students
POST   /api/students
GET    /api/students/{id}
PUT    /api/students/{id}
PUT    /api/classes/{id}/members

GET    /api/targets
POST   /api/classes
PUT    /api/classes/{id}
DELETE /api/classes/{id}
POST   /api/one-to-one
PUT    /api/one-to-one/{id}
DELETE /api/one-to-one/{id}
POST   /api/one-to-one/{id}/hours
GET    /api/one-to-one/{id}/hours

GET    /api/stats
POST   /api/stats/settle
DELETE /api/stats/settle

GET    /api/exams
POST   /api/exams
PUT    /api/exams/{id}
DELETE /api/exams/{id}
POST   /api/parse-grade-text
POST   /api/grades/{exam_id}/batch
PUT    /api/grades/{exam_id}/students/{student_id}
GET    /api/class-report/{class_id}

GET    /api/accounts
POST   /api/accounts/{id}/reset
PUT    /api/accounts/{id}/active
DELETE /api/accounts/{id}
POST   /api/account/password

POST   /api/uploads
DELETE /api/uploads
GET    /api/media
```

## 本地启动

开发测试必须使用数据库副本，不要直接操作正式库：

最省事的方式是运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File .\miniapp_api\start_local.ps1
```

脚本会在临时目录生成一套全新的演示数据，并创建临时老师和学生账号，账号写入
`./.local-cache\miniapp_local\test-account.txt`。它不会读取、复制或
修改正式数据库。

生成独立的微信审核库（只使用假数据，不指向正式 `data` 目录）：

```powershell
python -m miniapp_api.demo_seed `
  --root ./.local-cache\review_seed `
  --slug review `
  --teacher-username review_teacher `
  --student-username review_student `
  --review-mode
```

命令会交互提示输入两个临时密码，不把密码写进命令历史。生成后账号只映射到
`review` 数据库，正式老师数据库不参与审核。

也可以手动启动：

```powershell
New-Item -ItemType Directory -Force ./.local-cache | Out-Null
Copy-Item .\data\scores.db `
  ./.local-cache\scores.db -Force

python .\miniapp_api\server.py `
  --db ./.local-cache\scores.db `
  --data-root ./.local-cache `
  --platform-db .\data\platform.db `
  --roster .\data\teachers.json `
  --host 127.0.0.1 --port 8787
```

`platform.db` 用于登录审计，`teachers.json` 用于识别账号状态
与平台管理员。`data-root` 是多老师数据根目录：

```text
data/scores.db                       # 默认老师（老数据）
data/teachers/<老师标识>/scores.db   # 其他老师
data/teachers/<老师标识>/photos/     # 对应老师的图片
```

正式启动时三者都必须存在，避免绕过权限检查。API 不会把其他老师的数据加载到当前请求。

健康检查：

```text
http://127.0.0.1:8787/api/health
```

正式部署时必须通过环境变量 `MINIAPP_TOKEN_SECRET` 固定令牌密钥，并放到 HTTPS 反向代理后。

## 微信登录

登录页保留原来的账号密码登录，同时支持微信一键登录：

1. 第一次点“微信一键登录”时，服务端用 `wx.login` 的临时 code 向微信换取 openid；
2. 未绑定时，页面要求输入一次现有老师或学生账号密码；
3. 绑定成功后，以后可直接微信登录，不再输入密码；
4. 绑定的账号被停用后，微信登录会立即被拒绝；
5. 平台管理员不能绑定小程序，也不能通过小程序读取教学内容。

绑定关系保存在 `platform.db` 的 `wechat_bindings` 表。正式环境必须在服务器
环境变量中配置：

```text
WECHAT_APPID=小程序 AppID
WECHAT_APPSECRET=小程序 AppSecret
```

`WECHAT_APPSECRET` 只能保存在服务器，不能写进小程序前端、Git 仓库或聊天记录。
没有配置这两个变量时，账号密码登录仍可使用，微信按钮会提示“微信登录暂未开通”。
正式微信一键登录还要求 API 已配置小程序后台认可的 HTTPS 域名。

## 微信开发者工具

1. 打开微信开发者工具。
2. 选择“导入项目”。
3. 目录选择 `.\miniprogram`。
4. 项目已配置正式小程序 AppID；本机调试时沿用当前 AppID 即可。
5. 在“详情 → 本地设置”勾选“不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书”。
6. 登录页的服务器地址填 `http://127.0.0.1:8787`。

真机调试时，`127.0.0.1` 指向手机自己，必须改成电脑的局域网 IP，例如：

```text
http://192.168.1.10:8787
```

同时确认 Windows 防火墙允许该端口。

## 当前边界

这一版已经可以在同一台服务器上让 Streamlit 网页和小程序 API 共用同一份
`data/` 目录。网页新增课程后，小程序刷新即可看到；小程序确认已上课后，
网页刷新也会看到同一条记录。多老师账号会按名册进入各自数据库，平台管理员
仍然不能通过 API 读取教学内容。

还没有完成：

- 正式 HTTPS 域名、进程守护和异地备份
- 与当前 Streamlit Cloud + Supabase 快照部署的自动双向同步
- 正式 PostgreSQL / Supabase 数据库直连

**重要：** 当前 Streamlit Cloud 网页和小程序 API 仍是两套存储，不能同时上线写同一批正式数据。
正式互通必须把网页和 API 放到同一台服务器共用 SQLite，或者两者都迁移到
Supabase Postgres。不要继续让两个程序各自整库上传快照，否则会互相覆盖。

## 测试

```powershell
python -m unittest discover -s tests -p "test_miniapp_api.py" -v
```

测试只创建临时数据库和假数据，不读取正式学生数据。

正式服务器部署请参考 `../deploy/README.md`。
