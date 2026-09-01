from flask import Flask, request, render_template_string
from openai import OpenAI
from dotenv import load_dotenv
from datetime import date, datetime, timedelta
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import smtplib
import os
import re
import json
import io
from urllib.parse import quote

import pandas as pd
from pypdf import PdfReader

load_dotenv()

app = Flask(__name__)
client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

MAIL_USERNAME = os.getenv("MAIL_USERNAME")
MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")

REMINDER_FILE = "reminders.json"
QUESTION_FILE = "questions.json"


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
# 國科會 PDF 知識庫｜knowledge/nstc
# =========================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
NSTC_FOLDER = os.path.join(BASE_DIR, "knowledge", "nstc")


def load_nstc_documents():
    """
    啟動時讀取 knowledge/nstc 內所有 PDF。
    以每一頁保存，之後依教師問題挑選最相關頁面，
    避免把所有 PDF 全部送給 AI。
    """
    documents = []

    if not os.path.exists(NSTC_FOLDER):
        print(f"國科會知識庫資料夾不存在：{NSTC_FOLDER}")
        return documents

    for filename in sorted(os.listdir(NSTC_FOLDER)):
        if not filename.lower().endswith(".pdf"):
            continue

        file_path = os.path.join(NSTC_FOLDER, filename)

        try:
            reader = PdfReader(file_path)

            for page_no, page in enumerate(reader.pages, start=1):
                page_text = page.extract_text() or ""
                page_text = re.sub(r"\s+", " ", page_text).strip()

                if page_text:
                    documents.append({
                        "filename": filename,
                        "page": page_no,
                        "text": page_text
                    })

            print(f"已載入：{filename}（{len(reader.pages)} 頁）")

        except Exception as e:
            print(f"讀取 {filename} 失敗：{e}")

    print(f"國科會 PDF 知識庫共載入 {len(documents)} 頁")
    return documents


def _search_units(text):
    text = (text or "").lower()
    units = set()

    for token in re.findall(r"[a-z0-9_\-]+|[\u4e00-\u9fff]+", text):
        if re.fullmatch(r"[\u4e00-\u9fff]+", token):
            for n in (2, 3, 4):
                if len(token) >= n:
                    for i in range(len(token) - n + 1):
                        units.add(token[i:i+n])
        else:
            if len(token) >= 2:
                units.add(token)

    return units


def search_nstc_knowledge(question, top_k=6, max_chars=14000):
    """
    從 PDF 頁面中找與問題最相關的內容。
    這是競賽 PoC 用的輕量檢索，不需另外建向量資料庫。
    """
    if not NSTC_DOCUMENTS:
        return "", []

    q_units = _search_units(question)
    if not q_units:
        return "", []

    scored = []

    for doc in NSTC_DOCUMENTS:
        doc_units = _search_units(doc["text"])
        overlap = q_units.intersection(doc_units)

        score = sum(len(x) - 1 for x in overlap)

        for keyword in [
            "新進人員", "一般型", "隨到隨審", "專題研究計畫",
            "主持人", "申請資格", "申請", "研究倫理", "經費",
            "博士", "年限", "截止", "作業要點", "FAQ"
        ]:
            if keyword in (question or "") and keyword in doc["text"]:
                score += 12

        if score > 0:
            scored.append((score, doc))

    scored.sort(key=lambda x: x[0], reverse=True)
    selected = scored[:top_k]

    excerpts = []
    sources = []
    used_chars = 0

    for score, doc in selected:
        block = (
            f"\n===== 國科會文件：{doc['filename']}｜第 {doc['page']} 頁 =====\n"
            f"{doc['text']}\n"
        )

        if used_chars + len(block) > max_chars:
            remain = max_chars - used_chars
            if remain > 300:
                excerpts.append(block[:remain])
            break

        excerpts.append(block)
        used_chars += len(block)
        sources.append(f"{doc['filename']} 第{doc['page']}頁")

    return "\n".join(excerpts), sources


NSTC_DOCUMENTS = load_nstc_documents()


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




def classify_teacher_question(question):
    q = (question or "").strip()
    if any(k in q for k in ["國科會", "NSTC", "專題研究", "隨到隨審", "新進人員", "主持人資格"]):
        return "國科會申請"
    if any(k in q for k in ["經費", "主持費", "核銷", "預算", "補助款"]):
        return "經費／核銷"
    if any(k in q for k in ["校內", "送件", "流程", "簽核", "截止", "期限"]):
        return "校內流程"
    if any(k in q for k in ["執行", "展延", "變更", "結案", "期中", "成果報告"]):
        return "計畫執行"
    return "其他"


