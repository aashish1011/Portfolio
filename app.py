import os
import json
import smtplib
import re
import secrets
import hmac
from io import BytesIO
from urllib.request import urlopen
from html import escape
from email.utils import parseaddr
from email.message import EmailMessage
from flask import Flask, Response, jsonify, redirect, render_template, request, session
from dotenv import load_dotenv
from werkzeug.utils import secure_filename
from pypdf import PdfReader

try:
    from vercel.blob import sync as blob
except ImportError:  # The Blob SDK is only required when cloud storage is configured.
    blob = None

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY") or secrets.token_hex(32)
# Vercel Functions accept request bodies up to 4.5 MB. Leave room for the
# multipart form wrapper so oversized uploads fail cleanly.
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 * 1024 + 256 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
RECIPIENT = "thakuraashik27@gmail.com"

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONTENT_FILE = os.path.join(BASE_DIR, "content.json")
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
CONTENT_BLOB_PATH = "portfolio/content.json"
BLOB_CONFIGURED = bool(
    os.getenv("BLOB_READ_WRITE_TOKEN")
    or os.getenv("VERCEL_BLOB_READ_WRITE_TOKEN")
    or (os.getenv("VERCEL_OIDC_TOKEN") and os.getenv("BLOB_STORE_ID"))
)
IS_VERCEL = bool(os.getenv("VERCEL"))
BLOB_ERRORS = (blob.BlobError,) if blob is not None else ()
STORAGE_ERRORS = (RuntimeError, OSError, json.JSONDecodeError) + BLOB_ERRORS

DEFAULT_CONTENT = {
    "skills": [],
    "projects": [],
    "resume_image": "",
}

def get_local_content():
    try:
        with open(CONTENT_FILE, "r", encoding="utf-8") as file:
            content = json.load(file)
            content.setdefault("resume_image", "")
            return content
    except (json.JSONDecodeError, OSError):
        return DEFAULT_CONTENT.copy()

def get_content():
    if BLOB_CONFIGURED and blob is not None:
        try:
            stored = blob.get_blob(CONTENT_BLOB_PATH, access="public")
            content = json.loads(stored.body.decode("utf-8"))
            content.setdefault("resume_image", "")
            return content
        except blob.BlobNotFoundError:
            # The committed file seeds a newly connected Blob store.
            return get_local_content()
        except BLOB_ERRORS:
            app.logger.warning("Could not read portfolio content from Blob", exc_info=True)
            return get_local_content()
    return get_local_content()

def save_content(content):
    payload = json.dumps(content, indent=2, ensure_ascii=False).encode("utf-8")
    if BLOB_CONFIGURED and blob is not None:
        blob.put_blob(
            CONTENT_BLOB_PATH,
            payload,
            access="public",
            content_type="application/json; charset=utf-8",
            allow_overwrite=True,
            cache_control_max_age=60,
        )
        return
    if IS_VERCEL:
        raise RuntimeError("Persistent storage is not configured. Connect a public Vercel Blob store.")
    temporary_file = f"{CONTENT_FILE}.tmp"
    with open(temporary_file, "w", encoding="utf-8") as file:
        json.dump(content, file, indent=2, ensure_ascii=False)
    os.replace(temporary_file, CONTENT_FILE)

def storage_error(error):
    app.logger.error("Portfolio storage operation failed", exc_info=error)
    return (
        "Portfolio storage is unavailable. Verify that a public Vercel Blob "
        "store is connected to this project, then redeploy.",
        503,
    )

def get_active_resume_pdf():
    # The chatbot must use the same resume shown on /resume, including the latest Vercel Blob upload.
    resume_url = get_content().get("resume_image", "")
    if not resume_url:
        raise FileNotFoundError("Upload a resume in the portfolio resume section before using chat.")
    if resume_url.startswith(("https://", "http://")):
        with urlopen(resume_url, timeout=15) as response:
            pdf_bytes = response.read(12 * 1024 * 1024 + 1)
        if len(pdf_bytes) > 12 * 1024 * 1024:
            raise ValueError("The active resume PDF is too large to process.")
        return pdf_bytes

    if resume_url.startswith("/static/"):
        resume_path = os.path.join(BASE_DIR, resume_url.lstrip("/"))
    else:
        # Local uploads are resolved from the same resume setting used by the public resume page.
        resume_path = os.path.join(BASE_DIR, resume_url)
    resume_path = os.path.abspath(resume_path)
    if os.path.commonpath((BASE_DIR, resume_path)) != BASE_DIR:
        raise ValueError("The configured resume path is invalid.")
    with open(resume_path, "rb") as resume_file:
        return resume_file.read(12 * 1024 * 1024 + 1)

