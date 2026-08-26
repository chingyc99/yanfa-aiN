from flask import Flask, request, render_template_string
from openai import OpenAI
from dotenv import load_dotenv
from datetime import date, datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import smtplib
import os
import json

# =========================================================
# 基本設定
# =========================================================

load_dotenv()

app = Flask(__name__)

client = OpenAI(
    api_key=os.getenv("OPENAI_API_KEY")
)

MAIL_USERNAME = os.getenv("MAIL_USERNAME")
MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")

REMINDER_FILE = "reminders.json"


# =========================================================
# 研發 AI 通｜目前知識庫
# =========================================================

KNOWLEDGE = """
【實踐大學研究發展處－一般型研究計畫／年底大批】

1. 依國家科學及技術委員會補助專題研究計畫作業要點辦理。

2. 申請資格：
須符合國科會補助專題研究計畫作業要點第三點規定。

3. 申請時間：
依國科會公告為準。
實踐大學研究發展處資料指出，
一般型年底大批受理期間約為每年11月至12月。

4. 作業流程：
計畫主持人於校內截止日前，
至國科會系統線上繳交申請案件。

之後由實踐大學研究發展處承辦人
於國科會系統線上彙送，
並造冊函送國科會。


【實踐大學研究發展處－隨到隨審】

申請機構新聘任人員或現職人員，
如符合國科會計畫主持人資格，
且從未申請過國科會研究計畫，

得於下列日期起三年內，
以隨到隨審方式提出：

1. 起聘之日
2. 獲博士學位之日
3. 符合計畫主持人資格之日

此類隨到隨審申請以1件為限。


【實踐大學研究發展處－新進人員研究計畫】

申請人須符合國科會計畫主持人資格，

且符合下列條件之一：

1. 於國內外擔任教學、研究專任職務在五年以內。

或

2. 獲博士學位後五年以內。

如果擔任教學、研究專任職務資歷合計
已超過五年，
則不視為新進人員。


【國科會－重要提醒】

新進人員研究計畫的「五年」條件，
是用來判斷是否屬於新進人員研究計畫類別。

並不是只要年資五年內，
就一定可以使用隨到隨審。

隨到隨審仍須另外符合相關資格條件。


【申請文件】

主要可能包括：

1. 計畫申請書
2. 計畫主持人及共同主持人個人資料表
3. 研究績效或成果相關資料
4. 視研究類型提供研究倫理相關文件


【研究倫理】

如果研究涉及人體研究、人體試驗、人體檢體、
人類胚胎、胚胎幹細胞、動物實驗、基因重組、
感染性生物材料，應依規定辦理相關審查。

國科會人文及社會科學研究發展處研究計畫，
若以個人或群體為研究對象，
使用介入、互動方式，
或使用可識別個人的資料，
應依規定辦理研究倫理審查相關程序。
"""


# =========================================================
# 提醒資料
# =========================================================

def load_reminders():

    if not os.path.exists(REMINDER_FILE):
        return []

    try:
        with open(
            REMINDER_FILE,
            "r",
            encoding="utf-8"
        ) as f:

            return json.load(f)

    except:
        return []


def save_reminders(reminders):

    with open(
        REMINDER_FILE,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            reminders,
            f,
            ensure_ascii=False,
            indent=2
        )


# =========================================================
# 寄送 Gmail
# =========================================================

def send_email(to_emails, subject, body):

    if not MAIL_USERNAME or not MAIL_PASSWORD:
        return False, "尚未設定寄件信箱或應用程式密碼。"

    try:

        recipients = [
            email.strip()
            for email in to_emails.split(",")
            if email.strip()
        ]

        if not recipients:
            return False, "請輸入收件人 Email。"

        message = MIMEMultipart()

        message["From"] = MAIL_USERNAME
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject

        message.attach(
            MIMEText(
                body,
                "plain",
                "utf-8"
            )
        )

        server = smtplib.SMTP(
            "smtp.gmail.com",
            587
        )

        server.starttls()

        server.login(
            MAIL_USERNAME,
            MAIL_PASSWORD
        )

        server.sendmail(
            MAIL_USERNAME,
            recipients,
            message.as_string()
        )

        server.quit()

        return True, "通知信已成功寄出。"

    except Exception as e:

        return False, f"寄送失敗：{str(e)}"


# =========================================================
# 網頁
# =========================================================

