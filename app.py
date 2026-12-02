import os
import random
import re
import fitz  # PyMuPDF
import shutil
import hashlib
import uuid
import gc     # RAM ফ্রি করার জন্য
import time   # ব্যাকগ্রাউন্ড টাস্ক ডিলে করার জন্য
import asyncio
import httpx  # Render Keep-Alive পিং করার জন্য
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, UploadFile, File, Form, Request, Depends, BackgroundTasks
from fastapi.responses import HTMLResponse, FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from supabase import create_client, Client
from dotenv import load_dotenv

import reportkit

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
os.umask(0o077)   # uploaded and generated reports are readable only by this user

MAX_UPLOAD_BYTES = 25 * 1024 * 1024   # largest PDF accepted (25 MB)

# --- Supabase Configuration ---
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://xfjurdncpizltrierozw.supabase.co")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InhmanVyZG5jcGl6bHRyaWVyb3p3Iiwicm9sZSI6InNlcnZpY2Vfcm9sZSIsImlhdCI6MTc4Mjk5MjE0OCwiZXhwIjoyMDk4NTY4MTQ4fQ.xP1ZRgLIJLi7OQE5l0RoovJ6wZvFQ_Z5EVrM__Ujdtg")
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SESSION_SECRET", "toolscraft-hub-super-secret-key-xyz-2026"))

UPLOAD_DIR = "uploads"
OUTPUT_DIR = "outputs"
TEMPLATE_FILE = "template.pdf"

os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# --- Render Keep-Alive Mechanism ---
@app.get("/ping")
async def ping():
    return {"status": "alive", "time": get_bdt_time()}

async def keep_alive():
    await asyncio.sleep(10)
    while True:
        # Render অটোমেটিক RENDER_EXTERNAL_URL এনভায়রনমেন্ট ভেরিয়েবল সেট করে দেয়।
        # আপনি চাইলে .env বা Render Environment-এ APP_URL নামে নিজের লিংকও দিতে পারেন।
        url = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("APP_URL")
        if url:
            ping_url = f"{url.rstrip('/')}/ping"
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.get(ping_url)
                    print(f"Keep-alive ping sent to {ping_url}")
            except Exception as e:
                print("Keep-alive ping error:", e)
        else:
            # লোকাল বা কাস্টম পোর্টের জন্য ফলব্যাক
            port = os.environ.get("PORT", "8002")
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.get(f"http://127.0.0.1:{port}/ping")
            except Exception:
                pass
        await asyncio.sleep(300)  # প্রতি ৫ মিনিট (৩০০ সেকেন্ড) পর পর ভিজিট করবে

# --- Helper Functions ---
def get_bdt_date():
    return (datetime.utcnow() + timedelta(hours=6)).strftime("%Y-%m-%d")

def get_bdt_time():
    return (datetime.utcnow() + timedelta(hours=6)).strftime("%Y-%m-%d %I:%M %p")

def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()

def db_execute(builder, default=None, retries=4):
    for attempt in range(retries):
        try:
            return builder.execute()
        except Exception as e:
            if attempt == retries - 1:
                print("DB Query Error:", e)
                return default
            time.sleep(0.5 * (attempt + 1))

@app.on_event("startup")
async def startup_tasks():
    # ১. ব্যাকগ্রাউন্ডে অটো-পিং চালু করা
    asyncio.create_task(keep_alive())

    # ২. ডিফল্ট অ্যাকাউন্ট সেটআপ করা
    accounts = [
        {"username": "admin", "password": os.getenv("ADMIN_PASSWORD", "admin786"), "role": "admin", "credits": 999999},
        {"username": "user200", "password": os.getenv("USER200_PASSWORD", "user123"), "role": "user", "credits": 200}
    ]
    for acc in accounts:
        if not acc["password"]: continue
        try:
            res = db_execute(supabase.table("users").select("username").eq("username", acc["username"]))
            if res and not res.data:
                db_execute(supabase.table("users").insert({
                    "username": acc["username"], "password": hash_password(acc["password"]),
                    "role": acc["role"], "daily_credits": acc["credits"],
                    "credit_limit": acc["credits"], "used_credits": 0, "last_reset_date": get_bdt_date()
                }))
            elif res:
                db_execute(supabase.table("users").update({
                    "password": hash_password(acc["password"]), "role": acc["role"]
                }).eq("username", acc["username"]))
        except Exception as e:
            print("Setup error:", e)