def extract_resume_text(pdf_bytes):
    # Keep chatbot.py unchanged by adapting the active resume bytes to its existing text parsing flow here.
    reader = PdfReader(BytesIO(pdf_bytes))
    resume_text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
    # Do not ask the resume parser to summarize an image-only PDF as if its contents were empty.
    if not resume_text:
        raise ValueError("The configured resume PDF has no extractable text. Upload a searchable or OCR-processed PDF.")
    return resume_text

def with_chat_widget(page):
    # Render the same assistant on every public portfolio page.
    return page.replace("</body>", render_template("chatbot.html") + "</body>")

@app.get("/")
def home():
    session["contact_csrf"] = secrets.token_urlsafe(32)
    content = get_content()
    page = render_template("index.html", content=content)
    skill_strip = "".join(f'<span>{escape(item.get("title", "Capability"))}</span><span class="dot">✳</span>' for item in content.get("skills", []))
    if skill_strip:
        page = re.sub(r'<div class="strip-inner">.*?</div>', f'<div class="strip-inner">{skill_strip}{skill_strip}</div>', page, count=1, flags=re.S)
    page = page.replace('href="mailto:thakuraashik27@gmail.com">✉ Gmail', 'href="https://mail.google.com/mail/?view=cm&fs=1&to=thakuraashik27@gmail.com" target="_blank" rel="noreferrer">✉ Gmail')
    assistant = '<style>.ai-hello{position:fixed;right:24px;bottom:24px;z-index:18;display:flex;align-items:center;gap:11px;background:#101114;color:#fff;border:1px solid #34363d;padding:10px 14px 10px 10px;font:11px "DM Mono",monospace;box-shadow:0 14px 35px #10111433;animation:aiIn .4s ease,aiOut .5s ease 4.5s forwards}.ai-robot{width:28px;height:24px;border:2px solid #d7ff5f;border-radius:8px;position:relative}.ai-robot:before{content:"••";position:absolute;left:6px;top:-3px;color:#d7ff5f;font-size:17px;letter-spacing:3px}.ai-robot:after{content:"";position:absolute;width:5px;height:5px;background:#d7ff5f;border-radius:50%;top:-7px;left:10px}.ai-hello span{color:#a8a9b0}@keyframes aiIn{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}@keyframes aiOut{to{opacity:0;transform:translateY(8px);visibility:hidden}}@media(max-width:600px){.ai-hello{right:16px;bottom:16px}}</style><div class="ai-hello"><i class="ai-robot"></i><span>Namaste! I’m Koda, Aashish’s AI assistant. Feel free to ask me anything about him.</span></div>'
    walker = '<style>.walkbot{position:fixed;left:0;bottom:24px;z-index:19;width:74px;height:112px;animation:walkAcross 8s linear forwards;pointer-events:none}.walkbot .antenna{position:absolute;left:35px;top:0;width:2px;height:10px;background:#101114}.walkbot .antenna:after{content:"";position:absolute;top:-4px;left:-3px;width:8px;height:8px;border-radius:50%;background:#d7ff5f}.walkbot .head{position:absolute;top:10px;left:16px;width:44px;height:34px;border:3px solid #101114;border-radius:10px;background:#d7ff5f}.walkbot .head:before{content:"••";position:absolute;left:9px;top:1px;font:bold 20px Arial;letter-spacing:7px;color:#101114}.walkbot .body{position:absolute;top:48px;left:20px;width:36px;height:36px;border:3px solid #101114;border-radius:8px;background:#fff}.walkbot .arm{position:absolute;top:52px;width:8px;height:27px;border:3px solid #101114;border-radius:8px;background:#d7ff5f;transform-origin:top center}.walkbot .arm.left{left:10px}.walkbot .arm.right{right:10px;animation:wave .75s ease-in-out .9s 2 alternate}.walkbot .leg{position:absolute;top:82px;width:10px;height:27px;border:3px solid #101114;border-radius:8px;background:#d7ff5f;transform-origin:top center}.walkbot .leg.left{left:23px;animation:step .4s ease-in-out infinite alternate}.walkbot .leg.right{left:43px;animation:step .4s ease-in-out .2s infinite alternate}@keyframes walkAcross{0%{transform:translateX(-100px)}12%{transform:translateX(8vw)}72%{transform:translateX(68vw)}100%{transform:translateX(115vw);opacity:0}}@keyframes step{to{transform:rotate(18deg) translateY(2px)}}@keyframes wave{to{transform:rotate(-35deg)}}@media(max-width:600px){.walkbot{bottom:16px;transform:scale(.82);transform-origin:bottom left}}</style><div class="walkbot" aria-hidden="true"><i class="antenna"></i><i class="head"></i><i class="body"></i><i class="arm left"></i><i class="arm right"></i><i class="leg left"></i><i class="leg right"></i></div>'
    walker = walker.replace("<style>", "<style>.ai-hello{display:none!important}")
    walker += '<style>.walkbot{animation:walkAcross 8s cubic-bezier(.32,.02,.25,1) forwards}.walkbot .head,.walkbot .body{animation:bodyBob .38s ease-in-out infinite alternate}.walkbot .arm.left{animation:armSwing .38s ease-in-out infinite alternate}.walkbot .arm.right{animation:helloWave .7s ease-in-out 1s 2 alternate,byeWave .7s ease-in-out 5.9s 2 alternate}.walkbot .leg.left{animation:humanStep .38s ease-in-out infinite alternate}.walkbot .leg.right{animation:humanStep .38s ease-in-out .19s infinite alternate}@keyframes bodyBob{to{transform:translateY(3px)}}@keyframes humanStep{to{transform:rotate(22deg) translateY(2px)}}@keyframes armSwing{to{transform:rotate(18deg)}}@keyframes helloWave{to{transform:rotate(-38deg)}}@keyframes byeWave{to{transform:rotate(-48deg)}}.walkbot:after{content:"HELLO";position:absolute;left:48px;top:12px;color:#686b72;font:9px "DM Mono";opacity:0;animation:helloText .9s ease .7s 2 alternate,byeText .8s ease 5.65s 2 alternate}@keyframes helloText{to{opacity:1;transform:translateY(-4px)}}@keyframes byeText{to{content:"BYE";opacity:1;transform:translateY(-4px)}}</style>'
    walker += '<style>.walkbot:after{display:none!important}</style>'
    walker += '<style>.walkbot{left:auto;right:18px;top:78px;bottom:auto;width:58px;height:88px;transform:scale(.72);transform-origin:top right;animation:robotFloat 2.4s ease-in-out infinite!important;filter:drop-shadow(0 8px 8px #10111422)}.walkbot .head{left:10px}.walkbot .body{left:14px}.walkbot .arm.left{left:4px}.walkbot .arm.right{right:4px}.walkbot .leg.left{left:17px}.walkbot .leg.right{left:37px}@keyframes robotFloat{0%,100%{transform:scale(.72) translateY(0)}50%{transform:scale(.72) translateY(5px)}}@media(max-width:600px){.walkbot{top:84px;right:12px;transform:scale(.62);animation:robotFloatMobile 2.4s ease-in-out infinite!important;z-index:30}}@keyframes robotFloatMobile{0%,100%{transform:scale(.62) translateY(0)}50%{transform:scale(.62) translateY(4px)}}</style>'
    page = page.replace("<body>", "<body>" + assistant + walker)
    page = page.replace("01 / About me", "").replace("02 / Capabilities", "").replace("03 / Selected work", "").replace("04 / Say hello", "")
    page = page.replace('<div class="scroll">SCROLL TO EXPLORE ↓</div>', '')
    page = page.replace("Let’s make<br><em>something good.</em>", "Let’s connect.")
    page = page.replace('<a href="#">◉ GitHub</a>', '<a href="https://github.com/aashish-110" target="_blank" rel="noreferrer">◉ GitHub</a>')
    page = page.replace('<a href="#">in LinkedIn</a>', '<a href="https://www.linkedin.com/in/aashish-kumar-thakur-749039323/" target="_blank" rel="noreferrer">in LinkedIn</a>')
    page = page.replace('<a href="tel:9824577500">☎ +977 9824577500</a>', '<a href="https://wa.me/9779824577500" target="_blank" rel="noreferrer">◉ WhatsApp</a><a href="tel:9824577500">☎ +977 9824577500</a>')
    if request.args.get("sent") == "1":
        toast = '<style>.mail-toast{position:fixed;right:24px;bottom:24px;z-index:20;background:#101114;color:#fff;border-left:4px solid #d7ff5f;padding:16px 20px;box-shadow:0 14px 35px #10111433;font:13px Manrope,sans-serif;animation:toastIn .35s ease,toastOut .45s ease 4.2s forwards}.mail-toast strong{display:block;margin-bottom:3px}.mail-toast span{color:#a8a9b0;font-size:12px}@keyframes toastIn{from{opacity:0;transform:translateY(12px)}to{opacity:1;transform:none}}@keyframes toastOut{to{opacity:0;transform:translateY(8px);visibility:hidden}}@media(max-width:600px){.mail-toast{right:16px;bottom:16px;left:16px}}</style><div class="mail-toast"><strong>Message sent successfully.</strong><span>Thanks for reaching out — I’ll get back to you soon.</span></div>'
        page = page.replace("<body>", "<body>" + toast)
    page = page.replace('<form class="contact-form" action="/contact" method="post">', '<form class="contact-form" action="/contact" method="post"><input type="hidden" name="csrf_token" value="' + session["contact_csrf"] + '">')
    page = page.replace("Curious<br><em>by nature.</em><br>Built to solve.", "Building with<br><em>data &amp; purpose.</em>")
    page = page.replace("I’m Aashish Kumar Thakur — a data-minded developer blending analytical thinking with thoughtful digital experiences.", "I’m Aashish Kumar Thakur, a BSc. AI student focused on data analysis, Python, SQL, and web development — currently open to internships, collaborations, and entry-level opportunities.")
    page = page.replace("Have a question,<br>idea, or opportunity?<br><em>Drop me a line.</em>", "Looking for a<br>motivated AI Engineer?<br><em>Let’s work together.</em>")
    page = page.replace("Made with curiosity &amp; care", "Open to internships · collaborations · opportunities")
    page = page.replace("</body>", "<style>.robot-greeting{position:fixed;top:88px;right:82px;z-index:29;background:#101114;color:#fff;border:1px solid #34363d;border-radius:999px;padding:9px 13px;font:11px 'DM Mono',monospace;box-shadow:0 8px 20px #10111422}.robot-greeting:after{content:'';position:absolute;right:-6px;top:13px;width:10px;height:10px;background:#101114;border-top:1px solid #34363d;border-right:1px solid #34363d;transform:rotate(45deg)}@media(max-width:600px){.robot-greeting{top:86px;right:62px;font-size:9px;padding:8px 10px}}</style><div class='robot-greeting' id='robot-greeting'>Namaste</div><script>(function(){const hour=new Date().getHours();const greeting=hour<12?'Namaste, good morning':hour<17?'Namaste, good afternoon':hour<21?'Namaste, good evening':'Namaste, good night';const el=document.getElementById('robot-greeting');if(el)el.textContent=greeting;})();</script></body>")
    page = page.replace("</body>", "<style>.hero{overflow:visible}.hero .actions{position:relative;z-index:2}.hero .scroll{left:0;bottom:28px;z-index:1}@media(max-width:800px){.hero .scroll{display:block!important;position:static!important;writing-mode:horizontal-tb!important;margin-top:28px;font:10px 'DM Mono';color:#686b72}.hero .actions{flex-wrap:wrap;gap:10px;transform:translateX(-8px)}.hero .actions .btn{white-space:nowrap}}</style></body>")
    top = '<div class="top"><div class="wrap"><span>AVAILABLE FOR OPPORTUNITIES</span><div><a href="https://github.com/aashish-110" target="_blank" rel="noreferrer">GitHub ↗</a><a href="https://www.linkedin.com/in/aashish-kumar-thakur-749039323/" target="_blank" rel="noreferrer">LinkedIn ↗</a></div></div></div>'
    page = re.sub(r'<div class="top">.*?</div></div></div><header', top + '<header', page, count=1, flags=re.S)
    contact_links = '<div class="contact-links"><a href="mailto:thakuraashik27@gmail.com">Email ↗</a><a href="https://wa.me/9779824577500" target="_blank" rel="noreferrer">WhatsApp ↗</a><a href="tel:9824577500">Call ↗</a></div>'
    page = page.replace('<form class="contact-form"', contact_links + '<form class="contact-form"', 1)
    # Keep the assistant available throughout the public portfolio, including the resume page.
    return with_chat_widget(page)