def load_questions():
    if not os.path.exists(QUESTION_FILE):
        return []
    try:
        with open(QUESTION_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def save_questions(items):
    with open(QUESTION_FILE, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


def save_teacher_question(question, answer, sources=None):
    items = load_questions()
    items.append({
        "id": int(datetime.now().timestamp() * 1000),
        "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "question": (question or "").strip(),
        "answer": (answer or "").strip(),
        "category": classify_teacher_question(question),
        "sources": sources or []
    })
    items = items[-100:]
    save_questions(items)



def build_gmail_compose_url(to_emails, subject, body):
    """產生 Gmail 撰寫信件網址，由行政人員人工確認後寄出。"""
    recipients = ",".join(
        [x.strip() for x in (to_emails or "").split(",") if x.strip()]
    )
    base = "https://mail.google.com/mail/?view=cm&fs=1"
    return (
        f"{base}"
        f"&to={quote(recipients)}"
        f"&su={quote(subject or '')}"
        f"&body={quote(body or '')}"
    )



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



def normalize_college_value(value):
    """
    將同一學院的不同寫法整理成同一名稱，
    讓跨年度 Excel 可以一起比較。
    """
    s = str(value).strip()

    mapping = {
        "管院": "管理學院",
        "管理": "管理學院",
        "管理學院": "管理學院",

        "設計": "設計學院",
        "設計學院": "設計學院",

        "民生": "民生學院",
        "民生學院": "民生學院",

        "文創": "文化與創意學院（高雄）",
        "文化與創意學院(高)": "文化與創意學院（高雄）",
        "文化與創意學院（高）": "文化與創意學院（高雄）",
        "文化與創意學院（高雄）": "文化與創意學院（高雄）",

        "商資": "商學與資訊學院（高雄）",
        "商學與資訊學院(高)": "商學與資訊學院（高雄）",
        "商學與資訊學院（高）": "商學與資訊學院（高雄）",
        "商學與資訊學院（高雄）": "商學與資訊學院（高雄）",

        "法": "法學院",
        "法學院": "法學院",

        "國際": "國際學程",
        "國際學程": "國際學程",

        "共課": "共同課程委員會",
        "共同課程委員會": "共同課程委員會",
    }

    if not s or s.lower() == "nan":
        return "未提供學院"

    return mapping.get(s, s)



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

    work["_學院標準"] = work[college_col].apply(normalize_college_value)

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
        "all_rows": work.copy(),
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
    all_rows = result.get("all_rows", award_rows).copy()

    # 使用 _年度 篩選
    award_rows = award_rows[award_rows["_年度"].isin(years_kept)].copy()
    all_rows = all_rows[all_rows["_年度"].isin(years_kept)].copy()

    result["annual"] = annual
    result["all_rows"] = all_rows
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



def filter_result_by_college(result, college_choice="all"):
    """
    依標準化後的學院名稱篩選，並重新計算年度、學院與系所統計。
    """
    if result is None or not college_choice or college_choice == "all":
        return result

    result = dict(result)

    all_rows = result.get("all_rows", pd.DataFrame()).copy()
    if all_rows.empty:
        return result

    if "_學院標準" not in all_rows.columns:
        all_rows["_學院標準"] = "未提供學院"

    all_rows = all_rows[all_rows["_學院標準"] == college_choice].copy()

    if all_rows.empty:
        result["annual"] = pd.DataFrame(
            columns=["申請學年度", "申請總件數", "獎勵件數", "核發總金額",
                     "平均每件獎勵", "獎勵件數年增率", "核發金額年增率"]
        )
        result["college"] = pd.DataFrame(columns=["院級", "獎勵件數", "核發總金額"])
        result["dept"] = pd.DataFrame(columns=["院級", "系級", "獎勵件數", "核發總金額"])
        result["all_rows"] = all_rows
        result["award_rows"] = all_rows.copy()
        return result

    annual = (
        all_rows.groupby("_年度", as_index=False)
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

    award_rows = all_rows[all_rows["_有獎勵"]].copy()

    college = pd.DataFrame(columns=["院級", "獎勵件數", "核發總金額"])
    dept = pd.DataFrame(columns=["院級", "系級", "獎勵件數", "核發總金額"])

    if not award_rows.empty:
        college = (
            award_rows.groupby("_學院標準", as_index=False)
            .agg(獎勵件數=("_有獎勵", "size"), 核發總金額=("_核發金額", "sum"))
            .rename(columns={"_學院標準": "院級"})
            .sort_values(["獎勵件數", "核發總金額"], ascending=False)
        )
        college["核發總金額"] = college["核發總金額"].fillna(0).round(0).astype(int)

        dept_col = result["dept_col"]
        if dept_col in award_rows.columns:
            dcol = dept_col
        elif "_系所" in award_rows.columns:
            dcol = "_系所"
        else:
            award_rows["_系所"] = "未提供系所"
            dcol = "_系所"

        dept = (
            award_rows.groupby(["_學院標準", dcol], as_index=False)
            .agg(獎勵件數=("_有獎勵", "size"), 核發總金額=("_核發金額", "sum"))
            .rename(columns={"_學院標準": "院級", dcol: "系級"})
            .sort_values(["獎勵件數", "核發總金額"], ascending=False)
            .head(10)
        )
        dept["核發總金額"] = dept["核發總金額"].fillna(0).round(0).astype(int)

    result["annual"] = annual
    result["college"] = college
    result["dept"] = dept
    result["all_rows"] = all_rows
    result["award_rows"] = award_rows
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
      <h2>✅ 國科會申請資格快篩</h2>
      <div class="desc">先判斷可能適用的「計畫類別」，再判斷是否可能符合「隨到隨審」申請方式。此為初步快篩，正式資格仍以國科會最新規定及校內審核為準。</div>
      <form method="post">
        <input type="hidden" name="action" value="screen">

        <label>1. 您目前在本校的身分／職級為何？</label>
        <select name="position">
          <option value="">請選擇</option>
          <option value="assistant_or_above">助理教授以上之專任教師</option>
          <option value="lecturer_3plus">專任講師滿 3 年，且有符合規定之研究成果</option>
          <option value="researcher">具博士學位之助理研究員以上或相當資格</option>
          <option value="other">其他／不確定</option>
        </select>

        <label>2. 擔任專任教學／研究職務的累計年資？</label>
        <select name="work_years_band">
          <option value="">請選擇</option>
          <option value="0_3">3 年內</option>
          <option value="3_5">超過 3 年、5 年內</option>
          <option value="over_5">超過 5 年</option>
          <option value="unknown">不確定</option>
        </select>

        <label>3. 取得博士學位至今多久？</label>
        <select name="phd_years_band">
          <option value="">請選擇</option>
          <option value="0_3">3 年內</option>
          <option value="3_5">超過 3 年、5 年內</option>
          <option value="over_5">超過 5 年</option>
          <option value="no_phd">尚未取得博士學位</option>
          <option value="unknown">不確定</option>
        </select>

        <label>4. 過去是否曾向國科會申請過研究計畫？</label>
        <select name="applied_before">
          <option value="">請選擇</option>
          <option value="never">從未申請</option>
          <option value="applied_not_funded">曾申請，但未獲補助</option>
          <option value="funded">曾獲國科會研究計畫補助</option>
          <option value="unknown">不確定</option>
        </select>

        <label>5. 是否符合下列任一「三年內」情形？</label>
        <select name="within_three">
          <option value="">請選擇</option>
          <option value="yes">是：起聘／取得博士／取得主持人資格在三年內</option>
          <option value="no">否</option>
          <option value="unknown">不確定</option>
        </select>

        <label>6. 您目前的申請情境？</label>
        <select name="application_context">
          <option value="">請選擇</option>
          <option value="annual">目前在年度一般申請期間</option>
          <option value="missed">已錯過年度一般申請期限</option>
          <option value="special">海外返國、借調歸建、育兒／身障等特殊情形</option>
          <option value="unknown">不確定</option>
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
      <h2>📣 計畫公告與三階段提醒中心</h2>
      <div class="desc">
        一次輸入計畫資料與全校收件信箱：建立時可立即產生並寄出「第一封計畫公告」，
        同時建立 3 次後續提醒。PoC 版會記住三個提醒日期，承辦人可在各節點一鍵產生／寄出提醒信。
      </div>

      <form method="post">
        <input type="hidden" name="action" value="add_plan_notice">

        <label>計畫名稱</label>
        <input type="text" name="plan_name" placeholder="例如：國科會115年度專題研究計畫" required>

        <label>國科會公告日期</label>
        <input type="date" name="announcement_date" required>

        <label>校內截止日期</label>
        <input type="date" name="deadline" required>

        <label>適用對象</label>
        <select name="audience">
          <option value="全校教師">全校教師</option>
          <option value="專任教師">專任教師</option>
          <option value="新進教師">新進教師</option>
          <option value="特定學院／系所">特定學院／系所</option>
        </select>

        <label>全校公告收件 Email</label>
        <input type="text" name="announcement_recipients"
               placeholder="例如：faculty-list@usc.edu.tw；Demo 可先填自己的測試信箱" required>
        <div style="font-size:12px;color:#7a8790;margin-top:-5px;margin-bottom:10px;">
          多個 Email 請用英文逗號分隔。建議 Demo 先寄自己的測試信箱。
        </div>

        <label>計畫公告／申請網址</label>
        <input type="text" name="plan_url" placeholder="可貼國科會公告或校內申請網址">

        <label>第一次提醒</label>
        <select name="reminder1_days">
          <option value="45">截止前 45 天</option>
          <option value="30" selected>截止前 30 天</option>
          <option value="21">截止前 21 天</option>
          <option value="14">截止前 14 天</option>
        </select>

        <label>第二次提醒</label>
        <select name="reminder2_days">
          <option value="21">截止前 21 天</option>
          <option value="14" selected>截止前 14 天</option>
          <option value="7">截止前 7 天</option>
          <option value="5">截止前 5 天</option>
        </select>

        <label>第三次提醒</label>
        <select name="reminder3_days">
          <option value="7">截止前 7 天</option>
          <option value="5">截止前 5 天</option>
          <option value="3" selected>截止前 3 天</option>
          <option value="1">截止前 1 天</option>
        </select>

        <button class="btn btn-green" type="submit"
                onclick="return confirm('將建立三次提醒，並立即寄出第一封計畫公告。確定嗎？');">
          📨 建立三次提醒＋開啟 Gmail 首次公告
        </button>
      </form>

      {% for item in reminders %}
      <div class="reminder">
        <strong>{{ item.title }}</strong><br>
        <span style="color:#71808a;font-size:13px;">
          對象：{{ item.audience }}｜校內截止：{{ item.deadline }}
        </span>

        <div style="margin-top:10px;padding:10px 12px;background:#f7fafc;border-radius:10px;line-height:1.9;">
          <div>📨 首次公告：{{ item.announcement_date }}
            {% if item.announcement_sent %}<span style="color:#23865c;">（已寄出）</span>
            {% else %}<span style="color:#b26a16;">（尚未寄出／寄送失敗）</span>{% endif %}
          </div>
          <div>🔔 第一次提醒：{{ item.reminder1_date }}（截止前 {{ item.reminder1_days }} 天）</div>
          <div>🔔 第二次提醒：{{ item.reminder2_date }}（截止前 {{ item.reminder2_days }} 天）</div>
          <div>⏰ 第三次提醒：{{ item.reminder3_date }}（截止前 {{ item.reminder3_days }} 天）</div>
        </div>

        {% if item.days_left < 0 %}
          <div class="status-danger">🔴 校內截止日已逾期 {{ -item.days_left }} 天</div>
        {% elif item.days_left == 0 %}
          <div class="status-danger">🔴 今天為校內截止日</div>
        {% elif item.days_left <= item.reminder3_days %}
          <div class="status-warning">⏰ 已進入第三次提醒階段｜剩 {{ item.days_left }} 天</div>
        {% elif item.days_left <= item.reminder2_days %}
          <div class="status-warning">🔔 已進入第二次提醒階段｜剩 {{ item.days_left }} 天</div>
        {% elif item.days_left <= item.reminder1_days %}
          <div class="status-warning">🔔 已進入第一次提醒階段｜剩 {{ item.days_left }} 天</div>
        {% else %}
          <div class="status-ok">🟢 距離校內截止尚有 {{ item.days_left }} 天</div>
        {% endif %}

        <div class="actions" style="flex-wrap:wrap;">
          <form method="post">
            <input type="hidden" name="action" value="generate_plan_notice">
            <input type="hidden" name="reminder_id" value="{{ item.id }}">
            <input type="hidden" name="notice_type" value="reminder1">
            <button class="btn" type="submit">🔔 第一次提醒信</button>
          </form>

          <form method="post">
            <input type="hidden" name="action" value="generate_plan_notice">
            <input type="hidden" name="reminder_id" value="{{ item.id }}">
            <input type="hidden" name="notice_type" value="reminder2">
            <button class="btn btn-purple" type="submit">🔔 第二次提醒信</button>
          </form>

          <form method="post">
            <input type="hidden" name="action" value="generate_plan_notice">
            <input type="hidden" name="reminder_id" value="{{ item.id }}">
            <input type="hidden" name="notice_type" value="reminder3">
            <button class="btn btn-green" type="submit">⏰ 第三次提醒信</button>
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
      <div style="margin-top:14px;font-weight:700;color:#174e73;">✉️ 提醒信草稿</div>
      <div class="result result-purple">{{ reminder_email }}</div>
      <form method="post">
        <input type="hidden" name="action" value="open_gmail">
        <input type="hidden" name="email_body" value="{{ reminder_email }}">
        <input type="hidden" name="email_subject" value="{{ reminder_subject }}">
        <label>收件者 Email（多人用英文逗號分隔）</label>
        <input type="text" name="recipients" value="{{ reminder_recipients }}" placeholder="teacher@example.com" required>
        <button class="btn btn-green" type="submit"
                onclick="return confirm('確定要寄出這封提醒信嗎？');">📨 寄出提醒</button>
      </form>
      {% endif %}

      {% if send_message %}
        <div class="result {% if send_success %}{% else %}result-yellow{% endif %}">{{ send_message }}</div>
      {% endif %}
      {% if gmail_url %}
        <a class="btn btn-green" href="{{ gmail_url }}" target="_blank" rel="noopener">✉️ 開啟 Gmail 寄信</a>
      {% endif %}

      <div style="margin-top:12px;font-size:12px;color:#7a8790;line-height:1.6;">
        ※ 目前 PoC 可「立即寄出首次公告＋建立三次提醒日期」。未來若要三次提醒在指定日期完全自動寄出，
        需再加背景排程／排程服務；Render 免費服務會休眠，不建議只靠目前 Flask 程式計時。
      </div>
    </div>
  </div>



<div class="panel" style="margin-top:24px;">
  <h2 style="color:#174e73;margin-top:0;">🗂️ 近期教師提問紀錄</h2>
  <div class="desc">
    顯示符合條件的最近 10 筆提問，可用關鍵字與類別快速篩選。
  </div>

  <form method="get" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end;margin-top:14px;">
    <div style="min-width:240px;flex:1;">
      <label style="font-weight:700;color:#174e73;">搜尋教師問題</label>
      <input type="text" name="q_search" value="{{ question_keyword }}"
             placeholder="例如：國科會、隨到隨審、主持費"
             style="width:100%;padding:10px;border:1px solid #ccd6dc;border-radius:8px;margin-top:6px;">
    </div>

    <div style="min-width:180px;">
      <label style="font-weight:700;color:#174e73;">問題類別</label>
      <select name="q_category"
              style="width:100%;padding:10px;border:1px solid #ccd6dc;border-radius:8px;margin-top:6px;">
        {% for c in ["全部","國科會申請","校內流程","計畫執行","經費／核銷","其他"] %}
        <option value="{{ c }}" {% if question_category == c %}selected{% endif %}>{{ c }}</option>
        {% endfor %}
      </select>
    </div>

    <div>
      <button type="submit" class="btn">🔎 搜尋／篩選</button>
    </div>

    <div>
      <a href="/admin" class="btn btn-gray" style="text-decoration:none;">清除條件</a>
    </div>
  </form>

  <div style="margin-top:10px;font-size:13px;color:#6f7f88;">
    符合條件共 {{ question_total }} 筆，目前顯示最近 10 筆。
  </div>

  {% if recent_questions %}
    {% for q in recent_questions %}
      <div class="reminder" style="margin-top:14px;">
        <div style="display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap;">
          <div style="font-size:12px;color:#7b8991;">{{ q.time }}</div>
          <div style="font-size:12px;background:#eef6fa;color:#174e73;padding:3px 8px;border-radius:12px;">
            {{ q.category or "其他" }}
          </div>
        </div>

        <strong style="display:block;color:#174e73;margin-top:6px;">教師提問</strong>
        <div style="margin-top:6px;line-height:1.7;">{{ q.question }}</div>

        <details style="margin-top:10px;">
          <summary style="cursor:pointer;color:#1978aa;font-weight:700;">查看 AI 回答</summary>
          <div style="margin-top:10px;white-space:pre-wrap;line-height:1.7;">{{ q.answer }}</div>
          {% if q.sources %}
          <div style="margin-top:8px;font-size:12px;color:#6f7f88;">
            參考文件：{{ q.sources | join("；") }}
          </div>
          {% endif %}
        </details>
      </div>
    {% endfor %}
  {% else %}
    <div class="result" style="margin-top:14px;">目前沒有符合條件的教師提問紀錄。</div>
  {% endif %}
</div>

<div class="panel" style="margin-top:24px;">
    <h2 style="color:#174e73;margin-top:0;">📊 教師研究績效分析暨摘要</h2>
    <div class="desc">
      可上傳不同年度、不同工作表名稱的 Excel。系統會自動辨識「年度、學院、系所、核發金額」欄位，
      並嘗試判斷研究論著與展演成果工作表。可依「分析期間 × 資料類型 × 全校／指定學院」快速切換。
    </div>

    <form method="post" enctype="multipart/form-data">
      <input type="hidden" name="action" value="analyze_excel">

      <label>上傳教師表現 Excel</label>
      <input type="file" name="performance_file" accept=".xlsx,.xls" required>

      <div class="filter-row" style="grid-template-columns:repeat(3,1fr);">
        <div>
          <label>分析期間</label>
          <select name="period_mode" id="periodMode" onchange="toggleYearInput()">
            <option value="last3" selected>近三年</option>
            <option value="all">全部年度</option>
            <option value="year">指定學年度</option>
          </select>
        </div>
        <div>
          <label>分析資料類型</label>
          <select name="analysis_type">
            <option value="auto" selected>自動辨識</option>
            <option value="research">研究論著</option>
            <option value="exhibition">展演成果</option>
            <option value="all">研究論著＋展演總覽</option>
          </select>
        </div>
        <div>
          <label>分析範圍</label>
          <select name="college_filter">
            <option value="all">全校</option>
            <option value="管理學院">管理學院</option>
            <option value="設計學院">設計學院</option>
            <option value="民生學院">民生學院</option>
            <option value="文化與創意學院（高雄）">文化與創意學院（高雄）</option>
            <option value="商學與資訊學院（高雄）">商學與資訊學院（高雄）</option>
            <option value="法學院">法學院</option>
            <option value="國際學程">國際學程</option>
            <option value="共同課程委員會">共同課程委員會</option>
          </select>
        </div>
      </div>

      <div id="specificYearBox" style="display:none;margin-top:12px;">
        <label>指定學年度</label>
        <input type="number" name="specific_year" placeholder="例如：114">
      </div>

      <button class="btn" type="submit">開始快速分析</button>
    </form>

    {% if excel_error %}<div class="result result-yellow">{{ excel_error }}</div>{% endif %}

    {% if analysis_ready %}
      <div class="detect-box">
        <strong>自動辨識結果</strong><br>
        研究論著：工作表「{{ research_detect.sheet }}」；年度欄「{{ research_detect.year }}」；學院欄「{{ research_detect.college }}」；系所欄「{{ research_detect.dept }}」；金額欄「{{ research_detect.amount }}」。<br>
        {% if exhibition_detect %}
        展演成果：工作表「{{ exhibition_detect.sheet }}」；年度欄「{{ exhibition_detect.year }}」；學院欄「{{ exhibition_detect.college }}」；系所欄「{{ exhibition_detect.dept }}」；金額欄「{{ exhibition_detect.amount }}」。
        {% endif %}
        <br><strong>本次分析：</strong>
        {% if selected_analysis_type == "research" %}研究論著
        {% elif selected_analysis_type == "exhibition" %}展演成果
        {% elif selected_analysis_type == "all" %}研究論著＋展演總覽
        {% else %}自動辨識{% endif %}
        ／{% if selected_college == "all" %}全校{% else %}{{ selected_college }}{% endif %}
      </div>



      <div class="dashboard-title">
        近年研究績效概況
        {% if selected_analysis_type == "research" %}｜研究論著
        {% elif selected_analysis_type == "exhibition" %}｜展演成果
        {% elif selected_analysis_type == "all" %}｜研究論著＋展演總覽
        {% endif %}
        {% if selected_college != "all" %}｜{{ selected_college }}{% endif %}
      </div>
      <div class="dashboard-sub">
        {% if selected_college == "all" %}
          全校整體指標，可切換年度趨勢、學院比較與詳細數據。
        {% else %}
          目前顯示 {{ selected_college }} 的研究與展演表現，可查看年度趨勢及系所明細。
        {% endif %}
      </div>

      <div class="kpis">
        {% if selected_analysis_type != "exhibition" %}
        <div class="kpi">
          <div class="kpi-label">研究論著獎勵件數</div>
          <div class="kpi-value">{{ research_total_cases }}<span class="kpi-unit">件</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-label">研究論著核發</div>
          <div class="kpi-value">{{ "%.1f"|format(research_total_amount / 10000) }}<span class="kpi-unit">萬元</span></div>
        </div>
        {% endif %}
        {% if selected_analysis_type != "research" %}
        <div class="kpi">
          <div class="kpi-label">展演成果獎勵件數</div>
          <div class="kpi-value">{{ exhibition_total_cases }}<span class="kpi-unit">件</span></div>
        </div>
        <div class="kpi">
          <div class="kpi-label">展演成果核發</div>
          <div class="kpi-value">{{ "%.1f"|format(exhibition_total_amount / 10000) }}<span class="kpi-unit">萬元</span></div>
        </div>
        {% endif %}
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
          <div class="chart-box" {% if selected_analysis_type == "exhibition" %}style="display:none;"{% endif %}>
            <h3 style="margin-top:0;color:#174e73;">研究論著學院前 5 名</h3>
            <div class="chart-note">依獎勵件數排序</div>
            <div class="chart-frame"><canvas id="researchCollegeChart"></canvas></div>
          </div>
          <div class="chart-box" {% if selected_analysis_type == "research" %}style="display:none;"{% endif %}>
            <h3 style="margin-top:0;color:#174e73;">展演成果學院前 5 名</h3>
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
              {% if selected_analysis_type != "exhibition" %}
              <th>研究論著獎勵件數</th>
              <th>研究論著核發金額</th>
              {% endif %}
              {% if selected_analysis_type != "research" %}
              <th>展演成果獎勵件數</th>
              <th>展演成果核發金額</th>
              {% endif %}
            </tr>
          </thead>
          <tbody>
            {% for r in combined_annual %}
            <tr>
              <td>{{ r.年度 }}</td>
              {% if selected_analysis_type != "exhibition" %}
              <td>{{ r.研究獎勵件數 }}</td>
              <td>{{ "{:,}".format(r.研究核發金額) }}</td>
              {% endif %}
              {% if selected_analysis_type != "research" %}
              <td>{{ r.展演獎勵件數 }}</td>
              <td>{{ "{:,}".format(r.展演核發金額) }}</td>
              {% endif %}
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
      {% if selected_analysis_type != "exhibition" %}
      {
        label: "研究論著",
        data: chartRows.map(r => r["研究獎勵件數"]),
        tension: 0.25,
        pointRadius: 5,
        pointHoverRadius: 7,
        borderWidth: 3
      },
      {% endif %}
      {% if selected_analysis_type != "research" %}
      {
        label: "展演成果",
        data: chartRows.map(r => r["展演獎勵件數"]),
        tension: 0.25,
        pointRadius: 5,
        pointHoverRadius: 7,
        borderWidth: 3
      }
      {% endif %}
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
      {% if selected_analysis_type != "exhibition" %}
      {
        label:"研究論著",
        data:chartRows.map(r => Number((r["研究核發金額"]/10000).toFixed(1)))
      },
      {% endif %}
      {% if selected_analysis_type != "research" %}
      {
        label:"展演成果",
        data:chartRows.map(r => Number((r["展演核發金額"]/10000).toFixed(1)))
      }
      {% endif %}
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
            question = request.form.get("question", "").strip()

            if question:
                nstc_context, nstc_sources = search_nstc_knowledge(question)
                source_text = "；".join(nstc_sources) if nstc_sources else "目前未檢索到相關國科會 PDF 頁面"

                response = client.responses.create(
                    model="gpt-5.4-mini",
                    instructions=f"""
你是「研發 AI 通」，協助實踐大學教師查詢研究行政資訊。

回答規則：
1. 必須優先依據下方「國科會正式 PDF 檢索內容」與「研發 AI 通既有知識庫」回答。
2. 國科會正式 PDF 若有明確規定，以 PDF 內容為主要依據。
3. 不得自行捏造申請日期、金額、資格、年限、表單名稱或行政程序。
4. 如果檢索內容不足以回答，請直接說「目前載入的資料不足以確認」，並建議查閱國科會最新公告或洽實踐大學研究發展處。
5. 若不同文件看起來有版本或時間差異，請提醒使用者確認最新版本，不要自行替使用者判定哪一版仍有效。
6. 使用繁體中文，回答清楚、簡潔、容易操作。
7. 不使用 Markdown 表格。
8. 回答最後加上兩行：
   參考文件：{source_text}
   提醒：實際申請與辦理仍請以國科會及實踐大學研究發展處最新公告為準。

【國科會正式 PDF 檢索內容】
{nstc_context if nstc_context else "本題目前沒有檢索到相關 PDF 內容。"}

【研發 AI 通既有知識庫】
{KNOWLEDGE}
""",
                    input=question
                )
                answer = response.output_text
                save_teacher_question(question, answer, nstc_sources)

        elif action == "screen":
            position = request.form.get("position")
            work_years_band = request.form.get("work_years_band")
            phd_years_band = request.form.get("phd_years_band")
            applied_before = request.form.get("applied_before")
            within_three = request.form.get("within_three")
            application_context = request.form.get("application_context")

            result = []

            # 1) 主持人基本資格：改以較客觀的職級／身分條件初篩
            pi_likely = position in {"assistant_or_above", "lecturer_3plus", "researcher"}

            if pi_likely:
                result.append("【主持人資格初篩】\n依您選擇的職級／身分，可能符合國科會專題研究計畫主持人的基本資格。")
            elif position == "other":
                result.append("【主持人資格初篩】\n目前無法由快篩確認主持人資格，建議由研發處依正式任用資格與研究成果進一步確認。")
            else:
                result.append("【主持人資格初篩】\n資料不足，尚無法判斷主持人資格。")

            # 2) 計畫類別：一般研究計畫 vs 新進人員研究計畫
            new_investigator_likely = (
                pi_likely
                and work_years_band in {"0_3", "3_5"}
                and phd_years_band in {"0_3", "3_5", "over_5", "no_phd"}
            )

            if not pi_likely:
                result.append("【計畫類別初步判斷】\n先確認計畫主持人資格後，才能進一步判斷一般研究計畫或新進人員研究計畫。")
            elif work_years_band in {"0_3", "3_5"}:
                result.append("【計畫類別初步判斷】\n您可能符合「新進人員研究計畫」的年資條件；同時也可依當年度公告評估一般研究計畫。")
            elif work_years_band == "over_5":
                result.append("【計畫類別初步判斷】\n依目前輸入的專任教學／研究年資，較可能以「一般研究計畫」方向評估；新進人員資格建議再依最新規定確認。")
            else:
                result.append("【計畫類別初步判斷】\n目前資料不足，無法判斷新進人員研究計畫資格。")

            # 3) 隨到隨審：不是第三種計畫類別，而是申請方式
            if pi_likely and applied_before == "never" and within_three == "yes":
                result.append("【申請方式初步判斷】\n您可能符合「隨到隨審」的其中一類情形：具主持人資格、從未申請國科會研究計畫，且起聘／取得博士／取得主持人資格在三年內。")
            elif applied_before in {"applied_not_funded", "funded"}:
                if application_context == "special":
                    result.append("【申請方式初步判斷】\n您曾申請過國科會計畫，因此不適用「從未申請」這一類隨到隨審；但您選擇有特殊情形，仍可能涉及其他隨到隨審規定，建議由研發處依最新要點逐項確認。")
                else:
                    result.append("【申請方式初步判斷】\n您曾申請過國科會計畫，因此不能以「從未申請」條件判斷隨到隨審；若有海外返國、借調歸建、育兒、身障等特殊情形，仍可再確認其他適用條款。")
            elif application_context == "special":
                result.append("【申請方式初步判斷】\n您選擇有特殊情形，可能涉及其他隨到隨審規定；建議由研發處依個案文件與最新要點確認。")
            elif within_three == "no":
                result.append("【申請方式初步判斷】\n依目前輸入條件，較不像「從未申請＋三年內」的隨到隨審情形，原則上可依年度申請期限規劃。")
            else:
                result.append("【申請方式初步判斷】\n目前資料不足，尚無法判斷是否適用隨到隨審。")

            # 4) 下一步：讓快篩結果更像行政分流，而不是單純 yes/no
            if application_context == "missed":
                next_step = "您已錯過年度一般申請期限，建議優先確認是否符合任何隨到隨審條件；若不符合，則準備下一年度申請。"
            elif application_context == "annual":
                next_step = "目前在年度申請期間，可依快篩結果準備適用的計畫類別，並以當年度公告期限送件。"
            elif application_context == "special":
                next_step = "建議將特殊情形的證明文件與時間點提供研發處，由承辦人進一步確認是否符合隨到隨審。"
            else:
                next_step = "建議再向「研發 AI 通」詢問個人情境，或洽研發處確認最新公告與申請期限。"

            result.append(f"【下一步建議】\n{next_step}")
            result.append("提醒：本功能為研發 AI 通初步快篩，不代表正式資格認定；實際申請仍以國科會最新公告、作業要點及實踐大學研發處審核為準。")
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
    selected_college = "all"
    selected_analysis_type = "auto"
    gmail_url = ""

    reminders = load_reminders()
    all_questions = list(reversed(load_questions()))
    question_keyword = (request.args.get("q_search") or "").strip()
    question_category = (request.args.get("q_category") or "全部").strip()

    filtered_questions = all_questions
    if question_keyword:
        kw = question_keyword.lower()
        filtered_questions = [
            q for q in filtered_questions
            if kw in (q.get("question") or "").lower()
            or kw in (q.get("answer") or "").lower()
        ]

    if question_category != "全部":
        filtered_questions = [
            q for q in filtered_questions
            if q.get("category", "其他") == question_category
        ]

    recent_questions = filtered_questions[:10]
    question_total = len(filtered_questions)

    if request.method == "POST":
        action = request.form.get("action")

        if action == "email_reply":
            teacher_email = request.form.get("teacher_email", "")
            if teacher_email.strip():
                nstc_context, nstc_sources = search_nstc_knowledge(teacher_email)
                source_text = "；".join(nstc_sources) if nstc_sources else "目前未檢索到相關國科會 PDF 頁面"

                response = client.responses.create(
                    model="gpt-5.4-mini",
                    instructions=f"""
你是實踐大學「研發 AI 通」教師來信回覆助手。
使用者是研發行政承辦人，會貼上教師詢問研究行政問題的 Email。

規則：
1. 使用繁體中文。
2. 開頭「老師您好：」
3. 語氣專業、親切、簡潔，先直接回答核心問題。
4. 優先依據國科會正式 PDF 檢索內容與研發 AI 通既有知識庫。
5. 不得捏造截止日期、金額、承辦人、電話、Email、表單名稱或程序。
6. 資料不足時明確說仍需進一步確認。
7. 若文件可能存在版本差異，提醒承辦人確認最新公告。
8. 不使用 Markdown。
9. 結尾：
如有其他問題，歡迎再與研發處聯繫，謝謝。
敬祝
順心

【國科會正式 PDF 檢索內容】
{nstc_context if nstc_context else "本題目前沒有檢索到相關 PDF 內容。"}

【研發 AI 通既有知識庫】
{KNOWLEDGE}

【本次檢索到的參考文件】
{source_text}
""",
                    input=teacher_email
                )
                email_result = response.output_text

        elif action == "add_plan_notice":
            plan_name = request.form.get("plan_name", "").strip()
            announcement_date = request.form.get("announcement_date", "").strip()
            deadline = request.form.get("deadline", "").strip()
            audience = request.form.get("audience", "全校教師").strip()
            announcement_recipients = request.form.get("announcement_recipients", "").strip()
            plan_url = request.form.get("plan_url", "").strip()

            reminder1_days = int(request.form.get("reminder1_days", 30))
            reminder2_days = int(request.form.get("reminder2_days", 14))
            reminder3_days = int(request.form.get("reminder3_days", 3))

            if plan_name and announcement_date and deadline and announcement_recipients:
                try:
                    ann_date = datetime.strptime(announcement_date, "%Y-%m-%d").date()
                    deadline_date = datetime.strptime(deadline, "%Y-%m-%d").date()

                    if deadline_date <= ann_date:
                        send_message = "校內截止日期必須晚於公告日期。"
                    elif not (reminder1_days > reminder2_days > reminder3_days > 0):
                        send_message = "三次提醒必須依序由早到晚，例如截止前 30 天、14 天、3 天。"
                    else:
                        r1_date = deadline_date - timedelta(days=reminder1_days)
                        r2_date = deadline_date - timedelta(days=reminder2_days)
                        r3_date = deadline_date - timedelta(days=reminder3_days)

                        # 先產生首次公告信
                        response = client.responses.create(
                            model="gpt-5.4-mini",
                            instructions="""
你是實踐大學「研發 AI 通」計畫公告助手。
請依承辦人輸入的資料，產生一封可直接寄給教師的「首次計畫公告 Email」。

規則：
1. 使用繁體中文。
2. 開頭「各位老師您好：」
3. 第一段直接說明研發處公告此計畫。
4. 明確列出：計畫名稱、適用對象、校內截止日期。
5. 若有計畫網址，請放入信中；沒有就不要捏造。
6. 提醒有意申請者及早準備。
7. 不得自行增加未提供的補助金額、資格條件、承辦人、電話或附件。
8. 不使用 Markdown。
9. 結尾：
如有相關問題，歡迎與研發處聯繫，謝謝。
敬祝
順心
""",
                            input=f"""
計畫名稱：{plan_name}
國科會公告日期：{announcement_date}
適用對象：{audience}
校內截止日期：{deadline}
計畫網址：{plan_url or "未提供"}
"""
                        )
                        announcement_body = response.output_text
                        announcement_subject = f"研發處公告：{plan_name}"

                        # 不由系統自動寄信；建立 Gmail 撰寫連結，
                        # 由行政人員人工確認內容後再按「寄出」。
                        gmail_url = build_gmail_compose_url(
                            announcement_recipients,
                            announcement_subject,
                            announcement_body
                        )

                        reminders.append({
                            "id": int(datetime.now().timestamp()),
                            "type": "plan_notice_v2",
                            "title": plan_name,
                            "announcement_date": announcement_date,
                            "announcement_recipients": announcement_recipients,
                            "announcement_sent": False,
                            "deadline": deadline,
                            "audience": audience,
                            "plan_url": plan_url,
                            "reminder1_days": reminder1_days,
                            "reminder2_days": reminder2_days,
                            "reminder3_days": reminder3_days,
                            "reminder1_date": r1_date.isoformat(),
                            "reminder2_date": r2_date.isoformat(),
                            "reminder3_date": r3_date.isoformat()
                        })
                        save_reminders(reminders)

                        send_success = True
                        send_message = (
                            "三次提醒已建立："
                            f"{r1_date.isoformat()}、{r2_date.isoformat()}、{r3_date.isoformat()}。"
                            "首次公告信也已產生，請按下方「開啟 Gmail 寄信」確認內容後寄出。"
                        )

                except Exception as e:
                    send_message = f"建立公告與提醒失敗：{e}"

        elif action == "generate_plan_notice":
            reminder_id = request.form.get("reminder_id")
            notice_type = request.form.get("notice_type", "reminder1")

            selected = next(
                (item for item in reminders if str(item.get("id")) == str(reminder_id)),
                None
            )

            if selected:
                deadline_date = datetime.strptime(selected["deadline"], "%Y-%m-%d").date()
                days_left = (deadline_date - date.today()).days
                reminder_recipients = selected.get("announcement_recipients", "")

                if notice_type == "reminder1":
                    send_date = selected.get("reminder1_date", "")
                    reminder_subject = f"研發處提醒：{selected['title']}｜第一次進度提醒"
                    purpose = "第一次提醒：距離校內截止尚有一段時間，提醒有意申請教師確認資格、文件與準備進度。"
                    label = "第一次提醒"
                elif notice_type == "reminder2":
                    send_date = selected.get("reminder2_date", "")
                    reminder_subject = f"研發處提醒：{selected['title']}｜第二次進度提醒"
                    purpose = "第二次提醒：提醒有意申請教師加速完成申請資料與校內程序。"
                    label = "第二次提醒"
                else:
                    send_date = selected.get("reminder3_date", "")
                    reminder_subject = f"研發處重要提醒：{selected['title']}｜即將截止"
                    purpose = "第三次提醒：校內截止日將近，提醒尚未完成者儘速辦理。"
                    label = "第三次提醒"

                response = client.responses.create(
                    model="gpt-5.4-mini",
                    instructions="""
你是實踐大學「研發 AI 通」計畫提醒助手。
請產生一封可寄給大學教師的正式提醒 Email。

規則：
1. 使用繁體中文。
2. 開頭「各位老師您好：」
3. 明確說明這是第幾次提醒。
4. 清楚列出計畫名稱與校內截止日期。
5. 若有計畫網址就放入信中；未提供不可捏造。
6. 第一次提醒著重確認準備進度；第二次提醒著重加速完成；第三次提醒強調即將截止。
7. 不得自行增加申請資格、補助金額、承辦人、電話、Email 或附件。
8. 不使用 Markdown。
9. 結尾：
如有相關問題，歡迎與研發處聯繫，謝謝。
敬祝
順心
""",
                    input=f"""
提醒階段：{label}
預定提醒日期：{send_date}
計畫名稱：{selected["title"]}
適用對象：{selected.get("audience", "全校教師")}
校內截止日期：{selected["deadline"]}
目前距離校內截止：{days_left} 天
計畫網址：{selected.get("plan_url", "") or "未提供"}
提醒目的：{purpose}
"""
                )
                reminder_email = response.output_text

        elif action == "open_gmail":
            email_body = request.form.get("email_body", "")
            email_subject = request.form.get("email_subject", "")
            recipients = request.form.get("recipients", "")
            gmail_url = build_gmail_compose_url(recipients, email_subject, email_body)

        elif action == "analyze_excel":
            f = request.files.get("performance_file")
            period_mode = request.form.get("period_mode", "all")
            specific_year = request.form.get("specific_year", "").strip()
            selected_analysis_type = request.form.get("analysis_type", "auto")
            selected_college = request.form.get("college_filter", "all")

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

                    research = filter_result_by_college(research, selected_college)
                    exhibition = filter_result_by_college(exhibition, selected_college)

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
                        summary_research = None if selected_analysis_type == "exhibition" else research
                        summary_exhibition = None if selected_analysis_type == "research" else exhibition
                        summary_data = build_exec_summary_data(summary_research, summary_exhibition)
                        scope_name = "全校" if selected_college == "all" else selected_college
                        type_name = {
                            "auto": "自動辨識",
                            "research": "研究論著",
                            "exhibition": "展演成果",
                            "all": "研究論著＋展演總覽"
                        }.get(selected_analysis_type, "自動辨識")
                        summary_data = f"【分析資料類型】{type_name}\n【分析範圍】{scope_name}\n" + summary_data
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
        president_summary=president_summary,
        selected_college=selected_college,
        selected_analysis_type=selected_analysis_type,
        gmail_url=gmail_url,
        recent_questions=recent_questions,
        question_keyword=question_keyword,
        question_category=question_category,
        question_total=question_total
    )


if __name__ == "__main__":
    app.run(debug=True)
