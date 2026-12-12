import os
import json
import smtplib
import re
import secrets
import hmac
from io import BytesIO
from urllib.request import urlopen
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
    return with_chat_widget(render_template(
        "index.html", content=get_content(), sent=request.args.get("sent") == "1"
    ))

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
