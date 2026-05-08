from flask import Flask, jsonify, render_template, request, redirect, session, flash, url_for
from werkzeug.utils import secure_filename
import os
from functools import wraps
from datetime import datetime, date
import requests
import json

# Firebase imports
import firebase_admin
from firebase_admin import credentials, firestore, auth as firebase_auth
from firebase_config import FIREBASE_WEB_CONFIG

app = Flask(__name__)
app.secret_key = "ecotrack_secret_key_2024_firebase"

# --- FILE UPLOAD CONFIGURATION ---
UPLOAD_FOLDER = 'static/uploads'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif'}
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# ---------- FIREBASE SETUP ----------
from firebase_config import db as firestore_db

def get_db():
    """Return Firestore client"""
    return firestore_db

# ---------- UTILS ----------
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect("/login")
        return f(*args, **kwargs)
    return decorated

def init_user_challenges(user_id):
    db = get_db()
    challenges = [
        ("Use Public Transport 5 Times", 5),
        ("Recycle 5 Items", 5),
        ("Reduce Water Usage by 10L", 10),
        ("Turn Off Lights for 10 Hours", 10)
    ]
    challenges_ref = db.collection('challenge_progress')
    for name, target in challenges:
        existing = challenges_ref.where('user_id', '==', user_id).where('challenge_name', '==', name).limit(1).get()
        if not list(existing):
            challenges_ref.add({
                'user_id': user_id,
                'challenge_name': name,
                'progress': 0,
                'target': target,
                'completed': 0,
                'last_updated': date.today().isoformat()
            })

# ---------- REWARD UTIL FUNCTIONS ----------
def add_points(db, user_id, points):
    today = date.today()
    stats_ref = db.collection('user_stats').document(user_id)
    stat_doc = stats_ref.get()

    if stat_doc.exists:
        stat = stat_doc.to_dict()
        streak = stat.get('streak', 0)
        last = stat.get('last_activity')

        if last:
            last_date = datetime.strptime(last, "%Y-%m-%d").date()
            if (today - last_date).days == 1:
                streak += 1
            elif (today - last_date).days > 1:
                streak = 1
        else:
            streak = 1

        current_points = stat.get('points', 0)
        stats_ref.update({
            'points': current_points + points,
            'streak': streak,
            'last_activity': today.strftime("%Y-%m-%d")
        })
    else:
        stats_ref.set({
            'user_id': user_id,
            'points': points,
            'streak': 1,
            'last_activity': today.strftime("%Y-%m-%d")
        })

def calculate_reward_points(category, co2):
    if category == "Recycling":
        return 15
    elif category == "Water":
        return 8
    elif category == "Commute":
        return 5
    elif category == "Energy":
        return 3
    if co2 > 50:
        return -5
    return 2

# ---------- ROUTES ----------

@app.route("/")
def index():
    if "user_id" in session:
        return redirect("/dashboard")
    return render_template("index.html", firebase_config=FIREBASE_WEB_CONFIG)

@app.route("/features")
def features():
    return render_template("features.html")

