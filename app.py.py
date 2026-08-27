from flask import Flask, request, render_template_string
from openai import OpenAI
from dotenv import load_dotenv
from datetime import date, datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import smtplib
import os
import json
import io

import pandas as pd

load_dotenv()

app = Flask(__name__)
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

MAIL_USERNAME = os.getenv("MAIL_USERNAME")
MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")

REMINDER_FILE = "reminders.json"


# =========================================================
# 研發 AI 通｜目前知識庫
# =========================================================

KNOWLEDGE = """
【實踐大學研究發展處－一般型研究計畫／年底大批】
1. 依國家科學及技術委員會補助專題研究計畫作業要點辦理。
2. 申請資格：須符合國科會補助專題研究計畫作業要點第三點規定。
3. 申請時間：依國科會公告為準。實踐大學研究發展處資料指出，一般型年底大批受理期間約為每年11月至12月。
4. 作業流程：計畫主持人於校內截止日前至國科會系統線上繳交申請案件；之後由實踐大學研究發展處承辦人於國科會系統線上彙送，並造冊函送國科會。

【實踐大學研究發展處－隨到隨審】
申請機構新聘任人員或現職人員，如符合國科會計畫主持人資格，且從未申請過國科會研究計畫，得於起聘之日、獲博士學位之日或符合計畫主持人資格之日起三年內，以隨到隨審方式提出；此類申請以1件為限。

【實踐大學研究發展處－新進人員研究計畫】
申請人須符合國科會計畫主持人資格，且符合下列條件之一：
1. 於國內外擔任教學、研究專任職務在五年以內。
2. 獲博士學位後五年以內。
如申請時擔任教學、研究專任職務資歷併計已超過五年，不視為新進人員。

【申請文件】
主要可能包括：
1. 計畫申請書
2. 計畫主持人及共同主持人個人資料表
3. 研究績效或成果相關資料
4. 視研究類型提供研究倫理相關文件

【研究倫理】
若研究涉及人體研究、人體試驗、人體檢體、人類胚胎、胚胎幹細胞、動物實驗、基因重組或感染性生物材料，應依規定辦理相關審查。
國科會人文及社會科學研究發展處研究計畫，若以個人或群體為研究對象，使用介入、互動方式，或使用可識別個人的資料，應依規定辦理研究倫理審查相關程序。
"""


# =========================================================
# 基本工具
# =========================================================