HTML = """
<!DOCTYPE html>
<html lang="zh-Hant">

<head>

<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">

<title>研發 AI 通</title>

<style>

* {
    box-sizing: border-box;
}

body {
    margin: 0;
    font-family: "Microsoft JhengHei", sans-serif;
    background: #f4f7fb;
    color: #263238;
}


/* 頂部 */

.hero {
    background:
    linear-gradient(
        120deg,
        #123c5d,
        #176d9d,
        #2492bc
    );

    color: white;
    padding: 44px 20px 58px;
}

.hero-inner {
    max-width: 1250px;
    margin: auto;
}

.brand {
    font-size: 42px;
    font-weight: 800;
}

.hero-title {
    margin-top: 8px;
    font-size: 21px;
}

.hero-desc {
    margin-top: 15px;
    max-width: 760px;
    line-height: 1.8;
    opacity: .9;
}


/* 主體 */

.container {
    max-width: 1250px;
    margin: -27px auto 40px;
    padding: 0 20px;
}

.overview {
    background: white;
    padding: 22px 26px;
    border-radius: 18px;
    box-shadow:
        0 8px 28px
        rgba(25, 65, 95, .10);

    margin-bottom: 25px;
}

.overview-title {
    color: #174f78;
    font-size: 20px;
    font-weight: 700;
}

.overview-text {
    margin-top: 6px;
    color: #6b7d88;
    line-height: 1.7;
}


/* 功能卡 */

.cards {
    display: grid;
    grid-template-columns:
        repeat(2, 1fr);
    gap: 24px;
}

.card {
    background: white;
    border-radius: 18px;
    padding: 27px;

    border: 1px solid #edf2f5;

    box-shadow:
        0 6px 22px
        rgba(23, 72, 105, .08);
}

.card-header {
    display: flex;
    gap: 14px;
    align-items: center;
}

.icon {
    width: 50px;
    height: 50px;
    background: #eaf5fb;
    border-radius: 15px;

    display: flex;
    align-items: center;
    justify-content: center;

    font-size: 25px;
}

.feature-no {
    color: #2b83ad;
    background: #edf8fd;
    padding: 4px 9px;
    border-radius: 999px;
    font-size: 12px;
    display: inline-block;
}

h2 {
    margin: 5px 0 0;
    color: #174e73;
    font-size: 22px;
}

.desc {
    margin: 16px 0 20px;
    color: #6c7d87;
    line-height: 1.7;
    font-size: 14px;
}


/* 表單 */

label {
    display: block;
    margin: 13px 0 6px;
    font-weight: 700;
    font-size: 14px;
}

textarea,
input,
select {
    width: 100%;
    border: 1px solid #ccd9df;
    border-radius: 10px;
    padding: 12px;
    font-family: inherit;
    font-size: 14px;
    outline: none;
    background: white;
}

textarea {
    height: 145px;
    resize: vertical;
}

textarea:focus,
input:focus,
select:focus {
    border-color: #2f88b4;
    box-shadow:
        0 0 0 3px
        rgba(47,136,180,.10);
}


/* 按鈕 */

.btn {
    border: none;
    border-radius: 10px;
    background: #1978aa;
    color: white;

    padding: 11px 19px;
    margin-top: 15px;

    cursor: pointer;
    font-family: inherit;
    font-size: 15px;
}

.btn:hover {
    background: #135f89;
}

.purple {
    background: #675bb7;
}

.green {
    background: #27845a;
}

.green:hover {
    background: #1f6c49;
}

.gray {
    background: #edf1f3;
    color: #53646d;
}


/* 結果 */

.result {
    margin-top: 20px;
    padding: 18px;

    border-radius: 12px;

    background: #f6fbfe;

    border-left:
        5px solid #2e86b5;

    white-space: pre-wrap;
    line-height: 1.85;
}

.yellow {
    background: #fffaf0;
    border-left-color: #e0a02b;
}

.purple-box {
    background: #f7f5ff;
    border-left-color: #6d62be;
}


/* 時程 */

.reminder-form {
    padding: 18px;
    border-radius: 13px;
    background: #f8fafc;
}

.reminder {
    margin-top: 14px;
    padding: 17px;

    border:
        1px solid #e0e8ed;

    border-radius: 13px;
}

.reminder-title {
    font-size: 16px;
    font-weight: 700;
}

.reminder-date {
    margin-top: 6px;
    color: #73828b;
    font-size: 13px;
}

.status {
    margin-top: 8px;
    font-weight: 700;
}

.status-ok {
    color: #24864e;
}

.status-warning {
    color: #d38300;
}

.status-danger {
    color: #c93636;
}

.actions {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-top: 11px;
}

.actions form {
    margin: 0;
}


/* AI 提醒信 */

.notice-panel {

    margin-top: 24px;
    padding: 21px;

    border-radius: 14px;

    background: #f6f5ff;

    border:
        1px solid #e1ddf6;
}

.notice-title {
    font-size: 18px;
    font-weight: 700;
    color: #5f55a7;
}

.notice-content {
    margin-top: 12px;

    padding: 17px;

    border-radius: 10px;

    background: white;

    border:
        1px solid #e5e2f0;

    white-space: pre-wrap;
    line-height: 1.85;
}


/* 寄信 */

.send-area {
    margin-top: 18px;

    padding: 17px;

    background: #f2faf6;

    border-radius: 11px;
}

.success {
    margin-top: 15px;
    padding: 13px;

    border-radius: 9px;

    background: #ecf9f1;
    color: #257548;
}

.error {
    margin-top: 15px;
    padding: 13px;

    border-radius: 9px;

    background: #fff0f0;
    color: #b43636;
}


/* 底部 */

.footer {
    margin-top: 30px;
    text-align: center;
    color: #7b8991;
    font-size: 13px;
    line-height: 1.8;
}


/* 手機 */

@media (max-width: 900px) {

    .cards {
        grid-template-columns: 1fr;
    }

    .brand {
        font-size: 34px;
    }

}

</style>

</head>


<body>


<div class="hero">

<div class="hero-inner">

<div class="brand">
研發 AI 通
</div>

<div class="hero-title">
智慧研發 2.0｜AI 驅動教師研究支持服務平台
</div>

<div class="hero-desc">
整合研究行政知識、申請資格判斷、
教師來信回覆、重要時程管理及主動通知，
提升研究行政服務效率。
</div>

</div>

</div>


<div class="container">


<div class="overview">

<div class="overview-title">
AI 研發行政工作台
</div>

<div class="overview-text">
從「老師提問」到「主動通知」，
協助研發行政人員快速完成日常工作。
</div>

</div>


<div class="cards">


<!-- =====================================================
功能1
===================================================== -->

<div class="card">

<div class="card-header">

<div class="icon">
💬
</div>

<div>

<div class="feature-no">
功能 01
</div>

<h2>
研發知識問答
</h2>

</div>

</div>


<div class="desc">
依研發處及國科會知識庫，
快速查詢研究行政問題。
</div>


<form method="post">

<input
type="hidden"
name="action"
value="qa"
>

<textarea
name="question"
placeholder="例如：我是新進教師，從未申請過國科會計畫，可以隨到隨審嗎？"
>{{ question }}</textarea>


<button
type="submit"
class="btn"
>
詢問研發 AI
</button>

</form>


{% if answer %}

<div class="result">
{{ answer }}
</div>

{% endif %}

</div>



<!-- =====================================================
功能2
===================================================== -->

<div class="card">

<div class="card-header">

<div class="icon">
✅
</div>

<div>

<div class="feature-no">
功能 02
</div>

<h2>
申請資格快篩
</h2>

</div>

</div>


<div class="desc">
初步判斷一般型、新進人員
及隨到隨審適用情形。
</div>


<form method="post">

<input
type="hidden"
name="action"
value="screen"
>


<label>
是否符合國科會主持人基本資格？
</label>

<select name="pi_qualified">

<option value="">
請選擇
</option>

<option value="yes">
是
</option>

<option value="no">
否／不確定
</option>

</select>


<label>
取得博士學位至今幾年？
</label>

<input
type="number"
name="phd_years"
min="0"
placeholder="例如：2"
>


<label>
教學／研究專任年資約幾年？
</label>

<input
type="number"
name="work_years"
min="0"
placeholder="例如：3"
>


<label>
是否曾申請過國科會研究計畫？
</label>

<select name="applied_before">

<option value="">
請選擇
</option>

<option value="no">
從未申請
</option>

<option value="yes">
曾申請
</option>

</select>


<label>
起聘／取得博士／取得主持人資格是否在三年內？
</label>

<select name="within_three">

<option value="">
請選擇
</option>

<option value="yes">
是
</option>

<option value="no">
否／不確定
</option>

</select>


<label>
是否涉及訪談、問卷或可識別個人資料？
</label>

<select name="human_research">

<option value="">
請選擇
</option>

<option value="yes">
是
</option>

<option value="no">
否
</option>

</select>


<button
type="submit"
class="btn"
>
開始快篩
</button>

</form>


{% if screen_result %}

<div class="result yellow">
{{ screen_result }}
</div>

{% endif %}

</div>



<!-- =====================================================
功能3
===================================================== -->

<div class="card">

<div class="card-header">

<div class="icon">
📧
</div>

<div>

<div class="feature-no">
功能 03
</div>

<h2>
教師來信回覆助手
</h2>

</div>

</div>


<div class="desc">
貼上老師的研究行政來信，
AI 自動產生可修改的回覆信。
</div>


<form method="post">

<input
type="hidden"
name="action"
value="email_reply"
>

<textarea
name="teacher_email"
placeholder="將老師寄來的 Email 貼在這裡……"
>{{ teacher_email }}</textarea>


<button
type="submit"
class="btn purple"
>
產生回覆信
</button>

</form>


{% if email_result %}

<div class="result purple-box">
{{ email_result }}
</div>

{% endif %}

</div>



<!-- =====================================================
功能4
===================================================== -->

<div class="card">

<div class="card-header">

<div class="icon">
🔔
</div>

<div>

<div class="feature-no">
功能 04
</div>

<h2>
智慧時程與通知中心
</h2>

</div>

</div>


<div class="desc">
管理重要截止日，
AI 可一鍵產生提醒信，
並由承辦人確認後寄出。
</div>


<div class="reminder-form">

<form method="post">

<input
type="hidden"
name="action"
value="add_reminder"
>


<label>
提醒事項
</label>

<input
type="text"
name="reminder_title"
placeholder="例如：國科會一般型計畫校內截止"
required
>


<label>
截止日期
</label>

<input
type="date"
name="deadline"
required
>


<label>
提前幾天提醒？
</label>

<select name="remind_days">

<option value="30">
提前 30 天
</option>

<option value="14">
提前 14 天
</option>

<option value="7" selected>
提前 7 天
</option>

<option value="3">
提前 3 天
</option>

<option value="1">
提前 1 天
</option>

</select>


<button
type="submit"
class="btn"
>
＋ 新增重要時程
</button>

</form>

</div>


{% for item in reminders %}

<div class="reminder">

<div class="reminder-title">
{{ item.title }}
</div>

<div class="reminder-date">
截止日期：{{ item.deadline }}
</div>


{% if item.days_left < 0 %}

<div class="status status-danger">
🔴 已逾期 {{ -item.days_left }} 天
</div>

{% elif item.days_left == 0 %}

<div class="status status-danger">
🔴 今天截止
</div>

{% elif item.days_left <= item.remind_days %}

<div class="status status-warning">
⚠️ 即將截止｜剩 {{ item.days_left }} 天
</div>

{% else %}

<div class="status status-ok">
🟢 尚有 {{ item.days_left }} 天
</div>

{% endif %}


<div class="actions">


<form method="post">

<input
type="hidden"
name="action"
value="generate_notice"
>

<input
type="hidden"
name="reminder_id"
value="{{ item.id }}"
>

<button
type="submit"
class="btn"
>
✨ 產生提醒信
</button>

</form>


<form method="post">

<input
type="hidden"
name="action"
value="delete_reminder"
>

<input
type="hidden"
name="reminder_id"
value="{{ item.id }}"
>

<button
type="submit"
class="btn gray"
>
刪除
</button>

</form>


</div>

</div>

{% endfor %}



{% if reminder_email %}

<div class="notice-panel">

<div class="notice-title">
✉️ AI 產生的教師提醒信
</div>


<div
id="noticeText"
class="notice-content"
>{{ reminder_email }}</div>


<button
onclick="copyNotice()"
class="btn purple"
>
📋 複製信件
</button>


<div class="send-area">

<form method="post">

<input
type="hidden"
name="action"
value="send_notice"
>

<input
type="hidden"
name="email_body"
value="{{ reminder_email }}"
>

<input
type="hidden"
name="email_subject"
value="{{ reminder_subject }}"
>


<label>
收件者 Email
</label>

<input
type="text"
name="recipients"
placeholder="例如：teacher@example.com"
required
>


<div style="
font-size:12px;
color:#71808a;
margin-top:6px;
">
多位收件者請用英文逗號分隔
</div>


<button
type="submit"
class="btn green"
onclick="return confirm('確定要寄出這封通知信嗎？');"
>
📨 寄出通知
</button>

</form>

</div>

</div>

{% endif %}



{% if send_message %}

{% if send_success %}

<div class="success">
✅ {{ send_message }}
</div>

{% else %}

<div class="error">
❌ {{ send_message }}
</div>

{% endif %}

{% endif %}


</div>


</div>


<div class="footer">

研發 AI 通目前為 PoC 展示版本。<br>
AI 回答、資格判斷與通知內容僅供行政協助，
正式辦理仍請以實踐大學研究發展處及國科會最新公告為準。

</div>


</div>


<script>

function copyNotice() {

    const text =
        document.getElementById(
            "noticeText"
        ).innerText;

    navigator.clipboard.writeText(text);

    alert("提醒信已複製");

}

</script>


</body>
</html>
"""