@app.route("/dashboard")
@login_required
def dashboard():
    user_id = session["user_id"]
    db = get_db()

    # Get user info
    user_doc = db.collection('users').document(user_id).get()
    user = user_doc.to_dict() if user_doc.exists else {'name': 'User', 'city': '', 'state': '', 'country': ''}

    # Get impact data
    impact_doc = db.collection('user_impact').document(user_id).get()
    impact = impact_doc.to_dict() if impact_doc.exists else {'co2_saved': 0, 'trees_planted': 0, 'water_saved': 0}

    # Get footprint data
    footprint_doc = db.collection('user_footprint').document(user_id).get()
    footprint = footprint_doc.to_dict() if footprint_doc.exists else {'travel': 0, 'energy': 0, 'food': 0, 'shopping': 0}

    # Compute appliance_co2, hardware_co2, total_co2 for backward compatibility
    if 'appliance_co2' not in footprint:
        footprint['appliance_co2'] = round(footprint.get('energy', 0) + footprint.get('food', 0), 2)
    if 'hardware_co2' not in footprint:
        footprint['hardware_co2'] = round(footprint.get('shopping', 0) + footprint.get('travel', 0), 2)
    footprint['total_co2'] = round(footprint['appliance_co2'] + footprint['hardware_co2'], 2)

    # Get recent activities (fetch then sort in Python to avoid composite index)
    activities_ref = db.collection('activities').where('user_id', '==', user_id).stream()
    all_acts = []
    for doc in activities_ref:
        a = doc.to_dict()
        a['id'] = doc.id
        all_acts.append(a)
    activities = sorted(all_acts, key=lambda x: x.get('created_at', ''), reverse=True)[:50]

    # Get user stats (points, streak)
    stats_doc = db.collection('user_stats').document(user_id).get()
    stats = stats_doc.to_dict() if stats_doc.exists else {'points': 0, 'streak': 0}

    return render_template("dashboard.html", user=user, impact=impact, footprint=footprint, activities=activities, stats=stats)

@app.route("/calculator", methods=["GET", "POST"])
@login_required
def carbon_calculator():
    if request.method == "POST":
        user_id = session["user_id"]
        
        # New modern calculator format
        appliance_co2 = request.form.get("appliance_co2")
        hardware_co2 = request.form.get("hardware_co2")
        
        if appliance_co2 and hardware_co2:
            appliance_co2 = float(appliance_co2)
            hardware_co2 = float(hardware_co2)
            total = appliance_co2 + hardware_co2
            
            db = get_db()
            db.collection('user_footprint').document(user_id).set({
                'user_id': user_id,
                'appliance_co2': appliance_co2,
                'hardware_co2': hardware_co2,
                'total_co2': total
            }, merge=True)
        else:
            # Fallback for old properties if needed
            dist = float(request.form.get("distance", 0))
            elec = float(request.form.get("electricity", 0))
            food = float(request.form.get("food", 0))
            shop = float(request.form.get("shopping", 0))
            t_type = request.form.get("travel")
            factors = {"car": 0.21, "bike": 0.05, "bus": 0.08, "walk": 0}
            t_co2 = round(dist * factors.get(t_type, 0), 2)
            e_co2 = round(elec * 0.82, 2)
            f_co2 = round(food * 2.7, 2)
            s_co2 = round(shop * 0.01, 2)
            total = t_co2 + e_co2 + f_co2 + s_co2
            
            db = get_db()
            db.collection('user_footprint').document(user_id).set({
                'user_id': user_id,
                'travel': t_co2,
                'energy': e_co2,
                'food': f_co2,
                'shopping': s_co2
            }, merge=True)

        # Add activity
        db.collection('activities').add({
            'user_id': user_id,
            'title': 'Carbon Footprint Calculated',
            'co2': total,
            'created_at': datetime.now().strftime("%Y-%m-%d %H:%M")
        })

        add_points(db, user_id, 10)
        return redirect("/dashboard")
    return render_template("carbon_calculator.html")

@app.route("/leaderboard")
@login_required
def leaderboard():
    db = get_db()
    users_list = []
    stats_docs = db.collection('user_stats').order_by('points', direction=firestore.Query.DESCENDING).stream()

    total_points = 0
    current_user_id = session["user_id"]
    current_user_rank = None
    current_user_points = 0

    for idx, doc in enumerate(stats_docs):
        s = doc.to_dict()
        total_points += s.get('points', 0)

        user_doc = db.collection('users').document(doc.id).get()
        if user_doc.exists:
            u = user_doc.to_dict()
            points = s.get('points', 0)
            streak = s.get('streak', 0)
            users_list.append({
                'id': doc.id,
                'name': u.get('name', 'Unknown'),
                'points': points,
                'streak': streak
            })

            if doc.id == current_user_id:
                current_user_rank = idx + 1
                current_user_points = points

    # Count total registered users (from users collection)
    total_users = len(list(db.collection('users').stream()))

    # Determine points needed to catch the next rank above (if any)
    points_to_next = 0
    if current_user_rank and current_user_rank > 1:
        above = users_list[current_user_rank - 2]
        points_to_next = max(0, above.get('points', 0) - current_user_points)

    return render_template(
        "leaderboard.html",
        leaderboard=users_list,
        current_user=current_user_id,
        total_users=total_users,
        total_points=total_points,
        current_user_rank=current_user_rank,
        current_user_points=current_user_points,
        points_to_next=points_to_next
    )