def check_active_session(request: Request):
    username = request.session.get("username")
    token = request.session.get("session_token")
    if not username or not token: return False
    res = db_execute(supabase.table("users").select("session_token").eq("username", username))
    if res and res.data and res.data[0].get("session_token") == token: return True
    return False

def check_and_reset_credits(username):
    res = db_execute(supabase.table("users").select("daily_credits").eq("username", username))
    if res and res.data:
        return res.data[0].get("daily_credits", 0)
    return 0

def parse_db_filename(db_filename: str):
    """ডাটাবেসের ফাইলের নাম থেকে ফাইল এবং ইউজার ট্যাগ (#808) আলাদা করার হেল্পার"""
    if "|||" in db_filename:
        parts = db_filename.split("|||", 1)
        return parts[0], parts[1]
    return db_filename, ""

# --- PDF Processing Logic ---
LEXEND_FONT_PATH = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "LexendDeca-Medium.ttf"))
if not os.path.exists(LEXEND_FONT_PATH):
    LEXEND_FONT_PATH = os.path.abspath("static/LexendDeca-Medium.ttf")

def insert_pdf_text(page, point, text, fontsize=7.0, font_style="normal", color=(0, 0, 0)):
    if font_style in ["title", "author"] and os.path.exists(LEXEND_FONT_PATH):
        try:
            page.insert_text(point, text, fontsize=fontsize, fontname="lexend", fontfile=LEXEND_FONT_PATH, color=color)
            return
        except Exception:
            pass
    page.insert_text(point, text, fontsize=fontsize, fontname="hebo" if font_style == "bold" else "helv", color=color)

def strip_old_cover_pages(doc):
    strong_cover_body_keywords = [
        "detected as ai",
        "score interpretation",
        "highlight legend",
        "important notice",
        "quick submit",
        "turnitin originality report",
        "ai writing overview",
        "integrity overview",
        "submission declaration"
    ]
    for _ in range(2):
        if len(doc) <= 1:
            break
        page = doc[0]
        rect = page.rect
        body_text_list = []
        for block in page.get_text("blocks"):
            if len(block) >= 5 and block[1] >= 40 and block[3] <= rect.height - 40:
                body_text_list.append(str(block[4]))
        
        body_txt = " ".join(body_text_list).lower()
        full_txt = page.get_text().lower()

        is_cover = any(k in body_txt for k in strong_cover_body_keywords) or \
                   ("cover page" in full_txt and "page 1 of" in full_txt)
        
        if is_cover:
            doc.delete_page(0)
        else:
            break

CYAN_RGB = (0.7725490196078432, 0.9137254901960784, 0.9725490196078431) # Hex #C5E9F8
CYAN_STREAM_RG = f"{CYAN_RGB[0]:.6f} {CYAN_RGB[1]:.6f} {CYAN_RGB[2]:.6f} rg".encode('ascii')
CYAN_STREAM_STROKE = f"{CYAN_RGB[0]:.6f} {CYAN_RGB[1]:.6f} {CYAN_RGB[2]:.6f} RG".encode('ascii')

def is_purple_rgb(r, g, b):
    return (r > g) and ((r - g) >= 0.008) and (b >= r) and (b >= 0.85) and (g >= 0.65) and (r >= 0.75)

def is_cyan_highlight_rgb(r, g, b):
    if abs(r - 0.7294) < 0.05 and abs(g - 0.9098) < 0.05 and abs(b - 0.9412) < 0.05:
        return True
    if abs(r - 0.5294) < 0.05 and abs(g - 0.8667) < 0.05 and abs(b - 0.9098) < 0.05:
        return True
    if abs(r - 0.5290) < 0.05 and abs(g - 0.8080) < 0.05 and abs(b - 0.9220) < 0.05:
        return True
    return False