# =========================================================
# 首頁功能
# =========================================================

@app.route("/", methods=["GET", "POST"])
def home():

    answer = ""
    question = ""

    screen_result = ""

    email_result = ""
    teacher_email = ""

    reminder_email = ""
    reminder_subject = ""

    send_message = ""
    send_success = False

    reminders = load_reminders()


    if request.method == "POST":

        action = request.form.get("action")


        # =================================================
        # 1. 研發知識問答
        # =================================================

        if action == "qa":

            question = request.form.get(
                "question",
                ""
            )

            response = client.responses.create(

                model="gpt-5.4-mini",

                instructions=f"""
你是「研發 AI 通」。

你的工作是協助實踐大學教師與研究行政人員
查詢研究行政資訊。

請嚴格依據以下知識庫回答。

規則：

1. 優先使用實踐大學研究發展處資料。

2. 國科會一般規定可使用國科會資料。

3. 不得自行發明日期、金額、
資格或行政程序。

4. 如果知識庫沒有答案，
請明確說資料庫目前沒有足夠資訊。

5. 使用繁體中文。

6. 回答簡潔清楚。

7. 不使用 Markdown 符號。

8. 回答最後寫：

資料來源：研發 AI 通現有知識庫。
實際辦理仍請以實踐大學研究發展處
及國科會最新公告為準。


知識庫：

{KNOWLEDGE}
""",

                input=question
            )

            answer = response.output_text



        # =================================================
        # 2. 快篩
        # =================================================

        elif action == "screen":

            pi_qualified = request.form.get(
                "pi_qualified"
            )

            phd_years = request.form.get(
                "phd_years"
            )

            work_years = request.form.get(
                "work_years"
            )

            applied_before = request.form.get(
                "applied_before"
            )

            within_three = request.form.get(
                "within_three"
            )

            human_research = request.form.get(
                "human_research"
            )


            result = []


            if pi_qualified == "yes":

                result.append(
                    "一、您表示目前符合國科會計畫主持人基本資格。"
                )

            else:

                result.append(
                    "一、目前尚不能確認您符合國科會計畫主持人基本資格，建議先確認資格。"
                )


            try:

                phd = int(phd_years)
                work = int(work_years)

                if phd <= 5 or work <= 5:

                    result.append(
                        "二、依目前輸入條件，您可能符合新進人員研究計畫的五年條件之一。"
                    )

                else:

                    result.append(
                        "二、依目前輸入條件，可能較適合進一步評估一般研究計畫。"
                    )

            except:

                result.append(
                    "二、目前資料不足以判斷新進人員研究計畫類別。"
                )


            if (
                pi_qualified == "yes"
                and applied_before == "no"
                and within_three == "yes"
            ):

                result.append(
                    "三、依現有資料，您可能符合隨到隨審的基本條件。"
                )

            elif applied_before == "yes":

                result.append(
                    "三、您表示曾申請過國科會研究計畫，因此不能單純以「從未申請」資格適用此類隨到隨審。"
                )

            else:

                result.append(
                    "三、目前資料不足以確認隨到隨審資格。"
                )


            if human_research == "yes":

                result.append(
                    "四、研究涉及訪談、問卷或可識別個人資料，建議進一步確認研究倫理審查程序。"
                )


            result.append(
                "\n以上為研發 AI 通初步快篩結果，不代表正式資格認定。"
            )


            screen_result = "\n\n".join(
                result
            )



        # =================================================
        # 3. 教師來信回覆
        # =================================================

        elif action == "email_reply":

            teacher_email = request.form.get(
                "teacher_email",
                ""
            )


            if teacher_email.strip():

                response = client.responses.create(

                    model="gpt-5.4-mini",

                    instructions=f"""
你是「研發 AI 通」教師來信回覆助手。

使用者是大學研發行政承辦人。

請根據下方知識庫，
將老師的問題整理成一封
承辦人可以直接修改後寄出的Email。

規則：

1. 使用繁體中文。

2. 開頭：
老師您好：

3. 語氣專業、親切、簡潔。

4. 直接回答老師問題。

5. 不可自行增加知識庫沒有的
日期、金額、承辦人姓名或行政程序。

6. 資料不足時明確表示需要進一步確認。

7. 不使用Markdown。

8. 結尾：

如有其他問題，歡迎再與研發處聯繫，謝謝。

敬祝
順心


知識庫：

{KNOWLEDGE}
""",

                    input=teacher_email
                )

                email_result = response.output_text



        # =================================================
        # 4A. 新增時程
        # =================================================

        elif action == "add_reminder":

            title = request.form.get(
                "reminder_title",
                ""
            )

            deadline = request.form.get(
                "deadline",
                ""
            )

            remind_days = int(
                request.form.get(
                    "remind_days",
                    7
                )
            )


            if title and deadline:

                reminders.append({

                    "id":
                        int(
                            datetime.now().timestamp()
                        ),

                    "title":
                        title,

                    "deadline":
                        deadline,

                    "remind_days":
                        remind_days

                })

                save_reminders(reminders)



        # =================================================
        # 4B. 刪除時程
        # =================================================

        elif action == "delete_reminder":

            reminder_id = request.form.get(
                "reminder_id"
            )


            reminders = [

                item
                for item in reminders

                if str(item["id"])
                != str(reminder_id)

            ]


            save_reminders(reminders)



        # =================================================
        # 4C. 產生提醒信
        # =================================================

        elif action == "generate_notice":

            reminder_id = request.form.get(
                "reminder_id"
            )

            selected = None


            for item in reminders:

                if (
                    str(item["id"])
                    == str(reminder_id)
                ):

                    selected = item
                    break


            if selected:

                deadline_date = (
                    datetime.strptime(
                        selected["deadline"],
                        "%Y-%m-%d"
                    ).date()
                )

                days_left = (
                    deadline_date
                    - date.today()
                ).days


                reminder_subject = (
                    f"研發處提醒：{selected['title']}"
                )


                response = client.responses.create(

                    model="gpt-5.4-mini",

                    instructions="""
你是「研發 AI 通」行政通知信助手。

使用者是大學研究發展處承辦人。

根據提供的提醒事項、
截止日期與剩餘天數，
產生一封寄給教師的提醒信。

規則：

1. 使用繁體中文。

2. 開頭：
各位老師您好：

3. 明確寫出提醒事項與截止日期。

4. 若接近截止，
提醒尚未完成者儘速辦理。

5. 不自行增加不存在的
規定、附件、承辦人姓名、
電話或Email。

6. 不使用Markdown。

7. 結尾：

如有相關問題，歡迎與研發處聯繫，謝謝。

敬祝
順心
""",

                    input=f"""
提醒事項：
{selected["title"]}

截止日期：
{selected["deadline"]}

距離截止日：
{days_left} 天
"""
                )


                reminder_email = (
                    response.output_text
                )



        # =================================================
        # 4D. 真正寄送通知
        # =================================================

        elif action == "send_notice":

            recipients = request.form.get(
                "recipients",
                ""
            )

            body = request.form.get(
                "email_body",
                ""
            )

            subject = request.form.get(
                "email_subject",
                "研發處研究行政提醒"
            )


            send_success, send_message = (
                send_email(
                    recipients,
                    subject,
                    body
                )
            )


            # 寄完仍把信件顯示在畫面
            reminder_email = body
            reminder_subject = subject



    # =====================================================
    # 計算剩餘天數
    # =====================================================

    reminder_view = []

    today = date.today()


    for item in reminders:

        try:

            deadline_date = (
                datetime.strptime(
                    item["deadline"],
                    "%Y-%m-%d"
                ).date()
            )

            days_left = (
                deadline_date
                - today
            ).days


            reminder_view.append({

                "id":
                    item["id"],

                "title":
                    item["title"],

                "deadline":
                    item["deadline"],

                "remind_days":
                    item["remind_days"],

                "days_left":
                    days_left

            })

        except:
            pass


    reminder_view.sort(
        key=lambda x:
        x["deadline"]
    )


    return render_template_string(

        HTML,

        answer=answer,
        question=question,

        screen_result=screen_result,

        email_result=email_result,
        teacher_email=teacher_email,

        reminders=reminder_view,

        reminder_email=reminder_email,
        reminder_subject=reminder_subject,

        send_message=send_message,
        send_success=send_success

    )


# =========================================================
# 啟動
# =========================================================

if __name__ == "__main__":

    app.run(
        debug=True
    )