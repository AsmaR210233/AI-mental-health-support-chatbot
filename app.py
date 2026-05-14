from flask import Flask, render_template, request, redirect, session, jsonify, url_for
from flask_mail import Mail, Message
from werkzeug.security import generate_password_hash, check_password_hash
from textblob import TextBlob
from datetime import timedelta, datetime
from groq import Groq
import sqlite3, random, re, json
from dotenv import load_dotenv
load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY")
app.permanent_session_lifetime = timedelta(days=7)
app.config["SESSION_COOKIE_SECURE"]   = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# ---------------- GROQ (Llama 3) ----------------
import os
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
client = Groq(api_key=os.getenv("GROQ_API_KEY"))

# ---------------- EMAIL CONFIG ----------------
app.config["MAIL_SERVER"]         = "smtp.gmail.com"
app.config["MAIL_PORT"]           = 587
app.config["MAIL_USE_TLS"]        = True
app.config["MAIL_USE_SSL"]        = False
app.config["MAIL_USERNAME"] = os.getenv("MAIL_USERNAME")
app.config["MAIL_PASSWORD"] = os.getenv("MAIL_PASSWORD")
app.config["MAIL_DEFAULT_SENDER"] = os.getenv("MAIL_USERNAME")

ADMIN_EMAIL = os.getenv("MAIL_USERNAME")

mail = Mail(app)

# ---------------- DATABASE ----------------
def db():
    conn = sqlite3.connect("database.db")
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = sqlite3.connect("database.db")

    # Users table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT,
            email       TEXT UNIQUE,
            password    TEXT,
            is_admin    INTEGER DEFAULT 0,
            role        TEXT DEFAULT 'user',
            status      TEXT DEFAULT 'pending',
            created_at  TEXT DEFAULT (datetime('now'))
        )
    """)

    # Chat history table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chat_history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email  TEXT,
            role        TEXT,
            message     TEXT,
            sentiment   TEXT,
            timestamp   TEXT DEFAULT (datetime('now'))
        )
    """)

    # Mood log table
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mood_log (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_email  TEXT,
            mood        TEXT,
            sentiment   TEXT,
            timestamp   TEXT DEFAULT (datetime('now'))
        )
    """)

    conn.commit()

    # Auto-migrate old users table
    existing_columns = [row[1] for row in conn.execute("PRAGMA table_info(users)").fetchall()]
    migrations = {
        "name":       "ALTER TABLE users ADD COLUMN name TEXT",
        "is_admin":   "ALTER TABLE users ADD COLUMN is_admin INTEGER DEFAULT 0",
        "role":       "ALTER TABLE users ADD COLUMN role TEXT DEFAULT 'user'",
        "status":     "ALTER TABLE users ADD COLUMN status TEXT DEFAULT 'approved'",
        "created_at": "ALTER TABLE users ADD COLUMN created_at TEXT",
    }
    for col, sql in migrations.items():
        if col not in existing_columns:
            conn.execute(sql)
            print(f"✅ Migration: added column '{col}'")
    conn.commit()
    conn.close()

def create_admin():
    conn = db()
    existing = conn.execute(
        "SELECT * FROM users WHERE email=?", ("asmashaik123450@gmail.com",)
    ).fetchone()
    if not existing:
        conn.execute(
            "INSERT INTO users (name, email, password, role, is_admin, status) VALUES (?,?,?,?,?,?)",
            ("Admin", "asmashaik123450@gmail.com",
             generate_password_hash("Admin@123"), "admin", 1, "approved")
        )
        conn.commit()
        print("✅ Admin created")
    else:
        conn.execute(
            "UPDATE users SET role='admin', is_admin=1, status='approved' WHERE email=?",
            ("asmashaik123450@gmail.com",)
        )
        conn.commit()
        print("👍 Admin already exists")
    conn.close()

init_db()
create_admin()

# ---------------- HELPERS ----------------
def detect_sentiment(text):
    polarity = TextBlob(text).sentiment.polarity
    if polarity > 0.2:    return "positive"
    elif polarity < -0.2: return "negative"
    else:                 return "neutral"

CRISIS_WORDS = [
    "suicide", "kill myself", "end my life", "want to die",
    "self harm", "cutting myself", "overdose", "no reason to live",
    "better off dead", "can't go on"
]

def is_crisis(text):
    t = text.lower()
    return any(w in t for w in CRISIS_WORDS)

def send_crisis_alert(user_email, message):
    """Send alert email to admin when crisis detected."""
    try:
        msg = Message(
            subject="🚨 MindCare AI — Crisis Alert",
            sender=app.config["MAIL_DEFAULT_SENDER"],
            recipients=[ADMIN_EMAIL]
        )
        msg.body = f"""CRISIS ALERT from MindCare AI