@app.get("/resume")
def resume():
    return with_chat_widget(render_template("resume.html", resume_image=get_content().get("resume_image")))

@app.post("/chat")
def portfolio_chat():
    # Pass the full active resume into the existing answer flow so intermediate parsing cannot drop facts.
    data = request.get_json(silent=True) or {}
    question = data.get("question", "")
    if not isinstance(question, str) or not question.strip():
        return jsonify({"error": "Please enter a question."}), 400
    if not os.getenv("GROQ_API_KEY"):
        return jsonify({"error": "The assistant is temporarily unavailable."}), 503

    try:
        import chatbot

        resume_text = extract_resume_text(get_active_resume_pdf())

        def stream_answer():
            try:
                yield from chatbot.ask_candidate_stream(question.strip(), resume_text)
            except Exception:
                app.logger.exception("Portfolio chatbot stream failed")
                yield "I could not answer that right now. Please try again shortly."

        response = Response(stream_answer(), mimetype="text/plain; charset=utf-8")
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Accel-Buffering"] = "no"
        return response
    except FileNotFoundError:
        # Tell visitors how to restore chat when no resume is configured in the resume section yet.
        return jsonify({"error": "Please upload a resume in the portfolio admin before chatting."}), 503
    except ValueError as error:
        # Surface the specific PDF text-layer problem instead of returning an empty-resume answer.
        return jsonify({"error": str(error)}), 503
    except Exception:
        app.logger.exception("Portfolio chatbot request failed")
        return jsonify({"error": "I could not answer that right now. Please try again shortly."}), 503