def convert_pdf_highlights_to_cyan(doc):
    color_pattern = re.compile(rb'(?<![0-9.])(\d+(?:\.\d*)?|\.\d+)\s+(\d+(?:\.\d*)?|\.\d+)\s+(\d+(?:\.\d*)?|\.\d+)\s+([rR][gG])')
    
    for xref in range(1, doc.xref_length()):
        if not doc.xref_is_stream(xref):
            continue
        try:
            stream = doc.xref_stream(xref)
            if not stream:
                continue
            
            def repl(match):
                r = float(match.group(1))
                g = float(match.group(2))
                b = float(match.group(3))
                op = match.group(4)
                if is_purple_rgb(r, g, b) or is_cyan_highlight_rgb(r, g, b):
                    return CYAN_STREAM_RG if op == b'rg' else CYAN_STREAM_STROKE
                return match.group(0)
            
            new_stream = color_pattern.sub(repl, stream)
            if new_stream != stream:
                doc.update_stream(xref, new_stream)
        except Exception:
            pass

    for page in doc:
        for a in list(page.annots()):
            if a.colors and ("fill" in a.colors or "stroke" in a.colors):
                f = a.colors.get("fill")
                s = a.colors.get("stroke")
                need_update = False
                if f and (is_purple_rgb(*f) or is_cyan_highlight_rgb(*f)):
                    need_update = True
                if s and (is_purple_rgb(*s) or is_cyan_highlight_rgb(*s)):
                    need_update = True
                if need_update:
                    a.set_colors(stroke=CYAN_RGB, fill=CYAN_RGB)
                    a.update()

def process_master_pdf(user_pdf_path, output_path, original_filename, ai_percentage, report_id, author=""):
    user_doc = fitz.open(user_pdf_path)
    facts = reportkit.source_facts(user_doc)
    strip_old_cover_pages(user_doc)

    doc_pages = len(user_doc)
    words, chars = reportkit.count_text(user_doc, range(doc_pages))
    now = reportkit.now_local()

    template_doc = fitz.open(TEMPLATE_FILE)
    reportkit.fill_cover(
        template_doc[0], author=author, file_name=original_filename, report_id=report_id,
        submitted=reportkit.fmt_date(now - timedelta(minutes=2)), downloaded=reportkit.fmt_date(now),
        file_size=reportkit.fmt_size(os.path.getsize(user_pdf_path)), doc_pages=doc_pages,
        words=facts["words"] or words, chars=facts["chars"] or chars)
    reportkit.ai_overview(template_doc[1], ai_percentage, reportkit.detection_count(ai_percentage, facts))

    template_doc.insert_pdf(user_doc)
    convert_pdf_highlights_to_cyan(template_doc)
    labels = ["Cover Page", "AI Writing Overview"] + ["AI Writing Submission"] * doc_pages
    reportkit.draw_bands(template_doc, labels, report_id)

    reportkit.save(template_doc, output_path, original_filename)
    template_doc.close()
    user_doc.close()

    del template_doc
    del user_doc
    gc.collect()

# --- Routes ---
@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "error": None})

@app.post("/login")
async def login_post(request: Request, username: str = Form(...), password: str = Form(...)):
    try:
        res = db_execute(supabase.table("users").select("role").eq("username", username).eq("password", hash_password(password)))
        if res is None:
            return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "error": "ডেটাবেস সংযোগে সমস্যা হয়েছে (ইন্টারনেট কানেকশন চেক করুন)!"})
        if res and res.data:
            role = res.data[0]['role']
            token = str(uuid.uuid4())
            db_execute(supabase.table("users").update({"session_token": token}).eq("username", username))
            request.session.update({"username": username, "role": role, "session_token": token})
            return RedirectResponse(url="/", status_code=303)
        return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "error": "ভুল ইউজারনেম বা পাসওয়ার্ড!"})
    except Exception as e:
        print("Login error:", repr(e))
        return templates.TemplateResponse(request=request, name="login.html", context={"request": request, "error": "সিস্টেম এরর। একটু পরে আবার চেষ্টা করুন।"})