@app.route("/redeem-points")
@login_required
def redeem_points():
    user_id = session["user_id"]
    db = get_db()
    stats_doc = db.collection('user_stats').document(user_id).get()
    points = stats_doc.to_dict().get('points', 0) if stats_doc.exists else 0

    redeemed_docs = db.collection('redeemed_rewards').where('user_id', '==', user_id).stream()
    redeemed = [r.to_dict()['reward_name'] for r in redeemed_docs]

    rewards = [{"name": "Plant a Tree", "cost": 50}, {"name": "EcoTrack Badge", "cost": 100}, {"name": "Eco-Friendly Sticker", "cost": 30}]
    return render_template("redeem_points.html", rewards=rewards, points=points, redeemed=redeemed)

@app.route("/redeem/<reward>/<int:cost>", methods=["POST"])
@login_required
def redeem_reward(reward, cost):
    user_id = session["user_id"]
    db = get_db()
    stats_ref = db.collection('user_stats').document(user_id)
    stats_doc = stats_ref.get()

    if stats_doc.exists and stats_doc.to_dict().get('points', 0) >= cost:
        current_points = stats_doc.to_dict()['points']
        stats_ref.update({'points': current_points - cost})

        db.collection('redeemed_rewards').add({
            'user_id': user_id,
            'reward_name': reward,
            'cost': cost,
            'redeemed_at': datetime.now().strftime("%Y-%m-%d %H:%M")
        })

        if reward == "Plant a Tree":
            impact_ref = db.collection('user_impact').document(user_id)
            impact_doc = impact_ref.get()
            if impact_doc.exists:
                data = impact_doc.to_dict()
                trees = data.get('trees_planted', 0)
                co2_s = data.get('co2_saved', 0)
                water_s = data.get('water_saved', 0)
                impact_ref.update({
                    'trees_planted': trees + 1,
                    'co2_saved': co2_s + 21,
                    'water_saved': water_s + 15
                })
            else:
                impact_ref.set({
                    'trees_planted': 1,
                    'co2_saved': 21,
                    'water_saved': 15,
                    'user_id': user_id
                })
                
            db.collection('activities').add({
                'user_id': user_id,
                'title': 'Planted a Tree! (+21kg CO₂ saved)',
                'co2': 0,
                'created_at': datetime.now().strftime("%Y-%m-%d %H:%M")
            })
    return redirect("/redeem-points")

# ---------- ACTIVITY TRACKING ----------