def load_reminders():
    if not os.path.exists(REMINDER_FILE):
        return []
    try:
        with open(REMINDER_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_reminders(reminders):
    with open(REMINDER_FILE, "w", encoding="utf-8") as f:
        json.dump(reminders, f, ensure_ascii=False, indent=2)


def send_email(to_emails, subject, body):
    if not MAIL_USERNAME or not MAIL_PASSWORD:
        return False, "尚未設定寄件信箱或應用程式密碼。"

    recipients = [x.strip() for x in to_emails.split(",") if x.strip()]
    if not recipients:
        return False, "請輸入收件人 Email。"

    try:
        message = MIMEMultipart()
        message["From"] = MAIL_USERNAME
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject
        message.attach(MIMEText(body, "plain", "utf-8"))

        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(MAIL_USERNAME, MAIL_PASSWORD)
        server.sendmail(MAIL_USERNAME, recipients, message.as_string())
        server.quit()
        return True, "通知信已成功寄出。"
    except Exception as e:
        return False, f"寄送失敗：{e}"


def money_to_number(series):
    """把實際核發金額轉為數字；如『申請教師評鑑認列』會成為 NaN。"""
    return pd.to_numeric(
        series.astype(str)
        .str.replace(",", "", regex=False)
        .str.replace("元", "", regex=False)
        .str.strip(),
        errors="coerce"
    )



def normalize_colname(c):
    return str(c).replace("\n", "").replace(" ", "").strip()


def find_column(df, keywords, required=True):
    """依欄名關鍵字自動辨識欄位。"""
    cols = list(df.columns)
    normalized = {c: normalize_colname(c) for c in cols}

    # 先找完全/高度相符
    for kw in keywords:
        for c in cols:
            if kw == normalized[c]:
                return c

    # 再找包含關鍵字
    for kw in keywords:
        for c in cols:
            if kw in normalized[c]:
                return c

    if required:
        raise ValueError(f"找不到欄位：{'／'.join(keywords)}")
    return None


def find_amount_column(df):
    """
    金額欄位彈性辨識：
    先挑欄名可能和金額/核發/決議有關的欄位，再比較可轉成數字的筆數。
    這也能處理欄位錯位，例如真正金額落在「學產會決議」欄。
    """
    candidate_keywords = ["實際核發金額", "核發金額", "獎勵金額", "金額", "決議", "學產會", "院級會議"]
    candidates = []

    for c in df.columns:
        n = normalize_colname(c)
        if any(k in n for k in candidate_keywords):
            nums = money_to_number(df[c])
            numeric_count = int(nums.notna().sum())
            positive_count = int((nums.fillna(0) > 0).sum())
            numeric_sum = float(nums.fillna(0).sum())
            candidates.append((positive_count, numeric_count, numeric_sum, c))

    if not candidates:
        # 最後手段：掃描所有欄位，但避免把年度、編號這類欄位誤認為金額
        for c in df.columns:
            n = normalize_colname(c)
            if any(x in n for x in ["年度", "年", "編號", "序號", "ID", "代碼"]):
                continue
            nums = money_to_number(df[c])
            positive_count = int((nums.fillna(0) > 0).sum())
            numeric_count = int(nums.notna().sum())
            numeric_sum = float(nums.fillna(0).sum())
            if positive_count > 0:
                candidates.append((positive_count, numeric_count, numeric_sum, c))

    if not candidates:
        raise ValueError("找不到可判讀的核發金額欄位。")

    candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return candidates[0][3]


def analyze_one_sheet(df, kind_name, sheet_name):
    year_col = find_column(df, ["申請學年度", "學年度", "年度"])
    college_col = find_column(df, ["院級", "學院", "院別"], required=False)
    dept_col = find_column(df, ["系級", "系所", "系別", "單位"], required=False)
    amount_col = find_amount_column(df)

    work = df.copy()
    work["_年度"] = pd.to_numeric(work[year_col], errors="coerce")
    work = work[work["_年度"].notna()].copy()
    work["_年度"] = work["_年度"].astype(int)

    work["_核發金額"] = money_to_number(work[amount_col])
    work["_有獎勵"] = work["_核發金額"].fillna(0) > 0

    # 如果找不到學院/系所，仍可做年度統計，只是不做該層分布。
    if college_col is None:
        work["_學院"] = "未提供學院"
        college_col = "_學院"

    if dept_col is None:
        work["_系所"] = "未提供系所"
        dept_col = "_系所"

    annual = (
        work.groupby("_年度", as_index=False)
        .agg(
            申請總件數=("_年度", "size"),
            獎勵件數=("_有獎勵", "sum"),
            核發總金額=("_核發金額", "sum"),
        )
        .rename(columns={"_年度": "申請學年度"})
        .sort_values("申請學年度")
    )

    annual["獎勵件數"] = annual["獎勵件數"].astype(int)
    annual["核發總金額"] = annual["核發總金額"].fillna(0).round(0).astype(int)
    annual["平均每件獎勵"] = (
        annual["核發總金額"] / annual["獎勵件數"].replace(0, pd.NA)
    ).fillna(0).round(0).astype(int)

    annual["獎勵件數年增率"] = (annual["獎勵件數"].pct_change() * 100).round(1)
    annual["核發金額年增率"] = (annual["核發總金額"].pct_change() * 100).round(1)

    college = (
        work[work["_有獎勵"]]
        .groupby(college_col, as_index=False)
        .agg(
            獎勵件數=("_有獎勵", "size"),
            核發總金額=("_核發金額", "sum")
        )
        .rename(columns={college_col: "院級"})
        .sort_values(["獎勵件數", "核發總金額"], ascending=False)
    )
    college["核發總金額"] = college["核發總金額"].fillna(0).round(0).astype(int)

    dept = (
        work[work["_有獎勵"]]
        .groupby([college_col, dept_col], as_index=False)
        .agg(
            獎勵件數=("_有獎勵", "size"),
            核發總金額=("_核發金額", "sum")
        )
        .rename(columns={college_col: "院級", dept_col: "系級"})
        .sort_values(["獎勵件數", "核發總金額"], ascending=False)
        .head(10)
    )
    dept["核發總金額"] = dept["核發總金額"].fillna(0).round(0).astype(int)

    return {
        "kind": kind_name,
        "sheet_name": sheet_name,
        "year_col": str(year_col),
        "college_col": str(college_col),
        "dept_col": str(dept_col),
        "amount_col": str(amount_col),
        "annual": annual,
        "college": college,
        "dept": dept,
        "award_rows": work[work["_有獎勵"]].copy(),
    }


def classify_sheets(sheet_names):
    """依工作表名稱自動判斷研究/展演；判斷不到時用前兩張。"""
    research_sheet = None
    exhibition_sheet = None

    for s in sheet_names:
        low = str(s).lower()
        if research_sheet is None and any(k in low for k in ["研究", "著作", "論文", "research", "publication"]):
            research_sheet = s
        if exhibition_sheet is None and any(k in low for k in ["展演", "創作", "藝術", "exhibition", "performance"]):
            exhibition_sheet = s

    if research_sheet is None and sheet_names:
        research_sheet = sheet_names[0]

    if exhibition_sheet is None:
        remaining = [s for s in sheet_names if s != research_sheet]
        if remaining:
            exhibition_sheet = remaining[0]

    return research_sheet, exhibition_sheet


def parse_performance_excel(file_storage):
    raw = file_storage.read()
    xls = pd.ExcelFile(io.BytesIO(raw))
    if not xls.sheet_names:
        raise ValueError("Excel 沒有可讀取的工作表。")

    research_sheet, exhibition_sheet = classify_sheets(xls.sheet_names)

    research_df = pd.read_excel(xls, sheet_name=research_sheet)
    research = analyze_one_sheet(research_df, "研究獎勵", research_sheet)

    exhibition = None
    if exhibition_sheet:
        exhibition_df = pd.read_excel(xls, sheet_name=exhibition_sheet)
        exhibition = analyze_one_sheet(exhibition_df, "展演獎勵", exhibition_sheet)

    return research, exhibition


def filter_result_by_period(result, mode, specific_year=None):
    if result is None:
        return None

    result = dict(result)
    annual = result["annual"].copy()

    if annual.empty:
        return result

    if mode == "last3":
        years = sorted(annual["申請學年度"].unique().tolist())[-3:]
        annual = annual[annual["申請學年度"].isin(years)].copy()
    elif mode == "year" and specific_year:
        annual = annual[annual["申請學年度"] == int(specific_year)].copy()

    years_kept = set(annual["申請學年度"].tolist())
    award_rows = result["award_rows"].copy()

    # award_rows 使用 _年度
    award_rows = award_rows[award_rows["_年度"].isin(years_kept)].copy()

    result["annual"] = annual
    result["award_rows"] = award_rows

    # 依篩選後資料重算學院/系所分布
    if award_rows.empty:
        result["college"] = pd.DataFrame(columns=["院級", "獎勵件數", "核發總金額"])
        result["dept"] = pd.DataFrame(columns=["院級", "系級", "獎勵件數", "核發總金額"])
        return result

    # 找原本欄位名稱
    college_col = result["college_col"]
    dept_col = result["dept_col"]

    if college_col in award_rows.columns:
        ccol = college_col
    elif "_學院" in award_rows.columns:
        ccol = "_學院"
    else:
        award_rows["_學院"] = "未提供學院"
        ccol = "_學院"

    if dept_col in award_rows.columns:
        dcol = dept_col
    elif "_系所" in award_rows.columns:
        dcol = "_系所"
    else:
        award_rows["_系所"] = "未提供系所"
        dcol = "_系所"

    college = (
        award_rows.groupby(ccol, as_index=False)
        .agg(獎勵件數=("_有獎勵", "size"), 核發總金額=("_核發金額", "sum"))
        .rename(columns={ccol: "院級"})
        .sort_values(["獎勵件數", "核發總金額"], ascending=False)
    )
    college["核發總金額"] = college["核發總金額"].fillna(0).round(0).astype(int)

    dept = (
        award_rows.groupby([ccol, dcol], as_index=False)
        .agg(獎勵件數=("_有獎勵", "size"), 核發總金額=("_核發金額", "sum"))
        .rename(columns={ccol: "院級", dcol: "系級"})
        .sort_values(["獎勵件數", "核發總金額"], ascending=False)
        .head(10)
    )
    dept["核發總金額"] = dept["核發總金額"].fillna(0).round(0).astype(int)

    result["college"] = college
    result["dept"] = dept
    return result


def table_records(df):
    rows = []
    for _, r in df.iterrows():
        row = {}
        for c, v in r.items():
            if pd.isna(v):
                row[c] = ""
            elif isinstance(v, float) and v.is_integer():
                row[c] = int(v)
            else:
                row[c] = v
        rows.append(row)
    return rows


def build_exec_summary_data(research, exhibition):
    def annual_text(result):
        if result is None:
            return "無資料"
        lines = []
        for _, r in result["annual"].iterrows():
            lines.append(
                f"{int(r['申請學年度'])}學年度："
                f"申請總件數{int(r['申請總件數'])}件，"
                f"獎勵件數{int(r['獎勵件數'])}件，"
                f"核發總金額{int(r['核發總金額']):,}元，"
                f"平均每件{int(r['平均每件獎勵']):,}元。"
            )
        return "\n".join(lines)

    def college_text(result):
        if result is None or result["college"].empty:
            return "無資料"
        lines = []
        for _, r in result["college"].head(6).iterrows():
            lines.append(
                f"{r['院級']}：{int(r['獎勵件數'])}件，"
                f"{int(r['核發總金額']):,}元"
            )
        return "；".join(lines)

    return f"""
【研究獎勵年度統計】
{annual_text(research)}

【展演獎勵年度統計】
{annual_text(exhibition)}

【研究獎勵學院分布（前6）】
{college_text(research)}

【展演獎勵學院分布（前6）】
{college_text(exhibition)}
"""


# =========================================================
# 共用 CSS
# =========================================================

BASE_CSS = """
* { box-sizing: border-box; }
body {
    margin: 0;
    font-family: "Microsoft JhengHei", "Noto Sans TC", sans-serif;
    background: #f4f7fb;
    color: #263238;
}
a { text-decoration: none; color: inherit; }
.hero {
    background: linear-gradient(120deg, #123c5d, #176d9d, #2492bc);
    color: white;
    padding: 42px 20px 54px;
}
.hero-inner { max-width: 1180px; margin: auto; }
.brand { font-size: 40px; font-weight: 800; letter-spacing: 1px; }
.hero-title { margin-top: 8px; font-size: 20px; }
.hero-desc { margin-top: 12px; max-width: 760px; line-height: 1.8; opacity: .9; }
.container { max-width: 1180px; margin: -25px auto 40px; padding: 0 20px; }
.panel {
    background: white;
    border-radius: 18px;
    padding: 26px;
    box-shadow: 0 8px 28px rgba(25,65,95,.10);
    border: 1px solid #edf2f5;
    margin-bottom: 24px;
}
.nav {
    display: flex; gap: 10px; flex-wrap: wrap;
    margin-bottom: 20px;
}
.nav a {
    background: white; color: #17658f; padding: 9px 14px;
    border-radius: 999px; border: 1px solid #dce8ee;
}
.cards { display: grid; grid-template-columns: repeat(2, 1fr); gap: 22px; }
.card {
    background: white; border-radius: 18px; padding: 26px;
    border: 1px solid #edf2f5;
    box-shadow: 0 6px 22px rgba(23,72,105,.08);
}
.card h2 { margin-top: 0; color: #174e73; font-size: 22px; }
.desc { color: #6c7d87; line-height: 1.7; font-size: 14px; }
label { display: block; margin: 13px 0 6px; font-weight: 700; font-size: 14px; }
textarea, input, select {
    width: 100%; border: 1px solid #ccd9df; border-radius: 10px;
    padding: 12px; font-family: inherit; font-size: 14px; background: white;
}
textarea { height: 145px; resize: vertical; }
.btn {
    display: inline-block; border: none; border-radius: 10px;
    background: #1978aa; color: white; padding: 11px 18px;
    margin-top: 14px; cursor: pointer; font-family: inherit; font-size: 14px;
}
.btn:hover { background: #135f89; }
.btn-purple { background: #665ab8; }
.btn-green { background: #27845a; }
.btn-gray { background: #edf1f3; color: #53646d; }
.result {
    margin-top: 18px; padding: 18px; border-radius: 12px;
    background: #f6fbfe; border-left: 5px solid #2e86b5;
    white-space: pre-wrap; line-height: 1.85;
}
.result-purple { background: #f7f5ff; border-left-color: #6d62be; }
.result-yellow { background: #fffaf0; border-left-color: #e0a02b; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin: 18px 0; }
.kpi {
    border: 1px solid #e2e9ed; border-radius: 14px; padding: 16px;
    background: linear-gradient(180deg,#fff,#f8fbfd);
}
.kpi-label { color:#71808a; font-size:13px; }
.kpi-value { color:#174e73; font-size:24px; font-weight:800; margin-top:5px; }
table { width: 100%; border-collapse: collapse; margin-top: 12px; font-size: 14px; }
th { background: #edf6fb; color: #174e73; padding: 10px; text-align: left; }
td { padding: 9px 10px; border-bottom: 1px solid #e9eef1; }
.section-title { color:#174e73; font-size:20px; font-weight:800; margin: 24px 0 10px; }
.reminder {
    margin-top: 12px; border: 1px solid #e0e8ed; border-radius: 12px;
    padding: 15px; background: white;
}
.status-ok { color:#24864e; font-weight:700; }
.status-warning { color:#d38300; font-weight:700; }
.status-danger { color:#c93636; font-weight:700; }
.actions { display:flex; gap:8px; flex-wrap:wrap; }
.actions form { margin:0; }
.footer { margin-top: 28px; text-align:center; color:#7b8991; font-size:13px; line-height:1.8; }

.chart-grid { display:grid; grid-template-columns:1fr 1fr; gap:20px; margin-top:20px; }
.chart-box { background:#fff; border:1px solid #e2e9ed; border-radius:16px; padding:18px; min-height:0; }
.detect-box { margin-top:18px; padding:14px 16px; border-radius:12px; background:#f2f8fc; color:#49616f; font-size:13px; line-height:1.8; }
.filter-row { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
@media (max-width:900px) { .chart-grid,.filter-row { grid-template-columns:1fr; } }

@media (max-width: 900px) {
    .cards, .kpis { grid-template-columns: 1fr; }
    .brand { font-size: 32px; }
}
"""


# =========================================================
# 首頁：兩大入口
# =========================================================

HOME_HTML = """
<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>研發 AI 通</title>
<style>
""" + BASE_CSS + """
.entry-grid { display:grid; grid-template-columns:1fr 1fr; gap:24px; }
.entry {
    background:white; border-radius:22px; padding:34px;
    box-shadow:0 8px 30px rgba(23,72,105,.10);
    border:1px solid #e8eff3; transition:.2s;
}
.entry:hover { transform:translateY(-3px); box-shadow:0 12px 34px rgba(23,72,105,.15); }
.entry-icon { font-size:42px; }
.entry h2 { color:#174e73; font-size:27px; margin:12px 0 8px; }
.entry p { color:#6c7d87; line-height:1.8; }
.tags { display:flex; flex-wrap:wrap; gap:8px; margin-top:18px; }
.tag { padding:6px 10px; background:#edf6fb; color:#17658f; border-radius:999px; font-size:13px; }
@media(max-width:900px){ .entry-grid{grid-template-columns:1fr;} }

/* ===== 主管儀表板版：圖表可讀性優化 ===== */
.dashboard-title{
  margin:28px 0 8px;
  font-size:22px;
  font-weight:800;
  color:#174e73;
}
.dashboard-sub{
  color:#6b7d88;
  font-size:14px;
  margin-bottom:16px;
}
.kpis{
  display:grid;
  grid-template-columns:repeat(4,1fr);
  gap:14px;
  margin:20px 0 26px;
}
.kpi{
  background:#fff;
  border:1px solid #e2e9ed;
  border-radius:16px;
  padding:18px 20px;
  min-height:108px;
}
.kpi-label{
  color:#657985;
  font-size:14px;
  margin-bottom:10px;
}
.kpi-value{
  color:#123f5c;
  font-size:30px;
  line-height:1.1;
  font-weight:800;
}
.kpi-unit{
  font-size:13px;
  font-weight:500;
  color:#7c8d97;
  margin-left:4px;
}
.chart-grid{
  display:grid;
  grid-template-columns:1fr 1fr;
  gap:20px;
  margin-top:18px;
}
.chart-box{
  background:#fff;
  border:1px solid #e2e9ed;
  border-radius:16px;
  padding:18px;
  height:auto;
  min-height:0;
}
.chart-box.wide{
  grid-column:1 / -1;
  height:auto;
}
.chart-frame{
  position:relative;
  width:100%;
  height:260px;
  max-height:260px;
  overflow:hidden;
}
.chart-frame canvas{
  width:100% !important;
  height:100% !important;
  max-height:100% !important;
}
.chart-note{
  color:#7b8c96;
  font-size:12px;
  margin-top:-4px;
  margin-bottom:10px;
}
.detail-table{
  margin-top:26px;
}
@media (max-width:1000px){
  .kpis{grid-template-columns:repeat(2,1fr);}
  .chart-grid{grid-template-columns:1fr;}
  .chart-box.wide{grid-column:auto;}
}
@media (max-width:620px){
  .kpis{grid-template-columns:1fr;}
}


.tabs{
  display:flex;
  gap:10px;
  flex-wrap:wrap;
  margin:22px 0 14px;
}
.tab-btn{
  border:1px solid #dbe6ec;
  background:#f7fafc;
  color:#285a77;
  padding:9px 14px;
  border-radius:999px;
  cursor:pointer;
  font-family:inherit;
  font-size:14px;
}
.tab-btn.active{
  background:#1978aa;
  color:white;
  border-color:#1978aa;
}
.tab-panel{ display:none; }
.tab-panel.active{ display:block; }

</style>
</head>
<body>
<div class="hero">
  <div class="hero-inner">
    <div class="brand">研發 AI 通</div>
    <div class="hero-title">智慧研發 2.0｜AI 驅動教師研究支持與研發行政決策平台</div>
    <div class="hero-desc">同一個平台，分成「教師研究服務」與「研發行政智慧工作台」兩個入口，讓不同使用者快速進入需要的功能。</div>
  </div>
</div>

<div class="container">
  <div class="entry-grid">
    <a href="/teacher" class="entry">
      <div class="entry-icon">👩‍🏫</div>
      <h2>教師研究服務</h2>
      <p>提供教師快速查詢研究行政規定，並初步判斷國科會研究計畫申請資格。</p>
      <div class="tags">
        <span class="tag">💬 研發知識問答</span>
        <span class="tag">✅ 申請資格快篩</span>
      </div>
    </a>

    <a href="/admin" class="entry">
      <div class="entry-icon">🧑‍💼</div>
      <h2>研發行政智慧工作台</h2>
      <p>協助研發行政人員處理教師來信、截止日通知、教師研究績效 Excel 分析及摘要。</p>
      <div class="tags">
        <span class="tag">📧 來信回覆</span>
        <span class="tag">🔔 時程通知</span>
        <span class="tag">📊 績效分析</span>
        <span class="tag">📝 摘要</span>
      </div>
    </a>
  </div>
  <div class="footer">研發 AI 通 PoC 展示版本｜正式規定仍以實踐大學研究發展處及國科會最新公告為準。</div>
</div>
</body>
</html>
"""


# =========================================================
# 教師研究服務
# =========================================================

TEACHER_HTML = """
<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>教師研究服務｜研發 AI 通</title>
<style>""" + BASE_CSS + """</style>
</head>
<body>
<div class="hero">
  <div class="hero-inner">
    <div class="brand">教師研究服務</div>
    <div class="hero-title">研發 AI 通｜研究行政知識與申請資格協助</div>
  </div>
</div>

<div class="container">
  <div class="nav"><a href="/">← 回首頁</a><a href="/admin">研發行政智慧工作台 →</a></div>

  <div class="cards">
    <div class="card">
      <h2>💬 研發知識問答</h2>
      <div class="desc">依目前研發處與國科會知識庫回答研究行政問題。</div>
      <form method="post">
        <input type="hidden" name="action" value="qa">
        <textarea name="question" placeholder="例如：我是新進教師，從未申請過國科會計畫，可以隨到隨審嗎？">{{ question }}</textarea>
        <button class="btn" type="submit">詢問研發 AI</button>
      </form>
      {% if answer %}<div class="result">{{ answer }}</div>{% endif %}
    </div>

    <div class="card">
      <h2>✅ 申請資格快篩</h2>
      <div class="desc">初步判斷一般型、新進人員與隨到隨審可能適用情形。</div>
      <form method="post">
        <input type="hidden" name="action" value="screen">

        <label>是否符合國科會主持人基本資格？</label>
        <select name="pi_qualified">
          <option value="">請選擇</option><option value="yes">是</option><option value="no">否／不確定</option>
        </select>

        <label>取得博士學位至今幾年？</label>
        <input type="number" min="0" name="phd_years" placeholder="例如：2">

        <label>教學／研究專任年資約幾年？</label>
        <input type="number" min="0" name="work_years" placeholder="例如：3">

        <label>是否曾申請過國科會研究計畫？</label>
        <select name="applied_before">
          <option value="">請選擇</option><option value="no">從未申請</option><option value="yes">曾申請</option>
        </select>

        <label>起聘／取得博士／取得主持人資格是否在三年內？</label>
        <select name="within_three">
          <option value="">請選擇</option><option value="yes">是</option><option value="no">否／不確定</option>
        </select>

        <label>是否涉及訪談、問卷或可識別個人資料？</label>
        <select name="human_research">
          <option value="">請選擇</option><option value="yes">是</option><option value="no">否</option>
        </select>

        <button class="btn" type="submit">開始快篩</button>
      </form>
      {% if screen_result %}<div class="result result-yellow">{{ screen_result }}</div>{% endif %}
    </div>
  </div>
</div>
</body>
</html>
"""


# =========================================================
# 行政工作台
# =========================================================

ADMIN_HTML = """
<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>研發行政智慧工作台｜研發 AI 通</title>
<style>""" + BASE_CSS + """</style>
</head>
<body>
<div class="hero">
  <div class="hero-inner">
    <div class="brand">研發行政智慧工作台</div><div style="margin-top:6px;font-size:13px;opacity:.85;">版本：2026-08-27 修正版</div>
    <div class="hero-title">來信回覆｜時程通知｜研究績效分析｜摘要</div>
    <div class="hero-desc">把日常研發行政從「找資料、算 Excel、寫信」整合成一個快速處理流程。</div>
  </div>
</div>

<div class="container">
  <div class="nav"><a href="/">← 回首頁</a><a href="/teacher">教師研究服務 →</a></div>

  <div class="cards">
    <div class="card">
      <h2>📧 教師來信快速回覆</h2>
      <div class="desc">貼上老師的研究行政來信，AI 依知識庫產生可修改的回覆。</div>
      <form method="post" enctype="multipart/form-data">
        <input type="hidden" name="action" value="email_reply">
        <textarea name="teacher_email" placeholder="將老師寄來的 Email 貼在這裡……">{{ teacher_email }}</textarea>
        <button class="btn btn-purple" type="submit">產生回覆信</button>
      </form>
      {% if email_result %}<div class="result result-purple">{{ email_result }}</div>{% endif %}
    </div>

    <div class="card">
      <h2>🔔 智慧時程與通知</h2>
      <div class="desc">設定研發行政期限，顯示倒數，並一鍵產生教師提醒信。</div>

      <form method="post" enctype="multipart/form-data">
        <input type="hidden" name="action" value="add_reminder">
        <label>提醒事項</label>
        <input type="text" name="reminder_title" placeholder="例如：國科會一般型計畫校內截止" required>
        <label>截止日期</label>
        <input type="date" name="deadline" required>
        <label>提前幾天提醒？</label>
        <select name="remind_days">
          <option value="30">提前 30 天</option><option value="14">提前 14 天</option>
          <option value="7" selected>提前 7 天</option><option value="3">提前 3 天</option><option value="1">提前 1 天</option>
        </select>
        <button class="btn" type="submit">＋ 新增重要時程</button>
      </form>

      {% for item in reminders %}
      <div class="reminder">
        <strong>{{ item.title }}</strong><br>
        <span style="color:#71808a;font-size:13px;">截止日期：{{ item.deadline }}</span>
        {% if item.days_left < 0 %}
          <div class="status-danger">🔴 已逾期 {{ -item.days_left }} 天</div>
        {% elif item.days_left == 0 %}
          <div class="status-danger">🔴 今天截止</div>
        {% elif item.days_left <= item.remind_days %}
          <div class="status-warning">⚠️ 即將截止｜剩 {{ item.days_left }} 天</div>
        {% else %}
          <div class="status-ok">🟢 尚有 {{ item.days_left }} 天</div>
        {% endif %}

        <div class="actions">
          <form method="post">
            <input type="hidden" name="action" value="generate_notice">
            <input type="hidden" name="reminder_id" value="{{ item.id }}">
            <button class="btn" type="submit">✨ 產生提醒信</button>
          </form>
          <form method="post">
            <input type="hidden" name="action" value="delete_reminder">
            <input type="hidden" name="reminder_id" value="{{ item.id }}">
            <button class="btn btn-gray" type="submit">刪除</button>
          </form>
        </div>
      </div>
      {% endfor %}

      {% if reminder_email %}
      <div class="result result-purple">{{ reminder_email }}</div>
      <form method="post">
        <input type="hidden" name="action" value="send_notice">
        <input type="hidden" name="email_body" value="{{ reminder_email }}">
        <input type="hidden" name="email_subject" value="{{ reminder_subject }}">
        <label>收件者 Email（多人用英文逗號分隔）</label>
        <input type="text" name="recipients" placeholder="teacher@example.com" required>
        <button class="btn btn-green" type="submit" onclick="return confirm('確定要寄出這封通知信嗎？');">📨 寄出通知</button>
      </form>
      {% endif %}

      {% if send_message %}
        <div class="result {% if send_success %}{% else %}result-yellow{% endif %}">{{ send_message }}</div>
      {% endif %}
    </div>
  </div>

  
<div class="panel" style="margin-top:24px;">
    <h2 style="color:#174e73;margin-top:0;">📊 教師研究績效分析暨摘要</h2>
    <div class="desc">
      可上傳不同年度、不同工作表名稱的 Excel。系統會自動辨識「年度、學院、系所、核發金額」欄位，
      並嘗試判斷研究獎勵與展演獎勵工作表。可選擇全部年度、近三年，或指定單一學年度。
    </div>

    <form method="post" enctype="multipart/form-data">
      <input type="hidden" name="action" value="analyze_excel">

      <label>上傳教師表現 Excel</label>
      <input type="file" name="performance_file" accept=".xlsx,.xls" required>

      <div class="filter-row">
        <div>
          <label>分析範圍</label>
          <select name="period_mode" id="periodMode" onchange="toggleYearInput()">
            <option value="last3" selected>近三年</option>
            <option value="all">全部年度</option>
            <option value="year">指定學年度</option>
          </select>
        </div>
        <div id="specificYearBox" style="display:none;">
          <label>指定學年度</label>
          <input type="number" name="specific_year" placeholder="例如：114">
        </div>
      </div>

      <button class="btn" type="submit">開始快速分析</button>
    </form>

    {% if excel_error %}<div class="result result-yellow">{{ excel_error }}</div>{% endif %}

    {% if analysis_ready %}
      <div class="detect-box">
        <strong>自動辨識結果</strong><br>
        研究獎勵：工作表「{{ research_detect.sheet }}」；年度欄「{{ research_detect.year }}」；學院欄「{{ research_detect.college }}」；系所欄「{{ research_detect.dept }}」；金額欄「{{ research_detect.amount }}」。<br>
        {% if exhibition_detect %}
        展演獎勵：工作表「{{ exhibition_detect.sheet }}」；年度欄「{{ exhibition_detect.year }}」；學院欄「{{ exhibition_detect.college }}」；系所欄「{{ exhibition_detect.dept }}」；金額欄「{{ exhibition_detect.amount }}」。
        {% endif %}
      </div>



      <div class="dashboard-title">近年研究績效概況</div>
      <div class="dashboard-sub">先看整體指標，再依需要切換年度趨勢、學院比較與詳細數據。</div>

      <div class="kpis">
        <div class="kpi">
          <div class="kpi-label">研究獎勵件數</div>
          <div class="kpi-value">{{ research_total_cases }}<span class="kpi-unit">件</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-label">研究獎勵核發</div>
          <div class="kpi-value">{{ "%.1f"|format(research_total_amount / 10000) }}<span class="kpi-unit">萬元</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-label">展演獎勵件數</div>
          <div class="kpi-value">{{ exhibition_total_cases }}<span class="kpi-unit">件</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-label">展演獎勵核發</div>
          <div class="kpi-value">{{ "%.1f"|format(exhibition_total_amount / 10000) }}<span class="kpi-unit">萬元</span></div>
        </div>
      </div>

      <div class="tabs">
        <button type="button" class="tab-btn active" onclick="showTab('trend', this)">📈 年度趨勢</button>
        <button type="button" class="tab-btn" onclick="showTab('college', this)">🏫 學院比較</button>
        <button type="button" class="tab-btn" onclick="showTab('detail', this)">📋 詳細數據</button>
      </div>

      <div id="trend" class="tab-panel active">
        <div class="chart-grid">
          <div class="chart-box">
            <h3 style="margin-top:0;color:#174e73;">年度獎勵件數趨勢</h3>
            <div class="chart-note">研究獎勵與展演獎勵分線比較。</div>
            <div class="chart-frame"><canvas id="caseChart"></canvas></div>
          </div>
          <div class="chart-box">
            <h3 style="margin-top:0;color:#174e73;">年度核發金額</h3>
            <div class="chart-note">單位：萬元</div>
            <div class="chart-frame"><canvas id="amountChart"></canvas></div>
          </div>
        </div>
      </div>

      <div id="college" class="tab-panel">
        <div class="chart-grid">
          <div class="chart-box">
            <h3 style="margin-top:0;color:#174e73;">研究獎勵學院前 5 名</h3>
            <div class="chart-note">依獎勵件數排序</div>
            <div class="chart-frame"><canvas id="researchCollegeChart"></canvas></div>
          </div>
          <div class="chart-box">
            <h3 style="margin-top:0;color:#174e73;">展演獎勵學院前 5 名</h3>
            <div class="chart-note">依獎勵件數排序</div>
            <div class="chart-frame"><canvas id="exhibitionCollegeChart"></canvas></div>
          </div>
        </div>
      </div>

      <div id="detail" class="tab-panel">
        <div class="section-title detail-table">年度明細</div>
        <table>
          <thead>
            <tr>
              <th>學年度</th>
              <th>研究獎勵件數</th>
              <th>研究核發金額</th>
              <th>展演獎勵件數</th>
              <th>展演核發金額</th>
            </tr>
          </thead>
          <tbody>
            {% for r in combined_annual %}
            <tr>
              <td>{{ r.年度 }}</td>
              <td>{{ r.研究獎勵件數 }}</td>
              <td>{{ "{:,}".format(r.研究核發金額) }}</td>
              <td>{{ r.展演獎勵件數 }}</td>
              <td>{{ "{:,}".format(r.展演核發金額) }}</td>
            </tr>
            {% endfor %}
          </tbody>
        </table>

        {% if analysis_summary %}
        <div class="section-title">📝 分析摘要</div>
        <div class="result result-purple">{{ analysis_summary }}</div>
        {% endif %}
      </div>

    {% endif %}
  </div>


<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<script>
function toggleYearInput(){
  const mode = document.getElementById("periodMode");
  const box = document.getElementById("specificYearBox");
  if(mode && box){ box.style.display = mode.value === "year" ? "block" : "none"; }
}

toggleYearInput();

function showTab(id, btn){
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  const panel = document.getElementById(id);
  if(panel) panel.classList.add("active");
  if(btn) btn.classList.add("active");

  // 切換到隱藏過的圖表時，重新調整尺寸
  setTimeout(() => {
    [window.caseChartObj, window.amountChartObj, window.researchCollegeChartObj, window.exhibitionCollegeChartObj]
      .filter(Boolean)
      .forEach(c => { c.resize(); c.update("none"); });
  }, 50);
}

{% if analysis_ready %}
const chartRows = {{ combined_annual | tojson }};
const researchCollege = {{ research_college | tojson }};
const exhibitionCollege = {{ exhibition_college | tojson }};
const labels = chartRows.map(r => String(r["年度"]));

/* 在圖上直接顯示數字，不必一直對照座標軸 */
const valueLabelPlugin = {
  id: "valueLabelPlugin",
  afterDatasetsDraw(chart) {
    const {ctx} = chart;
    ctx.save();
    ctx.font = "600 12px sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";

    chart.data.datasets.forEach((dataset, di) => {
      const meta = chart.getDatasetMeta(di);
      meta.data.forEach((element, i) => {
        const value = dataset.data[i];
        if(value === null || value === undefined) return;
        const pos = element.tooltipPosition();
        ctx.fillText(String(value), pos.x, pos.y - 6);
      });
    });
    ctx.restore();
  }
};

window.caseChartObj = new Chart(document.getElementById("caseChart"), {
  type: "line",
  data: {
    labels,
    datasets: [
      {
        label: "研究獎勵",
        data: chartRows.map(r => r["研究獎勵件數"]),
        tension: 0.25,
        pointRadius: 5,
        pointHoverRadius: 7,
        borderWidth: 3
      },
      {
        label: "展演獎勵",
        data: chartRows.map(r => r["展演獎勵件數"]),
        tension: 0.25,
        pointRadius: 5,
        pointHoverRadius: 7,
        borderWidth: 3
      }
    ]
  },
  plugins:[valueLabelPlugin],
  options:{
    responsive:true,
    maintainAspectRatio:false,
    resizeDelay:100,
    layout:{padding:{top:22,right:16,left:8,bottom:4}},
    plugins:{legend:{position:"bottom"}},
    scales:{
      y:{beginAtZero:true, title:{display:true,text:"件數"}},
      x:{title:{display:true,text:"學年度"}}
    }
  }
});

window.amountChartObj = new Chart(document.getElementById("amountChart"), {
  type: "bar",
  data: {
    labels,
    datasets: [
      {
        label:"研究獎勵",
        data:chartRows.map(r => Number((r["研究核發金額"]/10000).toFixed(1)))
      },
      {
        label:"展演獎勵",
        data:chartRows.map(r => Number((r["展演核發金額"]/10000).toFixed(1)))
      }
    ]
  },
  plugins:[valueLabelPlugin],
  options:{
    responsive:true,
    maintainAspectRatio:false,
    resizeDelay:100,
    layout:{padding:{top:22}},
    plugins:{legend:{position:"bottom"}},
    scales:{
      y:{beginAtZero:true,title:{display:true,text:"萬元"}},
      x:{title:{display:true,text:"學年度"}}
    }
  }
});

function topFive(rows){
  return rows
    .slice()
    .sort((a,b) => Number(b["獎勵件數"]) - Number(a["獎勵件數"]))
    .slice(0,5);
}

function collegeChart(canvasId, rows){
  const data = topFive(rows);
  return new Chart(document.getElementById(canvasId), {
    type:"bar",
    data:{
      labels:data.map(r => String(r["院級"])),
      datasets:[{
        label:"獎勵件數",
        data:data.map(r => Number(r["獎勵件數"]))
      }]
    },
    plugins:[valueLabelPlugin],
    options:{
      indexAxis:"y",
      responsive:true,
      maintainAspectRatio:false,
      layout:{padding:{right:28}},
      plugins:{legend:{display:false}},
      scales:{
        x:{beginAtZero:true,title:{display:true,text:"件數"}},
        y:{ticks:{autoSkip:false}}
      }
    }
  });
}

window.researchCollegeChartObj = collegeChart("researchCollegeChart", researchCollege);
window.exhibitionCollegeChartObj = collegeChart("exhibitionCollegeChart", exhibitionCollege);
{% endif %}
</script>

<div class="footer">研發行政智慧工作台 PoC｜Excel 統計定義可依正式獎勵辦法再調整。</div>
</div>
</body>
</html>
"""


# =========================================================
# 路由
# =========================================================

@app.route("/")
def home():
    return render_template_string(HOME_HTML)


@app.route("/teacher", methods=["GET", "POST"])
def teacher():
    answer = ""
    question = ""
    screen_result = ""

    if request.method == "POST":
        action = request.form.get("action")

        if action == "qa":
            question = request.form.get("question", "")
            response = client.responses.create(
                model="gpt-5.4-mini",
                instructions=f"""
你是「研發 AI 通」，協助實踐大學教師查詢研究行政資訊。
請嚴格依據下方知識庫回答。
1. 優先使用實踐大學研究發展處資料。
2. 不得自行捏造日期、金額、資格或行政程序。
3. 若知識庫不足，明確說目前資料庫沒有足夠資訊，建議洽研發處或查最新公告。
4. 使用繁體中文，簡潔清楚，不使用 Markdown。
5. 最後註明：資料來源：研發 AI 通現有知識庫。實際辦理仍請以實踐大學研究發展處及國科會最新公告為準。

知識庫：
{KNOWLEDGE}
""",
                input=question
            )
            answer = response.output_text

        elif action == "screen":
            pi_qualified = request.form.get("pi_qualified")
            phd_years = request.form.get("phd_years")
            work_years = request.form.get("work_years")
            applied_before = request.form.get("applied_before")
            within_three = request.form.get("within_three")
            human_research = request.form.get("human_research")

            result = []
            if pi_qualified == "yes":
                result.append("一、您表示目前符合國科會計畫主持人基本資格。")
            else:
                result.append("一、目前尚不能確認您符合國科會計畫主持人基本資格，建議先向研發處確認。")

            try:
                phd = int(phd_years)
                work = int(work_years)
                if phd <= 5 or work <= 5:
                    result.append("二、依目前輸入條件，您可能符合新進人員研究計畫的五年條件之一。")
                else:
                    result.append("二、依目前輸入條件，您可能不屬於新進人員研究計畫類別，可進一步評估一般研究計畫。")
            except Exception:
                result.append("二、目前資料不足，無法判斷新進人員研究計畫類別。")

            if pi_qualified == "yes" and applied_before == "no" and within_three == "yes":
                result.append("三、依現有資料，您可能符合「從未申請」類型隨到隨審的基本條件。")
            elif applied_before == "yes":
                result.append("三、您表示曾申請過國科會研究計畫，因此不能單純以「從未申請」資格適用此類隨到隨審。")
            else:
                result.append("三、目前資料不足以確認隨到隨審資格。")

            if human_research == "yes":
                result.append("四、研究涉及訪談、問卷或可識別個人資料，建議進一步確認研究倫理審查程序。")

            result.append("\n以上為研發 AI 通初步快篩，不代表正式資格認定。")
            screen_result = "\n\n".join(result)

    return render_template_string(
        TEACHER_HTML,
        answer=answer,
        question=question,
        screen_result=screen_result
    )


@app.route("/admin", methods=["GET", "POST"])
def admin():
    teacher_email = ""
    email_result = ""
    reminder_email = ""
    reminder_subject = ""
    send_message = ""
    send_success = False

    excel_error = ""
    analysis_summary = ""
    research_detect = {}
    exhibition_detect = {}
    analysis_ready = False
    combined_annual = []
    research_college = []
    exhibition_college = []
    research_total_cases = 0
    research_total_amount = 0
    exhibition_total_cases = 0
    exhibition_total_amount = 0
    summary_data = ""
    president_summary = ""

    reminders = load_reminders()

    if request.method == "POST":
        action = request.form.get("action")

        if action == "email_reply":
            teacher_email = request.form.get("teacher_email", "")
            if teacher_email.strip():
                response = client.responses.create(
                    model="gpt-5.4-mini",
                    instructions=f"""
你是實踐大學「研發 AI 通」教師來信回覆助手。
使用者是研發行政承辦人，會貼上教師詢問研究行政問題的 Email。
請依下方知識庫產生可供承辦人修改後寄出的回覆。
規則：
1. 使用繁體中文。
2. 開頭「老師您好：」
3. 語氣專業、親切、簡潔，先直接回答核心問題。
4. 只能依知識庫規定，不得捏造截止日期、金額、承辦人、電話、Email、表單名稱或程序。
5. 資料不足時明確說仍需進一步確認。
6. 不使用 Markdown。
7. 結尾：
如有其他問題，歡迎再與研發處聯繫，謝謝。
敬祝
順心

知識庫：
{KNOWLEDGE}
""",
                    input=teacher_email
                )
                email_result = response.output_text

        elif action == "add_reminder":
            title = request.form.get("reminder_title", "")
            deadline = request.form.get("deadline", "")
            remind_days = int(request.form.get("remind_days", 7))

            if title and deadline:
                reminders.append({
                    "id": int(datetime.now().timestamp()),
                    "title": title,
                    "deadline": deadline,
                    "remind_days": remind_days
                })
                save_reminders(reminders)

        elif action == "delete_reminder":
            reminder_id = request.form.get("reminder_id")
            reminders = [
                item for item in reminders
                if str(item["id"]) != str(reminder_id)
            ]
            save_reminders(reminders)

        elif action == "generate_notice":
            reminder_id = request.form.get("reminder_id")
            selected = next(
                (item for item in reminders if str(item["id"]) == str(reminder_id)),
                None
            )
            if selected:
                deadline_date = datetime.strptime(selected["deadline"], "%Y-%m-%d").date()
                days_left = (deadline_date - date.today()).days
                reminder_subject = f"研發處提醒：{selected['title']}"

                response = client.responses.create(
                    model="gpt-5.4-mini",
                    instructions="""
你是「研發 AI 通」研究行政通知信助手。
根據提醒事項、截止日期與剩餘天數，產生一封寄給教師的提醒 Email。
1. 使用繁體中文。
2. 開頭「各位老師您好：」
3. 明確寫出事項與截止日期。
4. 接近截止時提醒尚未完成者儘速辦理。
5. 不自行增加未提供的規定、附件、承辦人、電話或 Email。
6. 不使用 Markdown。
7. 結尾：
如有相關問題，歡迎與研發處聯繫，謝謝。
敬祝
順心
""",
                    input=f"""
提醒事項：{selected["title"]}
截止日期：{selected["deadline"]}
距離截止日：{days_left} 天
"""
                )
                reminder_email = response.output_text

        elif action == "send_notice":
            recipients = request.form.get("recipients", "")
            reminder_email = request.form.get("email_body", "")
            reminder_subject = request.form.get("email_subject", "研發處研究行政提醒")
            send_success, send_message = send_email(
                recipients, reminder_subject, reminder_email
            )

        elif action == "analyze_excel":
            f = request.files.get("performance_file")
            period_mode = request.form.get("period_mode", "all")
            specific_year = request.form.get("specific_year", "").strip()

            if not f or not f.filename:
                excel_error = "請先選擇 Excel 檔案。"
            else:
                try:
                    research, exhibition = parse_performance_excel(f)

                    if period_mode == "year" and not specific_year:
                        raise ValueError("選擇「指定學年度」時，請輸入學年度，例如 114。")

                    research = filter_result_by_period(
                        research, period_mode, int(specific_year) if specific_year else None
                    )
                    exhibition = filter_result_by_period(
                        exhibition, period_mode, int(specific_year) if specific_year else None
                    )

                    research_detect = {
                        "sheet": research["sheet_name"],
                        "year": research["year_col"],
                        "college": research["college_col"],
                        "dept": research["dept_col"],
                        "amount": research["amount_col"],
                    }
                    if exhibition:
                        exhibition_detect = {
                            "sheet": exhibition["sheet_name"],
                            "year": exhibition["year_col"],
                            "college": exhibition["college_col"],
                            "dept": exhibition["dept_col"],
                            "amount": exhibition["amount_col"],
                        }

                    years = sorted(
                        set(research["annual"]["申請學年度"].tolist()) |
                        (set(exhibition["annual"]["申請學年度"].tolist()) if exhibition is not None else set())
                    )

                    if not years:
                        raise ValueError("依目前篩選條件找不到可分析的年度資料。")

                    r_map = research["annual"].set_index("申請學年度").to_dict("index")
                    e_map = (
                        exhibition["annual"].set_index("申請學年度").to_dict("index")
                        if exhibition is not None else {}
                    )

                    for y in years:
                        combined_annual.append({
                            "年度": int(y),
                            "研究獎勵件數": int(r_map.get(y, {}).get("獎勵件數", 0)),
                            "研究核發金額": int(r_map.get(y, {}).get("核發總金額", 0)),
                            "展演獎勵件數": int(e_map.get(y, {}).get("獎勵件數", 0)),
                            "展演核發金額": int(e_map.get(y, {}).get("核發總金額", 0)),
                        })

                    research_college = table_records(research["college"].head(8))
                    exhibition_college = table_records(exhibition["college"].head(8)) if exhibition is not None else []

                    research_total_cases = int(research["annual"]["獎勵件數"].sum())
                    research_total_amount = int(research["annual"]["核發總金額"].sum())

                    if exhibition is not None:
                        exhibition_total_cases = int(exhibition["annual"]["獎勵件數"].sum())
                        exhibition_total_amount = int(exhibition["annual"]["核發總金額"].sum())

                    # 摘要只送彙整後的數字，不送教師姓名。
                    try:
                        summary_data = build_exec_summary_data(research, exhibition)
                        response = client.responses.create(
                            model="gpt-5.4-mini",
                            instructions="""
你是大學研發行政資料分析助手。
根據提供的研究獎勵與展演獎勵彙整統計，撰寫一段簡潔「分析摘要」。
使用繁體中文，約120至180字。
比較年度件數、核發金額與主要學院分布，只描述資料支持的趨勢，不猜測原因。
若只有單一年份，就描述該年度的研究與展演表現，不硬做年增比較。
不要稱為校長摘要或主管摘要，不使用 Markdown 標題或符號。
""",
                            input=summary_data
                        )
                        analysis_summary = response.output_text
                    except Exception:
                        analysis_summary = "統計圖表已完成；AI 摘要目前無法產生，可稍後再試。"

                    analysis_ready = True

                except Exception as e:
                    excel_error = f"Excel 分析失敗：{e}"

    # 提醒倒數
    reminder_view = []
    today = date.today()
    for item in reminders:
        try:
            deadline_date = datetime.strptime(item["deadline"], "%Y-%m-%d").date()
            days_left = (deadline_date - today).days
            reminder_view.append({
                "id": item["id"],
                "title": item["title"],
                "deadline": item["deadline"],
                "remind_days": item["remind_days"],
                "days_left": days_left
            })
        except Exception:
            pass
    reminder_view.sort(key=lambda x: x["deadline"])

    return render_template_string(
        ADMIN_HTML,
        teacher_email=teacher_email,
        email_result=email_result,
        reminders=reminder_view,
        reminder_email=reminder_email,
        reminder_subject=reminder_subject,
        send_message=send_message,
        send_success=send_success,
        excel_error=excel_error,
        analysis_summary=analysis_summary,
        research_detect=research_detect,
        exhibition_detect=exhibition_detect,
        analysis_ready=analysis_ready,
        combined_annual=combined_annual,
        research_college=research_college,
        exhibition_college=exhibition_college,
        research_total_cases=research_total_cases,
        research_total_amount=research_total_amount,
        exhibition_total_cases=exhibition_total_cases,
        exhibition_total_amount=exhibition_total_amount,
        summary_data=summary_data,
        president_summary=president_summary
    )


if __name__ == "__main__":
    app.run(debug=True)