@app.get("/logout")
async def logout(request: Request):
    username = request.session.get("username")
    if username:
        try: db_execute(supabase.table("users").update({"session_token": None}).eq("username", username))
        except: pass
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    if not check_active_session(request):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)
    username = request.session.get("username")
    role = request.session.get("role")
    credits = check_and_reset_credits(username)
    user_files = []
    try:
        res = db_execute(supabase.table("file_history").select("id, filename, processed_date").eq("username", username).order("id", desc=True).limit(10))
        if res and res.data:
            for f in res.data:
                real_fname, tag = parse_db_filename(f['filename'])
                user_files.append((f['id'], real_fname, f['processed_date'], tag))
    except: pass
    return templates.TemplateResponse(request=request, name="index.html", context={"request": request, "username": username, "role": role, "credits": credits, "user_files": user_files})

@app.post("/upload")
async def upload_file(
    request: Request,
    file_ai: UploadFile = File(...),
    ai_percentage: str = Form(...),
    short_tag: str = Form("")
):
    if not check_active_session(request):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)

    username = request.session.get("username")
    credits = check_and_reset_credits(username)
    if credits <= 0:
        return HTMLResponse(content="<h3>আপনার আজকের ক্রেডিট শেষ!</h3><br><a href='/'>Back</a>", status_code=403)

    ai_percentage = ai_percentage.strip()
    if ai_percentage != "*":
        try:
            pct = float(ai_percentage)
        except ValueError:
            pct = -1
        if not (0 <= pct <= 20) or not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", ai_percentage):
            return HTMLResponse(content="<h3>AI % অবশ্যই ০ থেকে ২০ এর মধ্যে হতে হবে (যেমন: 15 বা 15.5)</h3><br><a href='/'>Back</a>", status_code=400)

    short_tag = short_tag.strip()[:30]  # সর্বোচ্চ ৩০ ক্যারেক্টার

    try:
        unique_id = str(uuid.uuid4())[:8]
        safe_name = os.path.basename(file_ai.filename.replace("\\", "/")) or "document.pdf"
        saved_ai_filename = f"{unique_id}_AI_{safe_name}"
        input_ai_path = os.path.join(UPLOAD_DIR, saved_ai_filename)
        data = file_ai.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            return HTMLResponse(content="<h3>File too large (max 25 MB).</h3><br><a href='/'>Back</a>", status_code=413)
        if not data.startswith(b"%PDF-"):
            return HTMLResponse(content="<h3>Only PDF files are accepted.</h3><br><a href='/'>Back</a>", status_code=400)
        try:
            with fitz.open(stream=data, filetype="pdf") as probe:
                if probe.needs_pass or len(probe) == 0:
                    raise ValueError("encrypted or empty")
        except Exception:
            return HTMLResponse(content="<h3>The PDF could not be read.</h3><br><a href='/'>Back</a>", status_code=400)
        with open(input_ai_path, "wb") as buffer:
            buffer.write(data)

        output_report_path = os.path.join(OUTPUT_DIR, f"Report_{saved_ai_filename}")
        report_id = reportkit.report_id_or_new("")

        process_master_pdf(input_ai_path, output_report_path, safe_name, ai_percentage, report_id, "")

        res_u = db_execute(supabase.table("users").select("used_credits").eq("username", username))
        current_used = res_u.data[0].get("used_credits", 0) if res_u and res_u.data and res_u.data[0].get("used_credits") is not None else 0

        if credits < 900000:
            db_execute(supabase.table("users").update({"daily_credits": credits - 1, "used_credits": current_used + 1}).eq("username", username))
        else:
            db_execute(supabase.table("users").update({"used_credits": current_used + 1}).eq("username", username))

        current_time = get_bdt_time()
        db_filename = f"Report_{saved_ai_filename}|||{short_tag}" if short_tag else f"Report_{saved_ai_filename}"
        db_execute(supabase.table("file_history").insert([
            {"username": username, "filename": db_filename, "processed_date": current_time}
        ]))
        
        db_execute(supabase.table("credit_logs").insert({"username": username, "usage_date": get_bdt_date()}))
        return RedirectResponse(url="/", status_code=303)
        
    except Exception as e:
        print("Upload error:", repr(e))
        return HTMLResponse(content="<h3>Processing failed. Please try again.</h3><br><a href='/'>Back</a>", status_code=500)