@app.route("/activity-tracking", methods=["GET", "POST"])
@login_required
def activity_tracking():
    user_id = session["user_id"]
    db = get_db()

    if request.method == "POST":
        category = request.form["category"]
        value = float(request.form["value"])
        factors = {
            "Commute": 0.21, "Energy": 0.82,
            "Water": 0.05, "Recycling": -0.3
        }
        co2 = value * factors.get(category, 0)

        db.collection('activities').add({
            'user_id': user_id,
            'title': category,
            'co2': co2,
            'created_at': datetime.now().strftime("%Y-%m-%d %H:%M")
        })

        points = calculate_reward_points(category, co2)
        add_points(db, user_id, points)

    # LINE CHART DATA (fetch then sort in Python to avoid composite index)
    rows_ref = db.collection('activities').where('user_id', '==', user_id).stream()
    all_activities = []
    for doc in rows_ref:
        a = doc.to_dict()
        a['id'] = doc.id
        all_activities.append(a)
    all_activities = sorted(all_activities, key=lambda x: x.get('created_at', ''), reverse=True)[:50]

    # Group by date for chart
    date_totals = {}
    for a in all_activities:
        d = a['created_at'][:10] if a.get('created_at') else 'Unknown'
        date_totals[d] = date_totals.get(d, 0) + a.get('co2', 0)

    sorted_dates = sorted(date_totals.keys())[-7:]
    labels = sorted_dates
    values = [round(date_totals[d], 2) for d in sorted_dates]

    # Category-wise data
    cat_totals = {}
    for a in all_activities:
        cat = a.get('title', 'Other')
        cat_totals[cat] = cat_totals.get(cat, 0) + a.get('co2', 0)

    cat_labels = list(cat_totals.keys())
    cat_values = [round(v, 2) for v in cat_totals.values()]

    # ECO SCORE
    total_co2 = sum(values) if values else 0
    eco_score = max(0, 100 - int(total_co2))

    # STREAK
    stats_doc = db.collection('user_stats').document(user_id).get()
    stats = stats_doc.to_dict() if stats_doc.exists else {}
    streak = stats.get('streak', 0)
    points = stats.get('points', 0)

    # Format activities for display
    activities = []
    for a in all_activities:
        activities.append({
            'id': a['id'],
            'category': a.get('title', 'Other'),
            'value': a.get('co2', 0),
            'created_at': a.get('created_at', '')
        })

    return render_template(
        "activity_tracking.html",
        labels=labels,
        values=values,
        cat_labels=cat_labels,
        cat_values=cat_values,
        activities=activities,
        eco_score=eco_score,
        streak=streak,
        points=points
    )

# ---------- DELETE ACTIVITY ----------
@app.route("/activity/delete/<id>")
@login_required
def delete_activity(id):
    user_id = session["user_id"]
    db = get_db()
    doc_ref = db.collection('activities').document(id)
    doc = doc_ref.get()
    if doc.exists and doc.to_dict().get('user_id') == user_id:
        doc_ref.delete()
    return redirect("/activity-tracking")

# ---------- EDIT ACTIVITY ----------
@app.route("/activity/edit/<id>", methods=["GET", "POST"])
@login_required
def edit_activity(id):
    user_id = session["user_id"]
    db = get_db()
    doc_ref = db.collection('activities').document(id)
    doc = doc_ref.get()

    if not doc.exists or doc.to_dict().get('user_id') != user_id:
        return redirect("/activity-tracking")

    activity = doc.to_dict()
    activity['id'] = doc.id

    if request.method == "POST":
        category = request.form["category"]
        value = float(request.form["value"])
        factors = {
            "Commute": 0.21, "Energy": 0.82,
            "Water": 0.05, "Recycling": -0.3
        }
        new_co2 = value * factors.get(category, 0)
        doc_ref.update({'title': category, 'co2': new_co2})
        points = calculate_reward_points(category, new_co2)
        add_points(db, user_id, points)
        return redirect("/activity-tracking")

    return render_template("edit_activity.html", activity=activity)

@app.route("/gamified-challenges")
@login_required
def gamified_challenges():
    user_id = session["user_id"]
    init_user_challenges(user_id)
    db = get_db()
    challenges_ref = db.collection('challenge_progress').where('user_id', '==', user_id).stream()
    challenges = []
    for doc in challenges_ref:
        c = doc.to_dict()
        c['id'] = doc.id
        challenges.append(c)
    return render_template("gamified_challenges.html", challenges=challenges)