@app.get("/project/<int:index>")
def project_detail(index):
    projects = get_content().get("projects", [])
    if index < 0 or index >= len(projects):
        return redirect("/#projects")
    return with_chat_widget(render_template("project.html", project=projects[index]))

# @app.route("/admin", methods=["GET", "POST"])
# def admin():
#     if request.method == "POST":
#         if ADMIN_USERNAME and ADMIN_PASSWORD and hmac.compare_digest(request.form.get("username", ""), ADMIN_USERNAME) and hmac.compare_digest(request.form.get("password", ""), ADMIN_PASSWORD):
#             session["admin"] = True
#             return redirect("/admin")
#         return render_template("admin.html", error="Invalid admin credentials.")
#     if not session.get("admin"):
#         return render_template("admin.html", login=True)
#     return render_template("admin.html", login=False, content=get_content())


@app.route("/admin", methods=["GET", "POST"])
def admin():
    if request.method == "POST":
        username_input = request.form.get("username", "")
        password_input = request.form.get("password", "")
        
        # Safely verify variables exist before checking HMAC
        if ADMIN_USERNAME and ADMIN_PASSWORD:
            if hmac.compare_digest(username_input, ADMIN_USERNAME) and hmac.compare_digest(password_input, ADMIN_PASSWORD):
                session["admin"] = True
                return redirect("/admin")
                
        return render_template("admin.html", error="Invalid admin credentials.")
        
    if not session.get("admin"):
        return render_template("admin.html", login=True)
    return render_template("admin.html", login=False, content=get_content())