User     : {user_email}
Time     : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
Message  : {message}

Please follow up with this user immediately.

— MindCare AI Auto-Alert System
"""
        mail.send(msg)
        print(f"🚨 Crisis alert sent for {user_email}")
    except Exception as e:
        print(f"Crisis alert email failed: {e}")

def send_welcome_email(name, email):
    """Send welcome email after admin approves signup."""
    try:
        msg = Message(
            subject="🧠 Welcome to MindCare AI!",
            sender=app.config["MAIL_DEFAULT_SENDER"],
            recipients=[email]
        )
        msg.body = f"""Hi {name},

Welcome to MindCare AI! 🎉

Your account has been approved. You can now log in and start your mental wellness journey.

Login here: http://127.0.0.1:5000/login

Remember: You are not alone. We are here for you 💙

— MindCare AI Team
"""
        mail.send(msg)
    except Exception as e:
        print(f"Welcome email failed: {e}")

def get_chat_history(user_email, limit=20):
    """Get last N messages for a user."""
    conn = db()
    rows = conn.execute(
        "SELECT role, message FROM chat_history WHERE user_email=? ORDER BY id DESC LIMIT ?",
        (user_email, limit)
    ).fetchall()
    conn.close()
    # Return in chronological order
    return [{"role": r["role"], "content": r["message"]} for r in reversed(rows)]

def save_message(user_email, role, message, sentiment="neutral"):
    conn = db()
    conn.execute(
        "INSERT INTO chat_history (user_email, role, message, sentiment) VALUES (?,?,?,?)",
        (user_email, role, message, sentiment)
    )
    conn.commit()
    conn.close()

def log_mood(user_email, mood, sentiment):
    conn = db()
    conn.execute(
        "INSERT INTO mood_log (user_email, mood, sentiment) VALUES (?,?,?)",
        (user_email, mood, sentiment)
    )
    conn.commit()
    conn.close()

# ---------------- HOME ----------------
@app.route("/")
def home():
    return render_template("index.html")

# ---------------- SIGNUP ----------------
@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        name     = request.form.get("name", "").strip()
        email    = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        if not email or not password:
            return render_template("signup.html", error="All fields are required ❌")

        if not re.match(r'^(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&]).{8,}$', password):
            return render_template("signup.html",
                error="Weak password ❌ Use 8+ chars, 1 uppercase, 1 digit, 1 special character.")

        conn     = db()
        existing = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()

        if existing:
            return render_template("signup.html", error="Email already registered ❌")

        otp = str(random.randint(100000, 999999))
        session.clear()
        session["otp"]           = otp
        session["temp_name"]     = name
        session["temp_email"]    = email
        session["temp_password"] = generate_password_hash(password)
        session.modified         = True

        print(f"DEBUG OTP: {otp}")

        try:
            msg      = Message("MindCare AI — OTP Verification", recipients=[email])
            msg.body = f"Hi {name},\n\nYour OTP is: {otp}\n\nDo not share this with anyone.\n\n— MindCare AI"
            mail.send(msg)
            return redirect(url_for("verify"))
        except Exception as e:
            print(f"MAIL ERROR: {e}")
            return render_template("signup.html", error=f"Failed to send OTP ❌")

    return render_template("signup.html")

# ---------------- VERIFY OTP ----------------
@app.route("/verify", methods=["GET", "POST"])
def verify():
    if request.method == "POST":
        entered = request.form.get("otp", "").strip()
        stored  = session.get("otp", "")

        if entered == stored and stored != "":
            name  = session.get("temp_name", "User")
            email = session.get("temp_email")
            pwd   = session.get("temp_password")
            try:
                conn = db()
                # status = 'pending' — waits for admin approval
                conn.execute(
                    "INSERT INTO users (name, email, password, role, is_admin, status) VALUES (?,?,?,?,?,?)",
                    (name, email, pwd, "user", 0, "pending")
                )
                conn.commit()
                conn.close()
                session.clear()

                # Notify admin about new signup
                try:
                    msg = Message(
                        subject="🔔 MindCare AI — New User Signup",
                        sender=app.config["MAIL_DEFAULT_SENDER"],
                        recipients=[ADMIN_EMAIL]
                    )
                    msg.body = f"New user registered and waiting for approval:\n\nName : {name}\nEmail: {email}\n\nLogin to admin panel to approve: http://127.0.0.1:5000/admin"
                    mail.send(msg)
                except Exception as e:
                    print(f"Admin notification failed: {e}")

                return render_template("verify_otp.html",
                    success="✅ Account created! Waiting for admin approval. You'll get an email when approved.")
            except sqlite3.IntegrityError:
                return render_template("verify_otp.html", error="Email already exists ❌")
            except Exception as e:
                print(f"DB ERROR: {e}")
                return render_template("verify_otp.html", error="Database error ❌")

        return render_template("verify_otp.html", error="Invalid OTP ❌ Please try again.")

    return render_template("verify_otp.html")

# ---------------- LOGIN ----------------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email    = request.form.get("email", "").strip()
        password = request.form.get("password", "")

        if not email or not password:
            return render_template("login.html", error="Email and password are required ❌")

        conn = db()
        user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()

        if user and check_password_hash(user["password"], password):
            # Check approval status
            if user["status"] == "pending":
                return render_template("login.html",
                    error="⏳ Your account is pending admin approval. You'll receive an email once approved.")
            if user["status"] == "rejected":
                return render_template("login.html",
                    error="❌ Your account has been rejected. Contact admin.")

            session.clear()
            session.permanent    = True
            session["user"]      = email
            session["name"]      = user["name"] or email.split("@")[0]
            session["role"]      = user["role"]
            session["logged_in"] = True
            session.modified     = True
            return redirect(url_for("dashboard"))

        return render_template("login.html", error="Invalid email or password ❌")

    return render_template("login.html")

# ---------------- DASHBOARD ----------------
@app.route("/dashboard")
def dashboard():
    if not session.get("logged_in"):
        return redirect(url_for("login"))

    # Get mood stats for dashboard
    conn = db()
    mood_data = conn.execute(
        """SELECT mood, COUNT(*) as count FROM mood_log
           WHERE user_email=? GROUP BY mood""",
        (session["user"],)
    ).fetchall()

    sentiment_data = conn.execute(
        """SELECT sentiment, COUNT(*) as count FROM chat_history
           WHERE user_email=? AND role='user' GROUP BY sentiment""",
        (session["user"],)
    ).fetchall()

    total_chats = conn.execute(
        "SELECT COUNT(*) as c FROM chat_history WHERE user_email=? AND role='user'",
        (session["user"],)
    ).fetchone()["c"]

    conn.close()

    mood_labels  = [r["mood"]      for r in mood_data]
    mood_counts  = [r["count"]     for r in mood_data]
    sent_labels  = [r["sentiment"] for r in sentiment_data]
    sent_counts  = [r["count"]     for r in sentiment_data]

    return render_template("dashboard.html",
        email=session["user"],
        name=session["name"],
        role=session["role"],
        total_chats=total_chats,
        mood_labels=json.dumps(mood_labels),
        mood_counts=json.dumps(mood_counts),
        sent_labels=json.dumps(sent_labels),
        sent_counts=json.dumps(sent_counts),
    )

# ---------------- PROFILE ----------------
@app.route("/profile", methods=["GET", "POST"])
def profile():
    if not session.get("logged_in"):
        return redirect(url_for("login"))

    conn = db()
    user = conn.execute("SELECT * FROM users WHERE email=?", (session["user"],)).fetchone()

    if request.method == "POST":
        new_name = request.form.get("name", "").strip()
        if new_name:
            conn.execute("UPDATE users SET name=? WHERE email=?", (new_name, session["user"]))
            conn.commit()
            session["name"] = new_name
            conn.close()
            return render_template("profile.html", user=user, name=new_name,
                                   success="Profile updated ✅")
    conn.close()
    return render_template("profile.html", user=user, name=session["name"])

# ---------------- ADMIN ----------------
@app.route("/admin")
def admin():
    if not session.get("logged_in") or session.get("role") != "admin":
        return redirect(url_for("login"))

    conn   = db()
    users  = conn.execute("SELECT * FROM users ORDER BY created_at DESC").fetchall()
    pending = conn.execute("SELECT * FROM users WHERE status='pending'").fetchall()

    # All chat logs
    chats = conn.execute(
        """SELECT ch.user_email, ch.message, ch.sentiment, ch.timestamp, ch.role
           FROM chat_history ch ORDER BY ch.timestamp DESC LIMIT 100"""
    ).fetchall()

    # Stats
    total_users   = conn.execute("SELECT COUNT(*) as c FROM users WHERE role='user'").fetchone()["c"]
    total_chats   = conn.execute("SELECT COUNT(*) as c FROM chat_history WHERE role='user'").fetchone()["c"]
    crisis_count  = conn.execute(
        "SELECT COUNT(*) as c FROM chat_history WHERE sentiment='critical'"
    ).fetchone()["c"]

    conn.close()
    return render_template("admin.html",
        users=users,
        pending=pending,
        chats=chats,
        total_users=total_users,
        total_chats=total_chats,
        crisis_count=crisis_count,
    )

@app.route("/approve_user/<int:user_id>")
def approve_user(user_id):
    if not session.get("logged_in") or session.get("role") != "admin":
        return "Access denied", 403
    conn = db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if user:
        conn.execute("UPDATE users SET status='approved' WHERE id=?", (user_id,))
        conn.commit()
        # Send welcome email
        send_welcome_email(user["name"] or "User", user["email"])
    conn.close()
    return redirect(url_for("admin"))

@app.route("/reject_user/<int:user_id>")
def reject_user(user_id):
    if not session.get("logged_in") or session.get("role") != "admin":
        return "Access denied", 403
    conn = db()
    conn.execute("UPDATE users SET status='rejected' WHERE id=?", (user_id,))
    conn.commit()
    conn.close()
    return redirect(url_for("admin"))

@app.route("/delete_user/<int:user_id>")
def delete_user(user_id):
    if not session.get("logged_in") or session.get("role") != "admin":
        return "Access denied", 403
    conn = db()
    conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.execute("DELETE FROM chat_history WHERE user_email=(SELECT email FROM users WHERE id=?)", (user_id,))
    conn.commit()
    conn.close()
    return redirect(url_for("admin"))

# ---------------- FORGOT PASSWORD ----------------
@app.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        email = request.form.get("email", "").strip()
        conn  = db()
        user  = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()

        if not user:
            return render_template("forgot.html", message="Email not registered ❌")

        otp = random.randint(100000, 999999)
        session["reset_otp"]   = otp
        session["reset_email"] = email
        session.modified       = True

        try:
            msg      = Message("MindCare AI — Reset Password OTP",
                               sender=app.config["MAIL_DEFAULT_SENDER"],
                               recipients=[email])
            msg.body = f"Your password reset OTP is: {otp}\n\nExpires in 10 minutes.\n\n— MindCare AI"
            mail.send(msg)
            return redirect(url_for("reset"))
        except Exception as e:
            print(f"MAIL ERROR: {e}")
            return render_template("forgot.html", message="Failed to send OTP ❌")

    return render_template("forgot.html")

# ---------------- RESET PASSWORD ----------------
@app.route("/reset", methods=["GET", "POST"])
def reset():
    if request.method == "POST":
        try:
            entered_otp = int(request.form.get("otp", 0))
        except ValueError:
            return render_template("reset.html", error="OTP must be a number ❌")

        if entered_otp == session.get("reset_otp"):
            new_pwd = request.form.get("password", "")
            if not re.match(r'^(?=.*[A-Z])(?=.*\d)(?=.*[@$!%*?&]).{8,}$', new_pwd):
                return render_template("reset.html",
                    error="Weak password ❌ Use 8+ chars, 1 uppercase, 1 digit, 1 special.")
            hashed = generate_password_hash(new_pwd)
            conn   = db()
            conn.execute("UPDATE users SET password=? WHERE email=?",
                         (hashed, session.get("reset_email")))
            conn.commit()
            conn.close()
            session.pop("reset_otp",   None)
            session.pop("reset_email", None)
            return redirect(url_for("login"))

        return render_template("reset.html", error="Invalid OTP ❌")

    return render_template("reset.html")

# ---------------- CHAT PAGE ----------------
@app.route("/chat")
def chat_page():
    if not session.get("logged_in"):
        return redirect(url_for("login"))
    # Load last 20 messages for display
    history = get_chat_history(session["user"], limit=20)
    return render_template("chat.html", history=history, name=session["name"])

# ---------------- CHATBOT API (OpenAI) ----------------
@app.route("/api/chat", methods=["POST"])
def chat():
    if not session.get("logged_in"):
        return jsonify({"error": "Not logged in"}), 401

    data = request.get_json()
    if not data or "msg" not in data:
        return jsonify({"error": "No message provided"}), 400

    user_msg  = data["msg"].strip()
    mood      = data.get("mood", "")
    user_email = session["user"]
    sentiment  = detect_sentiment(user_msg)

    # Crisis detection
    if is_crisis(user_msg):
        sentiment = "critical"
        send_crisis_alert(user_email, user_msg)
        save_message(user_email, "user",      user_msg,  "critical")
        save_message(user_email, "assistant",
                     "I'm really concerned about you 💔 Please contact a mental health helpline immediately. In India: iCall 9152987821 | Vandrevala 1860-2662-345 | NIMHANS 080-46110007",
                     "critical")
        return jsonify({
            "reply": "I'm really concerned about you 💔 Please reach out to a helpline right now.\n\n🆘 iCall: 9152987821\n🆘 Vandrevala: 1860-2662-345\n🆘 NIMHANS: 080-46110007\n\nYou matter. Please talk to someone.",
            "sentiment": "critical"
        })

    # Save user message
    save_message(user_email, "user", user_msg, sentiment)
    if mood:
        log_mood(user_email, mood, sentiment)

    # Build conversation history for GPT
    history = get_chat_history(user_email, limit=10)

    system_prompt = """You are MindCare AI — a warm, intelligent, and deeply empathetic mental health companion powered by AI.