def delete_file_and_history(file_id: int, output_path: str, upload_filename: str):
    time.sleep(30)
    try:
        if os.path.exists(output_path): os.remove(output_path)
        in_path = os.path.join(UPLOAD_DIR, upload_filename)
        if os.path.exists(in_path): os.remove(in_path)
        db_execute(supabase.table("file_history").delete().eq("id", file_id))
    except Exception as e:
        print("Delete error:", e)

@app.get("/download_past_file/{file_id}")
async def download_past_file(request: Request, file_id: int, background_tasks: BackgroundTasks):
    if not check_active_session(request):
        request.session.clear()
        return RedirectResponse(url="/login", status_code=303)
    
    username = request.session.get("username")
    try:
        res = db_execute(supabase.table("file_history").select("filename").eq("id", file_id).eq("username", username))
        if res and res.data:
            saved_filename, _ = parse_db_filename(res.data[0]['filename'])
            output_path = os.path.join(OUTPUT_DIR, saved_filename)
            upload_filename = saved_filename.replace("Report_", "", 1) if saved_filename.startswith("Report_") else saved_filename.replace("Edited_", "", 1)
            
            if os.path.exists(output_path):
                background_tasks.add_task(delete_file_and_history, file_id, output_path, upload_filename)
                return FileResponse(output_path, media_type="application/pdf", filename=saved_filename[9:])
    except Exception as e: 
        print(e)
        
    return HTMLResponse("<h3>ফাইলটি সার্ভারে পাওয়া যায়নি বা ইতিমধ্যে ডিলিট হয়ে গেছে!</h3><br><a href='/'>হোমে ফিরে যান</a>", status_code=404)

@app.post("/delete_my_file")
async def delete_my_file(request: Request, file_id: int = Form(...)):
    if not check_active_session(request): return RedirectResponse(url="/login", status_code=303)
    username = request.session.get("username")
    try:
        res = db_execute(supabase.table("file_history").select("filename").eq("id", file_id).eq("username", username))
        if res and res.data:
            saved_filename, _ = parse_db_filename(res.data[0]['filename'])
            out_path = os.path.join(OUTPUT_DIR, saved_filename)
            upload_filename = saved_filename.replace("Report_", "", 1) if saved_filename.startswith("Report_") else saved_filename.replace("Edited_", "", 1)
            in_path = os.path.join(UPLOAD_DIR, upload_filename)
            if os.path.exists(in_path): os.remove(in_path)
            if os.path.exists(out_path): os.remove(out_path)
            db_execute(supabase.table("file_history").delete().eq("id", file_id))
    except: pass
    return RedirectResponse(url="/", status_code=303)

@app.post("/delete_all_files")
async def delete_all_files(request: Request):
    if not check_active_session(request): return RedirectResponse(url="/login", status_code=303)
    try: db_execute(supabase.table("file_history").delete().eq("username", request.session.get("username")))
    except: pass
    return RedirectResponse(url="/", status_code=303)