@app.post("/admin/content/<section>/add")
def add_content(section):
    if not session.get("admin") or section not in ("skills", "projects"):
        return redirect("/admin")
    try:
        content = get_content()
        item = {"title": request.form.get("title", "").strip(), "description": request.form.get("description", "").strip(), "image": request.form.get("image", "").strip()}
        if section == "projects":
            item["label"] = request.form.get("label", "PROJECT · NEW").strip()
            item["link"] = request.form.get("link", "").strip()
            for field in ("summary", "github", "tech", "problem", "role", "learned", "screenshot", "screenshots"):
                item[field] = request.form.get(field, "").strip()
        else:
            item["category"] = request.form.get("category", "").strip()
        if item["title"]:
            content[section].append(item)
        save_content(content)
    except STORAGE_ERRORS as error:
        return storage_error(error)
    return redirect("/admin")

@app.post("/admin/content/<section>/<int:index>/delete")
def delete_content(section, index):
    if not session.get("admin") or section not in ("skills", "projects"):
        return redirect("/admin")
    try:
        content = get_content()
        if 0 <= index < len(content[section]):
            content[section].pop(index)
        save_content(content)
    except STORAGE_ERRORS as error:
        return storage_error(error)
    return redirect("/admin")

@app.post("/admin/content/<section>/<int:index>/edit")
def edit_content(section, index):
    if not session.get("admin") or section not in ("skills", "projects"):
        return redirect("/admin")
    try:
        content = get_content()
        if 0 <= index < len(content[section]):
            item = content[section][index]
            item["title"] = request.form.get("title", item.get("title", "")).strip()
            item["description"] = request.form.get("description", item.get("description", "")).strip()
            item["image"] = request.form.get("image", item.get("image", "")).strip()
            if section == "projects": item["label"] = request.form.get("label", item.get("label", "")).strip()
            if section == "projects": item["link"] = request.form.get("link", item.get("link", "")).strip()
            if section == "projects":
                for field in ("summary", "github", "tech", "problem", "role", "learned", "screenshot", "screenshots"):
                    item[field] = request.form.get(field, item.get(field, "")).strip()
            else:
                item["category"] = request.form.get("category", item.get("category", "")).strip()
            save_content(content)
    except STORAGE_ERRORS as error:
        return storage_error(error)
    return redirect("/admin")