@app.route("/update-challenge/<cid>", methods=["POST"])
@login_required
def update_challenge(cid):
    user_id = session["user_id"]
    db = get_db()
    doc_ref = db.collection('challenge_progress').document(cid)
    doc = doc_ref.get()
    if doc.exists:
        ch = doc.to_dict()
        if ch.get('user_id') == user_id and not ch.get('completed'):
            prog = ch.get('progress', 0) + 1
            comp = 1 if prog >= ch.get('target', 0) else 0
            doc_ref.update({
                'progress': prog,
                'completed': comp,
                'last_updated': date.today().isoformat()
            })
            if comp:
                add_points(db, user_id, 20)
    return redirect("/gamified-challenges")

# ---------- COMMUNITY HUB ROUTES ----------

@app.route("/community")
@login_required
def community():
    user_id = session["user_id"]
    db = get_db()
    
    # Counts for sidebar
    user_posts_count = len(list(db.collection('community_posts').where('user_id', '==', user_id).stream()))
    user_events_joined = len(list(db.collection('community_events').where('participants', 'array_contains', user_id).stream()))

    posts_ref = db.collection('community_posts').order_by('created_at', direction=firestore.Query.DESCENDING).stream()
    posts = []
    for doc in posts_ref:
        p = doc.to_dict()
        p['id'] = doc.id
        # Get author name
        user_doc = db.collection('users').document(p.get('user_id', '')).get()
        p['author'] = user_doc.to_dict().get('name', 'Unknown') if user_doc.exists else 'Unknown'
        posts.append(p)

    comments_ref = db.collection('community_comments').stream()
    all_comments = []
    for doc in comments_ref:
        c = doc.to_dict()
        c['id'] = doc.id
        user_doc = db.collection('users').document(c.get('user_id', '')).get()
        c['author'] = user_doc.to_dict().get('name', 'Unknown') if user_doc.exists else 'Unknown'
        all_comments.append(c)

    return render_template("community.html", posts=posts, comments=all_comments, user_posts_count=user_posts_count, user_events_joined=user_events_joined)

@app.route("/add_post", methods=["POST"])
@login_required
def add_post():
    content = request.form.get("content")
    user_id = session["user_id"]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    image_filename = None

    if 'image' in request.files:
        file = request.files['image']
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            unique_filename = f"{user_id}_{int(datetime.now().timestamp())}_{filename}"
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_filename))
            image_filename = unique_filename

    db = get_db()
    db.collection('community_posts').add({
        'user_id': user_id,
        'content': content,
        'image_url': image_filename,
        'likes': 0,
        'created_at': now
    })
    
    db.collection('activities').add({
        'user_id': user_id,
        'title': 'Posted in Community Discussions',
        'co2': 0,
        'created_at': now
    })
    return redirect("/community")

@app.route("/add_comment/<post_id>", methods=["POST"])
@login_required
def add_comment(post_id):
    comment_text = request.form.get("comment")
    user_id = session["user_id"]
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    db = get_db()
    db.collection('community_comments').add({
        'post_id': post_id,
        'user_id': user_id,
        'comment': comment_text,
        'created_at': now
    })
    db.collection('activities').add({
        'user_id': user_id,
        'title': 'Replied to a Community Post',
        'co2': 0,
        'created_at': now
    })
    return redirect("/community")

@app.route("/community/events")
@login_required
def community_events():
    user_id = session["user_id"]
    db = get_db()
    
    # Counts for sidebar
    user_posts_count = len(list(db.collection('community_posts').where('user_id', '==', user_id).stream()))
    user_events_joined = len(list(db.collection('community_events').where('participants', 'array_contains', user_id).stream()))

    events_ref = db.collection('community_events').stream()
    events = []
    for doc in events_ref:
        e = doc.to_dict()
        e['id'] = doc.id
        # Flag if current user has joined
        e['has_joined'] = user_id in e.get('participants', [])
        # Flag if current user is creator
        e['is_creator'] = e.get('creator_id') == user_id
        events.append(e)
    return render_template("community_events.html", events=events, user_posts_count=user_posts_count, user_events_joined=user_events_joined)