@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(request: Request):
    if not check_active_session(request) or request.session.get("role") != "admin": return HTMLResponse("Access Denied", status_code=403)
    users, history, daily_usage_list = [], [], []
    today = get_bdt_date()
    try:
        users_res = supabase.table("users").select("username, role, daily_credits, used_credits").execute()
            
        if users_res.data:
            for u in users_res.data:
                uname = u['username']
                logs_today = supabase.table("credit_logs").select("id").eq("username", uname).eq("usage_date", today).execute()
                used_today = len(logs_today.data) if logs_today.data else 0
                total_used = u.get('used_credits', 0) if u.get('used_credits') is not None else 0
                users.append((uname, u['role'], u['daily_credits'], used_today, total_used))

        hist_res = supabase.table("file_history").select("username, filename, processed_date").order("id", desc=True).limit(50).execute()
        if hist_res.data:
            for h in hist_res.data:
                real_fname, tag = parse_db_filename(h['filename'])
                history.append((h['username'], real_fname, h['processed_date'], tag))
                
        five_days_ago = (datetime.utcnow() + timedelta(hours=6) - timedelta(days=5)).strftime("%Y-%m-%d")
        supabase.table("credit_logs").delete().lt("usage_date", five_days_ago).execute()
        
        usage_res = supabase.table("credit_logs").select("username, usage_date").execute()
        if usage_res.data:
            usage_dict = {}
            for row in usage_res.data:
                key = (row['username'], row['usage_date'])
                usage_dict[key] = usage_dict.get(key, 0) + 1
            daily_usage_list = sorted([{"username": u, "date": d, "used": count} for (u, d), count in usage_dict.items()], key=lambda x: x['date'], reverse=True)
            
    except: pass
    total_files = len(os.listdir(UPLOAD_DIR)) + len(os.listdir(OUTPUT_DIR))
    return templates.TemplateResponse(request=request, name="admin.html", context={"request": request, "users": users, "history": history, "total_files": total_files, "daily_usage": daily_usage_list})

@app.post("/admin/create_user")
async def create_user(request: Request, new_username: str = Form(...), new_password: str = Form(...), initial_credits: int = Form(5)):
    if not check_active_session(request) or request.session.get("role") != "admin": return HTMLResponse("Access Denied", status_code=403)
    try:
        supabase.table("users").insert({"username": new_username, "password": hash_password(new_password), "role": "user", "daily_credits": initial_credits, "credit_limit": initial_credits, "used_credits": 0, "last_reset_date": get_bdt_date()}).execute()
    except: pass
    return RedirectResponse(url="/admin", status_code=303)

@app.post("/admin/update_credits")
async def update_credits(request: Request, up_username: str = Form(...), new_credits: int = Form(...)):
    if not check_active_session(request) or request.session.get("role") != "admin": return HTMLResponse("Access Denied", status_code=403)
    try:
        supabase.table("users").update({"daily_credits": int(new_credits), "credit_limit": int(new_credits)}).eq("username", up_username).execute()
    except: pass
    return RedirectResponse(url="/admin", status_code=303)

@app.post("/admin/reset_used_credits")
async def reset_used_credits(request: Request, rst_username: str = Form(...)):
    if not check_active_session(request) or request.session.get("role") != "admin": return HTMLResponse("Access Denied", status_code=403)
    try: supabase.table("users").update({"used_credits": 0}).eq("username", rst_username).execute()
    except: pass
    return RedirectResponse(url="/admin", status_code=303)

@app.post("/admin/delete_user")
async def delete_user(request: Request, del_username: str = Form(...)):
    if not check_active_session(request) or request.session.get("role") != "admin": return HTMLResponse("Access Denied", status_code=403)
    if del_username == "admin": return HTMLResponse("Admin account cannot be deleted!", status_code=400)
    try: supabase.table("users").delete().eq("username", del_username).execute()
    except: pass
    return RedirectResponse(url="/admin", status_code=303)

@app.post("/admin/clear_all_files")
async def clear_all_files(request: Request):
    if not check_active_session(request) or request.session.get("role") != "admin": return HTMLResponse("Access Denied", status_code=403)
    for folder in [UPLOAD_DIR, OUTPUT_DIR]:
        for f in os.listdir(folder):
            if os.path.isfile(os.path.join(folder, f)): os.remove(os.path.join(folder, f))
    try: supabase.table("file_history").delete().neq("id", 0).execute()
    except: pass
    return RedirectResponse(url="/admin", status_code=303)

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8002)
