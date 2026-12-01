"""知序教务工作台 · 桌面端视觉与动效规范（松烟青黛 · 润玉留白）。

兼具 Linear / Apple 的克制留白与温润呼吸感：字号舒展、丝滑过渡、柔和层次、点睛青黛。
"""
from __future__ import annotations

import html
import streamlit as st

CSS = """
:root {
  --canvas: #F7F9F7;
  --card: #FFFFFF;
  --side: #F9FBFA;
  --line: #E4EAE6;
  --line2: #D5DFD9;
  --hair: #EFF3F0;
  --ink: #13221D;
  --ink2: #344740;
  --muted: #61726B;
  --faint: #8F9E98;
  --green: #0F6B58;
  --green-mid: #168F76;
  --green-dark: #0A4D3F;
  --green-soft: #E6F4EF;
  --chalk: #D9941A;
  --chalk-soft: #FDF3DC;
  --chalk-ink: #7A4B06;
  --grey: #9AA6A0;
  --grey-soft: #EFF2F0;
  --radius: 14px;
  --ease: cubic-bezier(0.22, 1, 0.36, 1);
  --shadow-xs: 0 1px 2px rgba(16, 36, 29, 0.04);
  --shadow-sm: 0 2px 8px rgba(16, 36, 29, 0.04), 0 8px 24px rgba(16, 36, 29, 0.04);
  --shadow-md: 0 4px 12px rgba(15, 107, 88, 0.07), 0 14px 32px rgba(16, 36, 29, 0.07);
}

@keyframes zfFadeUp {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}

@keyframes zfPulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(22, 143, 118, 0.45); }
  50% { box-shadow: 0 0 0 6px rgba(22, 143, 118, 0); }
}

/* ---------- 全局基础与舒展字号 ---------- */
.stApp {
  background:
    radial-gradient(ellipse 75% 45% at 15% -5%, rgba(22, 143, 118, 0.065) 0%, transparent 60%),
    radial-gradient(ellipse 60% 40% at 92% 6%, rgba(217, 148, 26, 0.04) 0%, transparent 55%),
    var(--canvas);
  color: var(--ink);
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC",
               "HarmonyOS Sans SC", "Microsoft YaHei UI", "Noto Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.6;
  font-feature-settings: "tnum";
  font-variant-numeric: tabular-nums;
  -webkit-font-smoothing: antialiased;
}
.stApp p, .stApp li, .stApp label, .stApp span {
  font-size: 0.95rem;
}
.stApp input, .stApp textarea, .stApp button, .stApp select { font-family: inherit; }
#MainMenu, footer, [data-testid="stDecoration"],
[data-testid="stDeployButton"], [data-testid="stAppDeployButton"], .stDeployButton {
  display: none !important;
}
header[data-testid="stHeader"] { background: transparent !important; }
.block-container {
  padding: 2rem 2.25rem 3.5rem;
  max-width: 1320px;
  animation: zfFadeUp .38s var(--ease) both;
}

h1, [data-testid="stHeading"] h1 {
  font-size: 1.62rem !important;
  font-weight: 700 !important;
  letter-spacing: -0.02em !important;
  line-height: 1.3 !important;
  color: var(--ink) !important;
  padding: 0 !important;
  margin: 0 !important;
}
h2, [data-testid="stHeading"] h2 {
  font-size: 1.24rem !important;
  font-weight: 650 !important;
  letter-spacing: -0.015em !important;
  color: var(--ink) !important;
  margin-top: .45rem !important;
}
h3, h4, [data-testid="stHeading"] h3, [data-testid="stHeading"] h4 {
  font-size: 1.04rem !important;
  font-weight: 650 !important;
  color: var(--ink2) !important;
}
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {
  color: var(--muted) !important;
  font-size: 0.88rem !important;
  line-height: 1.5 !important;
}
hr {
  border-color: var(--line) !important;
  margin: 1.25rem 0 !important;
}

/* ---------- 桌面页面顶栏 ---------- */
.zf-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 0 0 14px;
  margin: 0 0 20px;
  border-bottom: 1px solid var(--line);
}
.zf-header__title {
  font-size: 1.55rem;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--ink);
  line-height: 1.25;
  margin: 0;
}
.zf-header__badge {
  font-size: 0.86rem;
  font-weight: 550;
  color: var(--green);
  background: var(--green-soft);
  padding: 5px 14px;
  border-radius: 999px;
  white-space: nowrap;
}

/* ---------- 侧边栏（温润呼吸感 + 丝滑交互） ---------- */
[data-testid="stSidebar"] {
  background: rgba(250, 252, 250, 0.94) !important;
  backdrop-filter: blur(12px);
  border-right: 1px solid var(--line) !important;
}
.zf-sidebar-brand {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 8px 14px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--line);
}
.zf-sidebar-brand__left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.zf-sidebar-brand__mark {
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: linear-gradient(135deg, #0F6B58 0%, #168F76 100%);
  color: #FFFFFF;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  font-weight: 700;
  box-shadow: 0 3px 10px rgba(15, 107, 88, 0.22);
}
.zf-sidebar-brand__name {
  font-size: 1.05rem;
  font-weight: 700;
  color: var(--ink);
  letter-spacing: -0.015em;
}
.zf-sidebar-brand__user {
  font-size: 0.84rem;
  font-weight: 550;
  color: var(--green);
  background: var(--green-soft);
  padding: 3px 10px;
  border-radius: 999px;
}
[data-testid="stSidebar"] [role="radiogroup"] { gap: 4px !important; }
[data-testid="stSidebar"] [role="radiogroup"] label {
  padding: .55rem .85rem !important;
  border-radius: 10px !important;
  width: 100%;
  border: 1px solid transparent !important;
  color: var(--ink2);
  transition: transform .18s var(--ease), background-color .18s var(--ease), color .18s var(--ease) !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label p {
  font-size: 0.95rem !important;
  font-weight: 500;
}
[data-testid="stSidebar"] [role="radiogroup"] label:hover {
  background: #EEF4F1;
  transform: translateX(3px);
}
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
  background: var(--green-soft) !important;
  border-color: rgba(15, 107, 88, 0.16) !important;
  color: var(--green) !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) p,
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) span {
  color: var(--green-dark) !important;
  font-weight: 650 !important;
}

/* ---------- 按钮（丝滑回弹与饱满触感） ---------- */
.stButton > button, .stDownloadButton > button, .stFormSubmitButton > button {
  border-radius: 10px !important;
  font-weight: 550 !important;
  font-size: 0.94rem !important;
  min-height: 2.55rem !important;
  padding: 0.42rem 1.05rem !important;
  border: 1px solid var(--line2) !important;
  background: var(--card) !important;
  color: var(--ink2) !important;
  box-shadow: var(--shadow-xs) !important;
  transition: transform .18s var(--ease), box-shadow .2s var(--ease), background-color .16s var(--ease), border-color .16s var(--ease), color .16s var(--ease) !important;
}
.stButton > button p, .stDownloadButton > button p, .stFormSubmitButton > button p {
  font-size: 0.94rem !important;
}
.stButton > button:hover, .stDownloadButton > button:hover, .stFormSubmitButton > button:hover {
  background: #F4F8F6 !important;
  border-color: rgba(15, 107, 88, 0.38) !important;
  color: var(--green) !important;
  transform: translateY(-1.5px);
  box-shadow: var(--shadow-sm) !important;
}
.stButton > button:active, .stDownloadButton > button:active, .stFormSubmitButton > button:active {
  transform: translateY(0) scale(0.98) !important;
}
.stButton > button:focus-visible, .stFormSubmitButton > button:focus-visible {
  outline: 3px solid rgba(15, 107, 88, 0.25) !important;
  outline-offset: 2px;
}
.stButton > button[kind="primary"],
.stFormSubmitButton > button[kind="primary"],
.stFormSubmitButton > button[kind="primaryFormSubmit"] {
  background: linear-gradient(135deg, #0F6B58 0%, #158B73 100%) !important;
  border-color: #0F6B58 !important;
  color: #FFFFFF !important;
  font-weight: 600 !important;
  box-shadow: 0 4px 14px rgba(15, 107, 88, 0.22) !important;
}
.stButton > button[kind="primary"] *,
.stFormSubmitButton > button[kind="primary"] *,
.stFormSubmitButton > button[kind="primaryFormSubmit"] * {
  color: #FFFFFF !important;
}
.stButton > button[kind="primary"]:hover,
.stFormSubmitButton > button[kind="primary"]:hover,
.stFormSubmitButton > button[kind="primaryFormSubmit"]:hover {
  background: linear-gradient(135deg, #0B5546 0%, #0F6B58 100%) !important;
  border-color: #0B5546 !important;
  box-shadow: 0 8px 20px rgba(15, 107, 88, 0.28) !important;
}

/* ---------- 卡片 / 指标卡 / 输入框 / 表格 ---------- */
div[data-testid="stVerticalBlockBorderWrapper"],
div[data-testid="stForm"] {
  border-radius: var(--radius) !important;
  border: 1px solid var(--line) !important;
  background: var(--card) !important;
  box-shadow: var(--shadow-sm) !important;
  transition: box-shadow .22s var(--ease), border-color .22s var(--ease);
}
[data-testid="stExpander"] {
  border-radius: var(--radius) !important;
  border: 1px solid var(--line) !important;
  background: var(--card) !important;
  box-shadow: var(--shadow-xs) !important;
  overflow: hidden;
  transition: box-shadow .22s var(--ease), border-color .22s var(--ease);
}
[data-testid="stExpander"]:hover {
  border-color: var(--line2) !important;
  box-shadow: var(--shadow-sm) !important;
}
[data-testid="stExpander"] details { border: none !important; }
[data-testid="stExpander"] summary {
  font-weight: 600 !important;
  font-size: 0.96rem !important;
  color: var(--ink) !important;
  padding: 0.75rem 1rem !important;
}
[data-testid="stExpander"] summary:hover { color: var(--green) !important; }

[data-testid="stMetric"] {
  background: var(--card) !important;
  border: 1px solid var(--line) !important;
  border-radius: var(--radius) !important;
  padding: 16px 20px !important;
  box-shadow: var(--shadow-xs) !important;
  transition: transform .22s var(--ease), box-shadow .22s var(--ease), border-color .22s var(--ease);
}
[data-testid="stMetric"]:hover {
  transform: translateY(-2px);
  border-color: rgba(15, 107, 88, 0.28) !important;
  box-shadow: var(--shadow-md) !important;
}
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] p {
  color: var(--muted) !important;
  font-weight: 550 !important;
  font-size: 0.88rem !important;
}
[data-testid="stMetricValue"] {
  font-weight: 700 !important;
  font-size: 1.7rem !important;
  color: var(--ink) !important;
  letter-spacing: -0.025em;
}

[data-testid="stAlert"] {
  border-radius: 12px !important;
  border: 1px solid var(--line) !important;
}
.impersonation-banner {
  position: sticky; top: .35rem; z-index: 99999;
  margin: 0 0 .9rem; padding: .75rem 1.1rem;
  border: 1px solid #B42318; border-radius: 12px;
  background: #B42318; color: #fff;
  font-weight: 600; text-align: center;
}
[data-testid="stImage"] img {
  border-radius: 12px;
  border: 1px solid var(--line);
  box-shadow: var(--shadow-xs);
}
[data-baseweb="input"], [data-baseweb="textarea"], [data-baseweb="select"] > div {
  border-radius: 10px !important;
  border-color: var(--line2) !important;
  background-color: #FCFDFC !important;
  min-height: 2.55rem;
  font-size: 0.94rem !important;
  transition: border-color .16s var(--ease), box-shadow .18s var(--ease), background-color .16s var(--ease) !important;
}
[data-baseweb="input"]:hover, [data-baseweb="textarea"]:hover, [data-baseweb="select"] > div:hover {
  border-color: #BCC8C1 !important;
}
[data-baseweb="input"]:focus-within,
[data-baseweb="textarea"]:focus-within,
[data-baseweb="select"] > div:focus-within {
  border-color: var(--green) !important;
  box-shadow: 0 0 0 3.5px rgba(15, 107, 88, 0.13) !important;
  background-color: #FFFFFF !important;
}
button[role="tab"] {
  font-weight: 600 !important;
  font-size: 0.95rem !important;
  padding: 0.55rem 0.2rem !important;
  transition: color .15s var(--ease) !important;
}
button[role="tab"][aria-selected="true"] {
  color: var(--green) !important;
}
[data-testid="stDataFrame"] {
  border-radius: var(--radius) !important;
  overflow: hidden !important;
  border: 1px solid var(--line) !important;
  box-shadow: var(--shadow-xs) !important;
}
div[role="dialog"] {
  border-radius: 18px !important;
  border: 1px solid var(--line) !important;
  box-shadow: 0 24px 64px rgba(16, 36, 29, 0.16) !important;
}

/* ---------- 课程条目（舒适阅读字号 + 丝滑浮起） ---------- */
[class*="st-key-card_"] {
  background: var(--card);
  border: 1px solid var(--line);
  border-left-width: 4px;
  border-radius: 12px;
  padding: .62rem .95rem .72rem;
  gap: .15rem !important;
  box-shadow: var(--shadow-xs);
  transition: transform .18s var(--ease), box-shadow .2s var(--ease), border-color .18s var(--ease), background-color .18s var(--ease);
}
[class*="st-key-card_"]:hover {
  transform: translateY(-1.5px);
  box-shadow: var(--shadow-md);
  border-color: rgba(15, 107, 88, 0.25);
}
[class*="st-key-card_pending_"] { border-left-color: var(--green); }
[class*="st-key-card_done_"] { border-left-color: var(--faint); background: #FAFBF9; }
[class*="st-key-card_off_"] { border-left-color: var(--grey); background: var(--grey-soft); }
[class*="st-key-card_off_"] button p { color: var(--muted); }

[class*="st-key-open_"] button {
  justify-content: flex-start !important; text-align: left !important; width: 100%;
  background: transparent !important; border: none !important; box-shadow: none !important;
  padding: .25rem .1rem !important; min-height: 2.2rem !important; font-weight: 550; color: var(--ink) !important;
  transform: none !important;
}
[class*="st-key-open_"] button:hover {
  background: transparent !important;
  color: var(--green) !important;
}
[class*="st-key-open_"] button p {
  text-align: left;
  margin: 0;
  font-size: 1.02rem !important;
  line-height: 1.45;
}
[class*="st-key-open_"] button,
[class*="st-key-open_"] button * {
  white-space: normal !important;
  overflow: visible !important;
  text-overflow: clip !important;
  word-break: break-word !important;
}
[class*="st-key-open_"] button { height: auto !important; align-items: flex-start !important; }
[class*="st-key-open_"] button strong {
  font-weight: 650;
  color: var(--ink);
}

.chips { display: flex; flex-wrap: wrap; gap: 7px; margin: 4px 0 0 .1rem; }
.chip {
  font-size: .82rem;
  font-weight: 550;
  line-height: 1;
  padding: 4px 10px;
  border-radius: 6px;
  background: var(--grey-soft);
  color: var(--ink2);
}
.chip.pending { background: var(--green-soft); color: var(--green); }
.chip.done { background: var(--grey-soft); color: var(--muted); }
.chip.off { background: #E5E8E6; color: var(--muted); }

/* 学生端课程卡 */
.srow { display: flex; gap: 16px; align-items: center; padding: .2rem 0; }
.srow .stime {
  min-width: 4.3rem;
  text-align: center;
  line-height: 1.2;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--green-soft);
}
.srow .stime b { display: block; font-size: 1.15rem; font-weight: 650; color: var(--green-dark); }
.srow .stime span { font-size: .8rem; color: var(--muted); }
.srow .sname { font-weight: 650; font-size: 1.04rem; margin-bottom: 5px; color: var(--ink); }
.sdate {
  font-size: .9rem;
  color: var(--muted);
  margin: 16px 0 8px;
  font-weight: 650;
}

/* ---------- 周课表网格（舒展清晰） ---------- */
table.wk2, table.wk {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  font-size: 13px;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow-sm);
}
table.wk2 th, table.wk th {
  padding: 10px 6px;
  background: var(--side);
  border-bottom: 1px solid var(--line);
  border-left: 1px solid var(--line);
  font-weight: 600;
  color: var(--muted);
  text-align: center;
  line-height: 1.4;
}
table.wk2 th:first-child, table.wk th:first-child { border-left: none; }
table.wk2 th.today, table.wk th.today {
  color: var(--green);
  font-weight: 700;
  background: #EDF7F3;
}
table.wk2 td, table.wk td {
  height: 27px;
  padding: 3px 7px;
  border-top: 1px solid var(--hair);
  border-left: 1px solid var(--line);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: middle;
}
table.wk2 td.tm, table.wk td.tm {
  width: 54px;
  border-left: none;
  border-top-color: transparent;
  text-align: right;
  color: var(--faint);
  padding-right: 10px;
  background: var(--card);
  font-size: 12px;
}
table.wk2 td.free, table.wk td.free { background: var(--card); }
table.wk2 td.tdy, table.wk td.tdy { background: #F9FCFA; }
table.wk2 td.busy, table.wk td.busy {
  background: var(--green-soft);
  color: #0B4A3D;
  font-weight: 600;
  border-left: 3px solid var(--green);
}
table.wk2 td.done, table.wk td.done {
  background: var(--grey-soft);
  color: var(--muted);
  font-weight: 500;
  border-left: 3px solid var(--faint);
}

/* ---------- 月历 ---------- */
table.month2 {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  table-layout: fixed;
  font-size: 13px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
  box-shadow: var(--shadow-sm);
}
table.month2 th {
  padding: 9px 4px;
  background: var(--side);
  border-bottom: 1px solid var(--line);
  color: var(--muted);
  font-weight: 600;
  text-align: center;
}
table.month2 td {
  height: 112px;
  padding: 8px 10px;
  vertical-align: top;
  background: var(--card);
  border-top: 1px solid var(--hair);
  border-left: 1px solid var(--line);
  overflow: hidden;
  transition: background-color .15s var(--ease);
}
table.month2 tr td:first-child { border-left: none; }
table.month2 td:not(.outside):hover { background: #FAFDFB; }
table.month2 td.today { background: #F3FAF6; }
table.month2 td.outside { background: #FAFBFA; color: var(--faint); }
table.month2 .daynum { font-weight: 650; margin-bottom: 5px; color: var(--ink); font-size: 14px; }
table.month2 td.today .daynum {
  display: inline-grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--green);
  color: #fff;
}
table.month2 .mini {
  display: block;
  padding: 2px 7px;
  margin-bottom: 3px;
  border-radius: 5px;
  background: var(--green-soft);
  color: #0B4A3D;
  font-weight: 550;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
table.month2 .mini.done {
  background: var(--grey-soft);
  color: var(--muted);
}
.tiny-note { color: var(--faint); font-size: .8rem; }

/* ---------- 登录页（桌面宽屏双栏展示，有呼吸感与生命力） ---------- */
.zf-login-showcase {
  padding: 36px 34px;
  border-radius: 20px;
  background: linear-gradient(145deg, #09352B 0%, #0F6B58 55%, #168F76 100%);
  color: #FFFFFF;
  box-shadow: 0 18px 44px rgba(15, 107, 88, 0.22);
  position: relative;
  overflow: hidden;
  animation: zfFadeUp .45s var(--ease) both;
}
.zf-login-showcase::after {
  content: "";
  position: absolute;
  right: -60px;
  bottom: -60px;
  width: 240px;
  height: 240px;
  border-radius: 50%;
  background: radial-gradient(circle, rgba(255,255,255,0.16) 0%, transparent 70%);
  pointer-events: none;
}
.zf-login-badge {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(255,255,255,0.14);
  border: 1px solid rgba(255,255,255,0.22);
  font-size: 0.84rem;
  font-weight: 600;
  margin-bottom: 18px;
}
.zf-login-pulse {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #6DF0C2;
  animation: zfPulse 2.2s infinite;
}
h1.zf-login-headline, .zf-login-headline {
  font-size: 1.9rem !important;
  font-weight: 750 !important;
  line-height: 1.28 !important;
  letter-spacing: -0.02em !important;
  margin: 0 0 12px !important;
  color: #FFFFFF !important;
}
.zf-login-desc {
  font-size: 0.96rem;
  color: rgba(235, 250, 245, 0.88);
  line-height: 1.6;
  margin-bottom: 22px;
}
.zf-login-preview {
  background: rgba(255,255,255,0.10);
  border: 1px solid rgba(255,255,255,0.18);
  backdrop-filter: blur(10px);
  border-radius: 14px;
  padding: 14px 16px;
}
.zf-login-preview__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 0;
  font-size: 0.88rem;
  border-bottom: 1px solid rgba(255,255,255,0.10);
}
.zf-login-preview__row:last-child { border-bottom: none; padding-bottom: 0; }
.zf-login-preview__pill {
  padding: 3px 10px;
  border-radius: 999px;
  background: rgba(109, 240, 194, 0.18);
  color: #C7FCE9;
  font-size: 0.78rem;
  font-weight: 600;
  white-space: nowrap;
  flex-shrink: 0;
}
.zf-login-panel-head {
  margin-bottom: 16px;
}
.zf-login-panel-head h2 {
  font-size: 1.55rem !important;
  font-weight: 700 !important;
  margin: 0 0 4px !important;
}
.zf-login-panel-head p {
  color: var(--muted);
  font-size: 0.92rem !important;
  margin: 0;
}

/* ---------- 手机端 ---------- */
.mday {
  font-weight: 650;
  font-size: 0.95rem;
  margin: 16px 0 8px;
  padding: 8px 12px;
  border-radius: 10px;
  background: var(--side);
  border: 1px solid var(--line);
  color: var(--ink);
}
.mday.today {
  background: var(--green-soft);
  border-color: #CFE5DB;
  color: var(--green);
}
.mempty { color: var(--faint); font-size: .88rem; margin: 0 0 8px 10px; }
.mstats { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 8px 0 14px; }
.mstat {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 12px 14px;
  box-shadow: var(--shadow-xs);
}
.mstat span { display: block; color: var(--muted); font-size: .84rem; }
.mstat b { font-size: 1.45rem; line-height: 1.25; font-weight: 700; color: var(--ink); }

@media (max-width: 760px) {
  .block-container { padding: .8rem 1rem 1.8rem !important; }
  [data-testid="stSidebar"] [role="radiogroup"] label { font-size: 1rem !important; padding: .48rem .8rem !important; }
  div[data-testid="stHorizontalBlock"] { gap: .5rem !important; }
  [class*="st-key-card_"] { padding: .5rem .7rem .6rem; }
  [class*="st-key-card_"] [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; align-items: center; }
  [class*="st-key-card_"] [data-testid="stColumn"] { min-width: 0 !important; flex: 1 1 0 !important; width: auto !important; }
  [class*="st-key-card_"] [data-testid="stColumn"]:last-child:not(:first-child) { flex: 0 0 6.5rem !important; width: 6.5rem !important; }
  table.wk2.m { font-size: 11px; }
  table.wk2.m th { padding: 5px 2px; font-size: 11px; line-height: 1.2; }
  table.wk2.m td { height: 22px; padding: 0 2px; font-size: 11px; text-align: center; }
  table.wk2.m td.tm { width: 42px; font-size: 10px; text-align: right; }
  table.month2.m td { height: 54px; padding: 4px 2px; text-align: center; }
  table.month2.m .mnum { color: var(--green); font-weight: 700; font-size: .78rem; }
  table.month2.m .mdone { color: var(--muted); font-size: .72rem; }
}

@media (prefers-reduced-motion: reduce) { * { animation: none !important; transition: none !important; } }
"""


def inject() -> None:
    """把样式注入当前页面。每次脚本运行调用一次即可。"""
    st.markdown(f"<style>{CSS}</style>", unsafe_allow_html=True)


def page_hero(
    kicker: str,
    title: str,
    subtitle: str = "",
    badge: str = "",
) -> None:
    """渲染桌面工作台顶栏。"""
    t_html = html.escape(str(title or ""))
    b_html = (
        f'<span class="zf-header__badge">{html.escape(str(badge))}</span>'
        if badge
        else ""
    )
    st.markdown(
        f'<div class="zf-header"><h1 class="zf-header__title">{t_html}</h1>{b_html}</div>',
        unsafe_allow_html=True,
    )