@app.route("/create_event", methods=["POST"])
@login_required
def create_event():
    db = get_db()
    title = request.form.get("title")
    db.collection('community_events').add({
        'creator_id': session["user_id"],
        'title': title,
        'description': request.form.get("description"),
        'event_date': request.form.get("date"),
        'event_time': request.form.get("time"),
        'joined_count': 0,
        'participants': []
    })
    db.collection('activities').add({
        'user_id': session["user_id"],
        'title': f"Created Event: {title}",
        'co2': 0,
        'created_at': datetime.now().strftime("%Y-%m-%d %H:%M")
    })
    return redirect("/community/events")

@app.route("/join_event/<event_id>", methods=["POST"])
@login_required
def join_event(event_id):
    user_id = session["user_id"]
    db = get_db()
    doc_ref = db.collection('community_events').document(event_id)
    doc = doc_ref.get()
    if doc.exists:
        data = doc.to_dict()
        parts = data.get('participants', [])
        if user_id not in parts:
            parts.append(user_id)
            doc_ref.update({'joined_count': len(parts), 'participants': parts})
            
            db.collection('activities').add({
                'user_id': user_id,
                'title': f"Joined Event: {data.get('title', 'Unknown')}",
                'co2': 0,
                'created_at': datetime.now().strftime("%Y-%m-%d %H:%M")
            })
    return redirect("/community/events")

@app.route("/delete_event/<event_id>", methods=["POST"])
@login_required
def delete_event(event_id):
    user_id = session["user_id"]
    db = get_db()
    doc_ref = db.collection('community_events').document(event_id)
    doc = doc_ref.get()
    if doc.exists and doc.to_dict().get("creator_id") == user_id:
        doc_ref.delete()
    return redirect("/community/events")

@app.route("/eco-tips")
@login_required
def eco_tips():
    user_id = session["user_id"]
    db = get_db()
    
    # Counts for sidebar
    user_posts_count = len(list(db.collection('community_posts').where('user_id', '==', user_id).stream()))
    user_events_joined = len(list(db.collection('community_events').where('participants', 'array_contains', user_id).stream()))

    prompt = "Give me 5 unique, highly actionable and modern eco-friendly tips or 'eco hacks' that anyone can easily apply in their daily life to save energy, reduce carbon footprint, or live more sustainably. Format the response strictly as a JSON array of 5 strings. Do not include markdown or anything else."
    
    try:
        payload = {"contents": [{"parts": [{"text": prompt}]}]}
        res = requests.post(GEMINI_URL, json=payload, timeout=15)
        raw = res.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        
        # Clean up markdown
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
        if raw.endswith("```"):
            raw = raw[:-3].strip()
        if raw.startswith("json"):
            raw = raw[4:].strip()
            
        tips = json.loads(raw)
    except Exception as e:
        print(f"Gemini API error for tips: {e}")
        tips = [
            "Opt for reusable grocery bags instead of single-use plastics.",
            "Unplug electronics when not in use to avoid 'vampire' energy drain.",
            "Incorporate at least one plant-based meal into your week.",
            "Set your thermostat a couple of degrees lower in winter to save significant energy.",
            "Use cold water for laundry whenever possible to reduce heating costs."
        ]
        
    return render_template("eco_tips.html", tips=tips, user_posts_count=user_posts_count, user_events_joined=user_events_joined)

@app.route("/earth-view")
@login_required
def earth_view():
    user_id = session["user_id"]
    db = get_db()
    impact_doc = db.collection('user_impact').document(user_id).get()
    impact = impact_doc.to_dict() if impact_doc.exists else {'co2_saved': 0, 'trees_planted': 0, 'water_saved': 0}
    return render_template("earth_view.html", impact=impact)

# ---------- GEMINI AI SETUP ----------
# ⚠️ REPLACE THIS with your own Gemini API key from https://aistudio.google.com/apikey
GEMINI_API_KEY = "AIzaSyBgVO16VSH6UMlQ9r8__cAWz8B9EFK1u70"
GEMINI_URL = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key={GEMINI_API_KEY}"