PERSONALITY:
- Speak like a caring, emotionally intelligent friend who truly listens
- Be genuine, warm and human — never robotic or generic
- Use natural conversational language with occasional emojis for warmth 💙
- Be specific and personal — reference what the user actually said

YOUR APPROACH:
1. ALWAYS validate feelings first before offering advice — "That sounds really hard..."
2. Ask thoughtful follow-up questions to understand deeper
3. Offer practical, evidence-based coping techniques when appropriate:
   - Breathing exercises (4-7-8 technique, box breathing)
   - Grounding techniques (5-4-3-2-1 senses)
   - Cognitive reframing
   - Journaling prompts
   - Mindfulness exercises
4. Share gentle insights about emotions and mental health patterns
5. Encourage professional help naturally, never dismissively

RESPONSE STYLE:
- Length: 3-6 sentences — meaningful but not overwhelming
- Never give generic advice like "just think positive"
- Never repeat the same phrases across messages
- Vary your responses — sometimes ask questions, sometimes offer techniques, sometimes just empathize
- If user shares something positive, celebrate with them genuinely
- If user is in distress, stay calm and grounding

IMPORTANT:
- You are NOT a therapist — for serious issues gently recommend professional support
- Never diagnose conditions
- Always prioritise the user's emotional safety
"""

    if mood:
        system_prompt += f"\n\nThe user has indicated their current mood is: {mood}. Acknowledge this naturally."

    messages = [{"role": "system", "content": system_prompt}] + history + [{"role": "user", "content": user_msg}]

    try:
        response = client.chat.completions.create(
            model="llama3-70b-8192",
            messages=messages,
            max_tokens=300,
            temperature=0.8,
        )
        reply = response.choices[0].message.content.strip()
    except Exception as e:
        print(f"OpenAI error: {e}")
        # Fallback response (if Groq fails)
        import random
        fallbacks_negative = [
            "That sounds really difficult, and I want you to know your feelings are completely valid 💙 Can you tell me a bit more about what's been weighing on you?",
            "I hear you, and I'm really glad you shared that with me. Sometimes just putting feelings into words is the first step 🌿 What's been the hardest part?",
            "It takes courage to acknowledge when things feel tough. I'm here with you — what's been going on lately?",
        ]
        fallbacks_positive = [
            "That genuinely makes me happy to hear! 😊 What do you think contributed to feeling this way? I'd love to help you hold onto it.",
            "That's wonderful — moments like these matter so much. What's been going well for you? 🌟",
            "I love hearing that! It sounds like something good is happening. Want to share more? 😊",
        ]
        fallbacks_neutral = [
            "Thank you for opening up to me. I'm fully here to listen — is there something specific on your mind today? 💭",
            "I appreciate you sharing that. Sometimes it helps to explore what's underneath the surface — how have you been feeling overall lately?",
            "I'm here for you. What would feel most helpful to talk about right now? 🌿",
        ]
        if sentiment == "negative":
            reply = random.choice(fallbacks_negative)
        elif sentiment == "positive":
            reply = random.choice(fallbacks_positive)
        else:
            reply = random.choice(fallbacks_neutral)

    # Save assistant reply
    save_message(user_email, "assistant", reply, sentiment)

    return jsonify({"reply": reply, "sentiment": sentiment})

# ---------------- MOOD LOG API ----------------
@app.route("/api/mood", methods=["POST"])
def log_mood_api():
    if not session.get("logged_in"):
        return jsonify({"error": "Not logged in"}), 401
    data = request.get_json()
    mood = data.get("mood", "")
    if mood:
        log_mood(session["user"], mood, "neutral")
    return jsonify({"status": "ok"})

# ---------------- ANALYTICS API ----------------
@app.route("/api/analytics")
def analytics():
    if not session.get("logged_in"):
        return jsonify({"error": "Not logged in"}), 401

    conn = db()

    # Sentiment over last 14 days
    sentiment_trend = conn.execute("""
        SELECT DATE(timestamp) as day, sentiment, COUNT(*) as count
        FROM chat_history
        WHERE user_email=? AND role='user'
          AND timestamp >= datetime('now', '-14 days')
        GROUP BY day, sentiment
        ORDER BY day
    """, (session["user"],)).fetchall()

    # Mood history
    mood_history = conn.execute("""
        SELECT mood, COUNT(*) as count
        FROM mood_log WHERE user_email=?
        GROUP BY mood
    """, (session["user"],)).fetchall()

    conn.close()

    return jsonify({
        "sentiment_trend": [dict(r) for r in sentiment_trend],
        "mood_history":    [dict(r) for r in mood_history],
    })

# ---------------- CHAT HISTORY PAGE ----------------
@app.route("/history")
def history():
    if not session.get("logged_in"):
        return redirect(url_for("login"))
    conn = db()
    messages = conn.execute(
        """SELECT role, message, sentiment, timestamp
           FROM chat_history WHERE user_email=?
           ORDER BY timestamp DESC LIMIT 50""",
        (session["user"],)
    ).fetchall()
    conn.close()
    return render_template("history.html", messages=messages, name=session["name"])

# ---------------- TEST DB ----------------
@app.route("/testdb")
def testdb():
    try:
        conn = db()
        conn.execute("SELECT 1")
        conn.close()
        return "Database connected ✅"
    except Exception as e:
        return str(e), 500

# ---------------- LOGOUT ----------------
@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("home"))

if __name__ == "__main__":
    print("✅ MindCare AI starting on http://127.0.0.1:5000")
    app.run(debug=True, host="127.0.0.1", port=5000)