@app.post("/admin/resume-upload")
def resume_upload():
    if not session.get("admin"):
        return redirect("/admin")
    file = request.files.get("resume_image")
    if not file or not file.filename:
        return redirect("/admin")
    filename = secure_filename(file.filename)
    if not filename or not filename.lower().endswith(".pdf"):
        return "Only PDF files are allowed.", 400
    if file.stream.read(5) != b"%PDF-":
        return "The uploaded file is not a valid PDF.", 400
    file.stream.seek(0)

    try:
        content = get_content()
        old_resume = content.get("resume_image", "")
        if BLOB_CONFIGURED and blob is not None:
            file.stream.seek(0, os.SEEK_END)
            file_size = file.stream.tell()
            file.stream.seek(0)
            uploaded = blob.put_blob(
                f"portfolio/resume/{filename}",
                file.stream,
                access="public",
                content_length=file_size,
                content_type="application/pdf",
                add_random_suffix=True,
            )
            content["resume_image"] = uploaded.url
            save_content(content)
            if old_resume and "blob.vercel-storage.com" in old_resume:
                try:
                    blob.delete_blob(old_resume)
                except blob.BlobError:
                    # The new resume is already live; stale-file cleanup can be retried later.
                    app.logger.warning("Could not delete the previous resume blob", exc_info=True)
        elif IS_VERCEL:
            raise RuntimeError("A Vercel Blob store is not connected")
        else:
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            for old_file in os.listdir(UPLOAD_DIR):
                if old_file.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".webp")):
                    os.remove(os.path.join(UPLOAD_DIR, old_file))
            file.save(os.path.join(UPLOAD_DIR, filename))
            content["resume_image"] = f"/static/uploads/{filename}"
            save_content(content)
    except STORAGE_ERRORS as error:
        return storage_error(error)
    return redirect("/resume")

@app.get("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect("/admin")

@app.post("/contact")
def contact():
    csrf = request.form.get("csrf_token", "")
    if not csrf or not hmac.compare_digest(csrf, session.get("contact_csrf", "")):
        return "Invalid form session. Please refresh the page and try again.", 400
    name = request.form.get("name", "").strip()
    sender = request.form.get("email", "").strip()
    subject = request.form.get("subject", "Portfolio contact").strip()
    message = request.form.get("message", "").strip()
    parsed_name, parsed_email = parseaddr(sender)
    if not name or not sender or not message or parsed_email != sender or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", sender) or any("\n" in value or "\r" in value for value in (name, sender, subject)):
        return "Please complete the required fields.", 400
    if len(name) > 120 or len(subject) > 180 or len(message) > 8000:
        return "Your message is too long.", 400
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    if not smtp_username or not smtp_password:
        return "Email service is not configured.", 503

    email = EmailMessage()
    email["From"] = smtp_username
    email["To"] = RECIPIENT
    email["Reply-To"] = sender
    email["Subject"] = f"Portfolio enquiry: {subject}"
    email.set_content(f"Name: {name}\nEmail: {sender}\n\n{message}")

    with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"), int(os.getenv("SMTP_PORT", "465"))) as smtp:
        smtp.login(smtp_username, smtp_password)
        smtp.send_message(email)
    session.pop("contact_csrf", None)
    return redirect("/?sent=1#contact")

if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "0") == "1")

app=app