import random

def get_fallback_data(lat, lon, region):
    """Fallback data generator if Gemini hits a rate limit"""
    aqi = random.randint(1, 4)
    labels = {1: "Good", 2: "Fair", 3: "Moderate", 4: "Poor", 5: "Very Poor"}
    return {
        "aqi": aqi,
        "aqi_label": labels[aqi],
        "co": round(random.uniform(200, 800), 1),
        "pm2_5": round(random.uniform(5, 50), 1),
        "pm10": round(random.uniform(10, 80), 1),
        "no2": round(random.uniform(5, 40), 1),
        "so2": round(random.uniform(2, 20), 1),
        "predicted_aqi": max(1, min(5, aqi + random.choice([-1, 0, 1]))),
        "ai_insight": f"Simulated Insight for {region}: Due to API rate limits, this is simulated data. Conditions appear relatively stable.",
        "forecast": [
            {"hour": f"+{i*3}h", "aqi": max(1, min(5, aqi + random.choice([-1, 0, 1]))), "label": labels[max(1, min(5, aqi + random.choice([-1, 0, 1])))]} for i in range(8)
        ]
    }

@app.route("/api/air-quality")
def air_quality():
    lat = request.args.get("lat", "0")
    lon = request.args.get("lon", "0")
    region = request.args.get("region", "Unknown")

    prompt = f"""You are an environmental data AI. Given the coordinates ({lat}, {lon}) in the region "{region}",
provide realistic current environmental/air quality data for this specific region.

Return ONLY a valid JSON object with NO extra text, NO markdown formatting, NO code blocks, just pure JSON:
{{
  "aqi": <integer 1-5, where 1=Good, 2=Fair, 3=Moderate, 4=Poor, 5=Very Poor>,
  "aqi_label": "<one of: Good, Fair, Moderate, Poor, Very Poor>",
  "co": <float, CO in microg/m3, typical range 200-2000>,
  "pm2_5": <float, PM2.5 in microg/m3, typical range 5-100>,
  "pm10": <float, PM10 in microg/m3, typical range 10-200>,
  "no2": <float, NO2 in microg/m3, typical range 5-80>,
  "so2": <float, SO2 in microg/m3, typical range 2-50>,
  "predicted_aqi": <integer 1-5, predicted AQI for next 24 hours>,
  "ai_insight": "<2-3 sentence AI climate prediction for this specific region for the next 24 hours, mentioning the region name, weather patterns, and pollution outlook>",
  "forecast": [
    {{"hour": "+0h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+3h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+6h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+9h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+12h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+15h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+18h", "aqi": <int>, "label": "<label>"}},
    {{"hour": "+21h", "aqi": <int>, "label": "<label>"}}
  ]
}}

Use realistic values based on known environmental conditions of this region. If it's an ocean region, use clean air values (AQI 1-2). For industrial cities, use higher values. Be accurate to the region's known pollution profile."""

    try:
        payload = {
            "contents": [{
                "parts": [{"text": prompt}]
            }]
        }
        res = requests.post(GEMINI_URL, json=payload, timeout=15)
        res_json = res.json()

        if "error" in res_json:
            err_msg = res_json["error"].get("message", "Unknown Gemini API error")
            print(f"Gemini API error: {err_msg}")
            # Fallback to generated data on quota/error
            return jsonify({"success": True, "data": get_fallback_data(lat, lon, region), "note": "Using fallback data due to API error."})

        # Extract text from Gemini response
        raw = res_json["candidates"][0]["content"]["parts"][0]["text"].strip()

        # Clean up any markdown code block wrappers
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1] if "\n" in raw else raw[3:]
        if raw.endswith("```"):
            raw = raw[:-3].strip()
        if raw.startswith("json"):
            raw = raw[4:].strip()

        data = json.loads(raw)
        return jsonify({"success": True, "data": data})
    except json.JSONDecodeError as e:
        print(f"Gemini JSON parse error: {e}")
        return jsonify({"success": True, "data": get_fallback_data(lat, lon, region)})
    except Exception as e:
        print(f"Gemini API Exception: {e}")
        return jsonify({"success": True, "data": get_fallback_data(lat, lon, region)})

# ---------- AUTH WITH FIREBASE GOOGLE SIGN-IN ----------

@app.route("/auth/google-callback", methods=["POST"])
def google_callback():
    """Verify Firebase ID token from Google Sign-In and create/login user"""
    data = request.get_json()
    id_token = data.get("idToken")
    
    try:
        # Verify the Firebase ID token
        decoded_token = firebase_auth.verify_id_token(id_token)
        uid = decoded_token['uid']
        email = decoded_token.get('email', '')
        name = decoded_token.get('name', email.split('@')[0])
        photo_url = decoded_token.get('picture', '')

        db = get_db()
        user_ref = db.collection('users').document(uid)
        user_doc = user_ref.get()

        if not user_doc.exists:
            # New user - create profile
            user_ref.set({
                'name': name,
                'email': email,
                'photo_url': photo_url,
                'city': '',
                'state': '',
                'country': '',
                'created_at': datetime.now().strftime("%Y-%m-%d %H:%M")
            })
            # Initialize impact, footprint, stats
            db.collection('user_impact').document(uid).set({
                'user_id': uid,
                'co2_saved': 0,
                'trees_planted': 0,
                'water_saved': 0
            })
            db.collection('user_footprint').document(uid).set({
                'user_id': uid,
                'travel': 0,
                'energy': 0,
                'food': 0,
                'shopping': 0
            })
            db.collection('user_stats').document(uid).set({
                'user_id': uid,
                'points': 0,
                'streak': 0,
                'last_activity': None
            })
        else:
            # Update photo_url in case it changed
            user_ref.update({'photo_url': photo_url})

        # Set session
        session["user_id"] = uid
        session["user_name"] = name
        session["user_photo"] = photo_url

        return jsonify({"success": True, "redirect": "/dashboard"})
    except Exception as e:
        print(f"Auth error: {e}")
        return jsonify({"success": False, "error": str(e)}), 401

@app.route("/login")
def login():
    return render_template("login.html", firebase_config=FIREBASE_WEB_CONFIG)

@app.route("/signup")
def signup():
    return redirect("/login")

@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    user_id = session["user_id"]
    db = get_db()
    
    if request.method == "POST":
        action = request.form.get("action", "save")
        
        if action == "delete_photo":
            db.collection('users').document(user_id).update({
                'photo_url': ''
            })
            session["user_photo"] = ""
        else:
            updated_data = {
                'name': request.form.get("name", ""),
                'city': request.form.get("city", ""),
                'state': request.form.get("state", ""),
                'country': request.form.get("country", "")
            }
            
            if 'photo' in request.files:
                file = request.files['photo']
                if file and allowed_file(file.filename):
                    filename = secure_filename(file.filename)
                    unique_filename = f"avatar_{user_id}_{int(datetime.now().timestamp())}_{filename}"
                    file.save(os.path.join(app.config['UPLOAD_FOLDER'], unique_filename))
                    photo_url = url_for('static', filename='uploads/' + unique_filename)
                    updated_data['photo_url'] = photo_url
                    session["user_photo"] = photo_url

            db.collection('users').document(user_id).update(updated_data)
            if updated_data['name']:
                session["user_name"] = updated_data['name']
    
    user_doc = db.collection('users').document(user_id).get()
    user = user_doc.to_dict() if user_doc.exists else {}
    return render_template("profile.html", user=user)

@app.route("/about")
def about(): return render_template("about.html")

@app.route("/contact")
def contact(): return render_template("contact.html")

@app.route("/how-it-works")
def how_it_works(): return render_template("how-it-works.html")

@app.route("/logout")
def logout():
    session.clear()
    return redirect("/login")

if __name__ == "__main__":
    app.run(debug=True)