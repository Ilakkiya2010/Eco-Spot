"""EcoSpot - civic waste reporting & cleanup platform.
Run:  pip install flask && python app.py   ->  http://localhost:5000
Data is in-memory (resets on restart). Demo login = pick an account.
"""
import copy
import os
import re
from urllib.parse import quote
from datetime import datetime, timedelta
from math import radians, sin, cos, asin, sqrt
from flask import Flask, jsonify, request, session, abort, send_file

app = Flask(__name__)
app.secret_key = "ecospot-dev-key"
RADIUS_M = 100
LOCK_WEEKS = 26

USERS = {
    "asha": {"name": "Asha Nair", "role": "citizen"},
    "ravi": {"name": "Ravi Menon", "role": "citizen"},
    "meera": {"name": "Meera Iyer (Sanitary Officer)", "role": "authority"},
    "green": {"name": "GreenHands Youth Group", "role": "volunteer"},
    # Professional account: same capabilities as a volunteer account, labelled "Professional Team" in the UI.
    "tom": {"name": "CityClean Professional Team", "role": "volunteer", "kind": "professional"},
}
PRO_TEAMS = ["CityClean Heavy Unit", "BioSafe Medical Waste Team", "Metro Debris Haulers"]


def iso(days=0, hours=0):
    return (datetime.now() - timedelta(days=days, hours=hours)).isoformat(timespec="minutes")


def rep(by, role, note, d=0, h=0):
    return {"by": by, "role": role, "note": note, "time": iso(d, h), "photos": []}


def weeks_mon(h):
    """Weeks of clean monitoring. A dev/demo override (demo_weeks) wins when set."""
    if h.get("demo_weeks") is not None:
        return h["demo_weeks"]
    streak = 0
    for l in reversed(h["cctv"]["log"]):
        if not l["clean"]:
            break
        streak += 1
    since = 0
    if h["monitored_since"]:
        since = (datetime.now() - datetime.fromisoformat(h["monitored_since"])).days // 7
    return max(streak, since)


HOTSPOTS = [
    {"id": 1, "lat": 12.9716, "lng": 77.5946, "address": "Market Road, near Gate 2", "status": "reported",
     "scale": "small", "types": ["Domestic/Household", "Plastic"], "route": None, "team": None, "claimed": [],
     "upvotes": ["ravi"], "after_photo": None, "cleaned_at": None, "monitored_since": None,
     "reports": [rep("Asha Nair", "citizen", "Bags piled up beside the bus stop.", 1),
                 rep("Ravi Menon", "citizen", "Same spot, getting worse. Smells bad.", 0, 5),
                 rep("Anonymous Walker", "citizen", "Stray dogs tearing bags open.", 0, 2)]},
    {"id": 2, "lat": 12.9784, "lng": 77.6408, "address": "Lakeside Park, north gate", "status": "assigned",
     "scale": "small", "types": ["Plastic", "Organic"], "route": "volunteer", "team": None, "claimed": [],
     "upvotes": [], "after_photo": None, "cleaned_at": None, "monitored_since": None,
     "reports": [rep("Ravi Menon", "citizen", "Picnic waste left near the pond.", 2)]},
    {"id": 3, "lat": 12.9352, "lng": 77.6245, "address": "Industrial Estate Rd, Plot 14", "status": "assigned",
     "scale": "large", "types": ["Industrial", "Medical/Hazardous"], "route": "pro", "team": "BioSafe Medical Waste Team",
     "claimed": [], "upvotes": ["asha", "ravi"], "after_photo": None, "cleaned_at": None, "monitored_since": None,
     "reports": [rep("Asha Nair", "citizen", "Drums and syringes dumped overnight.", 3),
                 rep("CityClean Professional Team", "volunteer", "Hazard - did not touch.", 2)]},
    {"id": 4, "lat": 12.9250, "lng": 77.5938, "address": "St. Mary's School gate, 4th Cross", "status": "cleaned",
     "scale": "small", "types": ["Domestic/Household"], "route": "volunteer", "team": None, "claimed": [{"user": "green", "crew": 12}],
     "upvotes": ["asha"], "after_photo": None, "cleaned_at": iso(1), "monitored_since": None,
     "reports": [rep("Asha Nair", "citizen", "Dumped near school gate, recurring every morning.", 6)]},
    {"id": 5, "lat": 12.9610, "lng": 77.6050, "address": "Temple Street junction", "status": "monitored",
     "scale": "large", "types": ["Construction Debris"], "route": "pro", "team": "Metro Debris Haulers", "claimed": [],
     "upvotes": [], "after_photo": None, "cleaned_at": iso(75), "monitored_since": iso(70),
     "reports": [rep("Ravi Menon", "citizen", "Rubble blocking the drain.", 90)]},
]
NEXT = {"id": 6}


def svg(c1, c2, label, w=300, h=400):
    s = (f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}'><defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
         f"<stop offset='0' stop-color='{c1}'/><stop offset='1' stop-color='{c2}'/></linearGradient></defs><rect width='100%' height='100%' fill='url(#g)'/>"
         f"<text x='50%' y='50%' text-anchor='middle' font-family='sans-serif' font-size='20' fill='white'>{label}</text></svg>")
    return "data:image/svg+xml," + quote(s)


DEFAULTS = {"clues": [], "ident": {k: {"done": False, "before": None, "after": None} for k in ("frame", "kolam", "mirror", "qr")},
            "findings": [], "fixes": [], "resolved": False, "cctv": {"requested": False, "mode": None, "log": []}, "onboard": [], "crowd": [],
            "cleanup": None,       # volunteer after-cleanup proof + officer verification {notes,by,crew,time,verify,feedback,...}
            "demo_weeks": None,    # dev/demo override for weeks monitored (None = use real data)
            "address_ta": "",      # Tamil address
            "img_folder": None,    # subfolder inside ./NIAT Images/ for seeded spots
            "sample_after": None}  # URL of the sample "cleaned" photo for seeded spots


def defaults(h):
    for k, v in DEFAULTS.items():
        h.setdefault(k, copy.deepcopy(v))


for _h in HOTSPOTS:
    defaults(_h)

# ---------------------------------------------------------------------------
# Local images: ./NIAT Images/<subfolder>/{complaint1,complaint2,complaint3,cleaned}.(jpg|jpeg|png|webp)
# ---------------------------------------------------------------------------
IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp")
IMG_NAMES = ("complaint1", "complaint2", "complaint3", "cleaned")
IMG_ROOTS = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "NIAT Images"),
             os.path.join(os.getcwd(), "NIAT Images")]
# hotspot id -> subfolder name inside "NIAT Images". Edit the right-hand side if your folders are named differently.
LOCATION_FOLDERS = {1: "Market Road, near Gate 2",
                    3: "Industrial Estate Rd, Plot 14",
                    2: "Lakeside Park, north gate",
                    5: "Temple Street junction",
                    4: "St. Mary's School gate, 4th Cross"}
ADDRESS_TA = {1: "மார்க்கெட் ரோடு, கேட் 2 அருகில்",
              2: "லேக்சைடு பூங்கா, வடக்கு வாயில்",
              3: "இண்டஸ்ட்ரியல் எஸ்டேட் சாலை, பிளாட் 14",
              4: "செயின்ட் மேரிஸ் பள்ளி வாயில், 4வது குறுக்குத் தெரு",
              5: "கோயில் தெரு சந்திப்பு"}


# ---------------------------------------------------------------------------
# Role walkthrough videos: ./NIAT videos/citizen_guide.mp4, volunteer_guide.mp4, authority_guide.mp4
# (the *_acc names are accepted too). Professional accounts use the volunteer guide.
# ---------------------------------------------------------------------------
VIDEO_ROOTS = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "NIAT videos"),
               os.path.join(os.getcwd(), "NIAT videos")]
VIDEO_EXTS = (".mp4", ".webm", ".mov")
GUIDE_NAMES = {"citizen": ["citizen_guide", "citizen_acc"],
               "volunteer": ["volunteer_guide", "volunteer_acc"],
               "authority": ["authority_guide", "authority_acc"]}


def get_guide_path(role):
    """Path of the guide video for a role inside ./NIAT videos/, or None if it has not been added yet."""
    for root in VIDEO_ROOTS:
        if not os.path.isdir(root):
            continue
        files = os.listdir(root)
        for base in GUIDE_NAMES.get(role, []):
            for f in files:
                n, e = os.path.splitext(f)
                if n.lower() == base and e.lower() in VIDEO_EXTS and os.path.isfile(os.path.join(root, f)):
                    return os.path.join(root, f)
    return None


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _find_folder(subfolder):
    """Exact folder first, then a forgiving match (case / punctuation / spaces ignored)."""
    for root in IMG_ROOTS:
        p = os.path.join(root, subfolder)
        if os.path.isdir(p):
            return p
        if os.path.isdir(root):
            for f in os.listdir(root):
                if os.path.isdir(os.path.join(root, f)) and _norm(f) == _norm(subfolder):
                    return os.path.join(root, f)
    return None


def get_image_path(subfolder, base_name):
    """Return the path of ./NIAT Images/<subfolder>/<base_name>.(jpg|jpeg|png|webp), or None."""
    folder = _find_folder(subfolder)
    if not folder:
        return None
    for ext in IMG_EXTS:
        p = os.path.join(folder, base_name + ext)
        if os.path.isfile(p):
            return p
    for f in os.listdir(folder):  # case-insensitive fallback (e.g. Complaint1.JPG)
        n, e = os.path.splitext(f)
        if n.lower() == base_name.lower() and e.lower() in IMG_EXTS:
            return os.path.join(folder, f)
    return None


def photo_src(hid, folder, name):
    if get_image_path(folder, name):
        return f"/niat/{hid}/{name}"
    return svg("#9ca3af", "#6b7280", f"[missing] {folder} / {name}", 640, 360)


def wire_images(h):
    folder = LOCATION_FOLDERS[h["id"]]
    h["img_folder"] = folder
    h["address_ta"] = ADDRESS_TA[h["id"]]
    h["reports"][0]["photos"] = [{"src": photo_src(h["id"], folder, f"complaint{i}"), "o": "l"} for i in (1, 2, 3)]
    h["sample_after"] = photo_src(h["id"], folder, "cleaned")


for _h in HOTSPOTS:
    wire_images(_h)

# Showcase hotspot (School gate): forensics, canvas, CCTV log, onboarding, crowd reports, transparency card
_g, _o = USERS["green"]["name"], USERS["meera"]["name"]
_h = HOTSPOTS[3]
_h.update(status="monitored", monitored_since=iso(21), after_photo=_h["sample_after"])
_h["cleanup"] = {"notes": "Cleared 14 bags, swept the pavement and washed the wall.", "by": _g, "crew": 12, "time": iso(21),
                 "verify": "approved", "feedback": "", "reviewed_by": _o, "reviewed_at": iso(20)}
# Lifecycle spread of the 5 sample spots: Market=Reported, Lakeside=Assigned, Industrial=Cleaned,
# Temple Street + St. Mary's=Monitoring.
_i = HOTSPOTS[2]  # Industrial Estate: professional team already cleaned it (awaiting monitoring)
_i.update(status="cleaned", cleaned_at=iso(2), after_photo=_i["sample_after"])
_t = HOTSPOTS[4]  # Temple Street: monitored
_t.update(after_photo=_t["sample_after"])
_h["clues"] = [{"label": "Diapers & kitchen bags", "source": "Residential apartments missing morning collection", "custom": False},
               {"label": "Tiffin leftovers in paper", "source": None, "custom": True}]
_h["ident"]["frame"] = {"done": True, "before": svg("#9ca3af", "#6b7280", "Before: bare wall", 640, 360), "after": svg("#10b981", "#ecfdf5", "After: EcoSpot Green Frame", 640, 360)}
_h["ident"]["mirror"] = {"done": True, "before": None, "after": svg("#6ee7b7", "#d1fae5", "Mirror mounted", 640, 360)}
_h["findings"] = [{"by": _g, "text": "Apartments opposite get pickup at 9:30 AM but residents leave by 8, so bags are dumped around 7:30 AM.", "time": iso(12)}]
_h["fixes"] = [{"text": "Adjust morning collection route to reach 4th Cross by 7:00 AM", "by": _o, "done": True, "time": iso(10)},
               {"text": "Install a 240L covered bin at the gate", "by": _o, "done": False, "time": iso(9)}]
_h["cctv"] = {"requested": True, "mode": "existing", "log": [
    {"week": 1, "note": "Zero new dumps", "clean": True, "by": _g, "time": iso(14)},
    {"week": 2, "note": "Clean, planter watered", "clean": True, "by": _g, "time": iso(7)},
    {"week": 3, "note": "Clean", "clean": True, "by": _g, "time": iso(1)}]}
_h["onboard"] = [{"by": _g, "households": 18, "shops": 4, "notes": "Shared the new bin map and pickup time.", "time": iso(8)}]
_h["crowd"] = [{"reasons": ["Truck timing doesn't match", "No dustbin nearby"], "who_when": "Apartment residents, around 7:30 AM", "time": iso(11)},
               {"reasons": ["Street is dark/unmonitored"], "who_when": "", "time": iso(10)}]


def dist_m(a, b, c, d):
    p = radians
    h = sin(p(c - a) / 2) ** 2 + cos(p(a)) * cos(p(c)) * sin(p(d - b) / 2) ** 2
    return 2 * 6371000 * asin(sqrt(h))


def me():
    return USERS.get(session.get("uid"))


def need(*roles):
    u = me()
    return u if u and u["role"] in roles else None


def find(i):
    return next((h for h in HOTSPOTS if h["id"] == i), None)


def bad(m, c=400):
    return jsonify(error=m), c


@app.get("/niat/<int:hid>/<name>")
def niat_image(hid, name):
    h = find(hid)
    if not h or not h.get("img_folder") or name not in IMG_NAMES:
        abort(404)
    p = get_image_path(h["img_folder"], name)
    if not p:
        abort(404)
    return send_file(p, max_age=3600)


@app.get("/guide-video/<role>")
def guide_video(role):
    p = get_guide_path(role) if role in GUIDE_NAMES else None
    if not p:
        abort(404)
    return send_file(p, conditional=True, max_age=3600)


@app.get("/api/guides")
def guides():
    return jsonify({r: {"exists": bool(get_guide_path(r)), "file": GUIDE_NAMES[r][0] + ".mp4"} for r in GUIDE_NAMES})


@app.get("/api/users")
def users():
    return jsonify([{"id": k, **v} for k, v in USERS.items()])


@app.post("/api/login")
def login():
    uid = (request.json or {}).get("id")
    if uid in USERS:
        session["uid"] = uid
    else:
        session.pop("uid", None)
    return me_()


@app.get("/api/me")
def me_():
    u = me()
    return jsonify({"id": session.get("uid"), **u} if u else {})


@app.get("/api/hotspots")
def hotspots():
    return jsonify({"hotspots": [{**h, "weeks": weeks_mon(h)} for h in HOTSPOTS], "teams": PRO_TEAMS, "now": iso()})


@app.post("/api/reports")
def new_report():
    u = need("citizen", "authority", "volunteer")
    if not u:
        return jsonify(error="login"), 401
    d = request.json
    lat, lng, addr = d.get("lat"), d.get("lng"), (d.get("address") or "").strip()
    if lat is None and not addr:
        return jsonify(error="Add a GPS location or an address/landmark."), 400
    if not d.get("types"):
        return jsonify(error="Select at least one waste type."), 400
    ph = [{"src": p["src"], "o": "l" if p.get("o") == "l" else "p"} for p in d.get("photos", []) if p.get("src")]
    if not 3 <= len(ph) <= 4:
        return jsonify(error="Please upload 3 to 4 photos."), 400
    r = {"by": u["name"], "role": u["role"], "note": d.get("notes", ""), "time": iso(), "photos": ph}
    match = None
    for h in HOTSPOTS:
        if lat is not None and h["lat"] is not None and dist_m(lat, lng, h["lat"], h["lng"]) <= RADIUS_M:
            match = h
        elif lat is None and addr and h["address"].lower() == addr.lower():
            match = h
        if match:
            break
    if match:
        match["reports"].append(r)
        match["types"] = sorted(set(match["types"]) | set(d["types"]))
        if d["scale"] == "large":
            match["scale"] = "large"
        if match["status"] in ("cleaned", "monitored"):  # dumping recurred -> reopen
            match.update(status="reported", route=None, team=None, claimed=[], cleaned_at=None, monitored_since=None,
                         cleanup=None, after_photo=None, resolved=False, demo_weeks=None)
        return jsonify(ok=True, merged=True, id=match["id"])
    h = {"id": NEXT["id"], "lat": lat, "lng": lng, "address": addr or f"GPS {lat:.4f}, {lng:.4f}",
         "address_ta": (d.get("address_ta") or "").strip()[:200],
         "status": "reported", "scale": d["scale"], "types": d["types"], "route": None, "team": None, "claimed": [],
         "upvotes": [], "after_photo": None, "cleaned_at": None, "monitored_since": None, "reports": [r]}
    defaults(h)
    NEXT["id"] += 1
    HOTSPOTS.insert(0, h)
    return jsonify(ok=True, merged=False, id=h["id"])


@app.post("/api/hotspots/<int:i>/upvote")
def upvote(i):
    h, uid = find(i), session.get("uid")
    if not (h and need("citizen")):
        return jsonify(error="forbidden"), 403
    if uid not in h["upvotes"]:
        h["upvotes"].append(uid)
    return jsonify(ok=True)


@app.post("/api/hotspots/<int:i>/route")
def route(i):
    h, d = find(i), request.json
    if not (h and need("authority")):
        return jsonify(error="forbidden"), 403
    h["route"] = d["route"]
    h["team"] = d.get("team") if d["route"] == "pro" else None
    h["status"] = "assigned"
    return jsonify(ok=True)


@app.post("/api/hotspots/<int:i>/status")
def status(i):
    h, s = find(i), request.json.get("status")
    if not (h and need("authority")):
        return jsonify(error="forbidden"), 403
    if s not in ("reported", "assigned", "cleaned", "monitored"):
        return bad("Unknown status.")
    if s == "monitored" and h.get("cleanup") and h["cleanup"]["verify"] != "approved":
        return bad("Approve the volunteers' cleanup verification first.")
    h["status"] = s
    if s in ("cleaned", "monitored") and not h.get("after_photo") and h.get("sample_after"):
        h["after_photo"] = h["sample_after"]  # show the spot's matching cleaned image
    if s == "cleaned":
        h["cleaned_at"] = iso()
        if h.get("cleanup"):  # officer marking it cleaned counts as verified
            h["cleanup"].update(verify="approved", reviewed_by=me()["name"], reviewed_at=iso())
    if s == "monitored":
        h["monitored_since"] = iso()
    if s == "reported":
        h.update(route=None, team=None, claimed=[], cleanup=None, after_photo=None)
    return jsonify(ok=True)


@app.post("/api/hotspots/<int:i>/claim")
def claim(i):
    h, uid = find(i), session.get("uid")
    if not (h and need("volunteer")) or h["route"] != "volunteer":
        return jsonify(error="forbidden"), 403
    if not any(c["user"] == uid for c in h["claimed"]):
        h["claimed"].append({"user": uid, "crew": max(1, int(request.json.get("crew", 1)))})
    return jsonify(ok=True)


@app.post("/api/hotspots/<int:i>/complete")
def complete(i):
    h, uid = find(i), session.get("uid")
    if not (h and need("volunteer")) or h["status"] != "assigned":
        return jsonify(error="forbidden"), 403
    mine = next((c for c in h["claimed"] if c["user"] == uid), None)
    if not mine:
        return jsonify(error="forbidden"), 403
    d = request.json or {}
    photo = h.get("sample_after") or d.get("photo")  # seeded spots use their own cleaned image
    if not photo:
        return jsonify(error="An after-cleanup photo is required."), 400
    h.update(after_photo=photo, status="cleaned", cleaned_at=iso(),
             cleanup={"notes": (d.get("notes") or "").strip()[:300], "by": me()["name"], "crew": mine["crew"], "time": iso(),
                      "verify": "pending", "feedback": "", "reviewed_by": None, "reviewed_at": None})
    return jsonify(ok=True)


@app.post("/api/hotspots/<int:i>/w/<act>")
def work(i, act):
    h, u, d = find(i), me(), request.json or {}
    if not (h and u):
        return bad("forbidden", 403)
    vol, off = u["role"] == "volunteer", u["role"] == "authority"
    done = h["status"] in ("cleaned", "monitored")
    t = iso()
    txt = (d.get("text") or "").strip()[:300]
    if act == "crowd":  # anonymous: no name stored
        rs = [x.strip()[:80] for x in d.get("reasons", []) if x.strip()]
        if not rs:
            return bad("Pick at least one reason.")
        h["crowd"].append({"reasons": rs, "who_when": (d.get("who_when") or "")[:200], "time": t})
    elif act == "clue" and vol and done:
        lb = (d.get("label") or "").strip()[:80]
        if d.get("remove"):
            h["clues"] = [c for c in h["clues"] if c["label"] != lb]
        elif lb and not any(c["label"] == lb for c in h["clues"]):
            h["clues"].append({"label": lb, "source": None if d.get("custom") else d.get("source"), "custom": bool(d.get("custom"))})
        elif not lb:
            return bad("Type a clue first.")
    elif act == "ident" and vol and done and d.get("key") in h["ident"]:
        for k in ("done", "before", "after"):
            if k in d:
                h["ident"][d["key"]][k] = d[k]
    elif act == "finding" and vol:
        if not txt:
            return bad("Write a finding first.")
        h["findings"].append({"by": u["name"], "text": txt, "time": t})
    elif act == "fix" and off:
        if not txt:
            return bad("Choose or type a fix.")
        # Auto-tick: assigning a fix immediately marks it as assigned (checked).
        h["fixes"].append({"text": txt, "by": u["name"], "done": True, "time": t})
    elif act == "fixdone" and off and 0 <= int(d["idx"]) < len(h["fixes"]):
        h["fixes"][int(d["idx"])]["done"] = bool(d["done"])
        if not d["done"]:
            h["resolved"] = False
    elif act == "verify" and off and h.get("cleanup") and h["cleanup"]["verify"] == "pending":
        res = d.get("result")
        if res == "approved":
            h["cleanup"].update(verify="approved", feedback="", reviewed_by=u["name"], reviewed_at=t)
        elif res == "revision":
            if not txt:
                return bad("Tell the volunteers what needs to be redone.")
            h["cleanup"].update(verify="revision", feedback=txt, reviewed_by=u["name"], reviewed_at=t)
            h.update(status="assigned", cleaned_at=None)  # volunteers can re-upload
        else:
            return bad("Unknown verification result.")
    elif act == "resolve" and off:
        if d.get("on"):
            wk = weeks_mon(h)
            if not done:
                return bad("The spot must be cleaned and monitored first.")
            if wk < LOCK_WEEKS:
                return bad(f"Unlocks after {LOCK_WEEKS} weeks of clean monitoring - currently Week {wk}/{LOCK_WEEKS}.")
            h["resolved"] = True
        else:
            h["resolved"] = False
    elif act == "demoweeks" and off:  # dev control to test the 26-week unlock
        v = d.get("weeks")
        h["demo_weeks"] = None if v in (None, "") else max(0, min(LOCK_WEEKS, int(v)))
        if h["resolved"] and weeks_mon(h) < LOCK_WEEKS:
            h["resolved"] = False
    elif act == "cctv_req" and vol and done:
        h["cctv"]["requested"] = True
    elif act == "cctv_ok" and off and h["cctv"]["requested"]:
        h["cctv"]["mode"] = d.get("mode") if d.get("mode") in ("existing", "sponsored") else None
    elif act == "weeklog" and vol and h["cctv"]["mode"]:
        h["cctv"]["log"].append({"week": len(h["cctv"]["log"]) + 1, "note": txt or (d.get("note") or "")[:300], "clean": bool(d.get("clean", True)), "by": u["name"], "time": t})
    elif act == "onboard" and vol and h["fixes"]:
        n = lambda k: max(0, int(d.get(k) or 0))
        h["onboard"].append({"by": u["name"], "households": n("households"), "shops": n("shops"), "notes": (d.get("notes") or "")[:300], "time": t})
    else:
        return bad("Not allowed for this role or stage.", 403)
    return jsonify(ok=True)


PAGE = r'''<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>EcoSpot</title>
<style>
:root{--g:#059669;--gd:#065f46;--gl:#ecfdf5;--b:#e5e7eb;--t:#1f2937;--m:#6b7280}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,sans-serif;color:var(--t);background:#f9fafb}
[hidden]{display:none!important}
header{background:#fff;border-bottom:1px solid var(--b);padding:10px 14px;display:flex;justify-content:space-between;align-items:center;position:sticky;top:0;z-index:5}
.logo{font-weight:700;color:var(--gd);font-size:18px}.who{font-size:12px;color:var(--m);text-align:right}
main{max-width:720px;margin:0 auto;padding:14px 14px 80px}
nav{display:flex;gap:6px;margin-bottom:14px;overflow-x:auto}
nav button{flex:1;white-space:nowrap;padding:9px 12px;border:1px solid var(--b);background:#fff;border-radius:999px;font:inherit;color:var(--m)}
nav button.on{background:var(--g);color:#fff;border-color:var(--g)}
.card{background:#fff;border:1px solid var(--b);border-radius:14px;padding:14px;margin-bottom:12px}
.card h3{margin:0 0 2px;font-size:16px}.sub{color:var(--m);font-size:13px}
.card.rv{border:2px solid #14b8a6}.card.rp{border:2px solid #6366f1}
.card.solved{box-shadow:0 0 0 3px #fde68a,0 10px 26px rgba(234,179,8,.28)}
.trophy{background:linear-gradient(90deg,#fde68a,#fbbf24,#fde68a);color:#000;font-weight:800;font-size:17px;text-align:center;padding:10px;border-radius:10px;margin-bottom:10px;letter-spacing:.3px}
.badge{display:inline-block;background:var(--gl);color:var(--gd);border-radius:999px;padding:2px 9px;font-size:12px;margin:6px 4px 0 0}
.badge.warn{background:#fef3c7;color:#92400e}.badge.red{background:#fee2e2;color:#991b1b}
.badge.teal{background:#ccfbf1;color:#0f766e;border:1px solid #14b8a6;font-weight:600}.badge.ind{background:#e0e7ff;color:#3730a3;border:1px solid #6366f1;font-weight:600}
.pipe{display:flex;margin:12px 0 6px}.step{flex:1;text-align:center;font-size:11px;color:var(--m);position:relative}
.step i{display:block;width:16px;height:16px;border-radius:50%;background:var(--b);margin:0 auto 3px;position:relative;z-index:1}
.step:not(:last-child):after{content:"";position:absolute;top:7px;left:50%;width:100%;height:2px;background:var(--b)}
.pipe.gp .step.done i,.pipe.gp .step.done:after{background:var(--g)}.pipe.gp .step.done{color:var(--gd);font-weight:600}.pipe.gp .step.done.fin{color:#000;font-weight:800}
.pipe.cp .step i{width:18px;height:18px;background:var(--dc,var(--b))}
.pipe.cp .step:not(:last-child):after{top:7.5px;height:3px;background:var(--lc,var(--b))}
.pipe.cp .step.done{color:var(--t);font-weight:600}
button.p,button.s{border-radius:10px;padding:9px 14px;font:inherit;cursor:pointer;margin:8px 6px 0 0}
button.p{background:var(--g);color:#fff;border:0}button.s{background:#fff;border:1px solid var(--g);color:var(--gd)}
button:disabled{opacity:.5;cursor:not-allowed}
label{display:block;font-weight:600;margin:14px 0 5px;font-size:14px}
input[type=text],input[type=number],textarea,select{width:100%;padding:10px;border:1px solid var(--b);border-radius:10px;font:inherit;background:#fff}
.chips{display:flex;flex-wrap:wrap;gap:6px}.chip{padding:7px 12px;border:1px solid var(--b);border-radius:999px;background:#fff;font:inherit;cursor:pointer}
.chip.on{background:var(--g);color:#fff;border-color:var(--g)}
.two{display:grid;grid-template-columns:1fr 1fr;gap:8px}
img.pv{width:100%;max-height:200px;object-fit:cover;border-radius:10px;margin-top:8px}
.ph{height:90px;border-radius:10px;background:linear-gradient(135deg,#d1fae5,#f3f4f6);display:flex;align-items:center;justify-content:center;color:var(--m);font-size:12px;margin:8px 0}
.rep{border-left:3px solid var(--g);padding:2px 0 2px 8px;margin:6px 0;font-size:13px}
.toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:var(--gd);color:#fff;padding:10px 16px;border-radius:10px;z-index:99}
.login{max-width:420px;margin:40px auto}.acct{display:block;width:100%;text-align:left;margin-bottom:8px;padding:12px;border:1px solid var(--b);background:#fff;border-radius:12px;font:inherit;cursor:pointer}
.acct:hover{border-color:var(--g);background:var(--gl)}details summary{cursor:pointer;color:var(--g);font-size:13px;margin-top:8px}
.fr{overflow:hidden;border-radius:10px;background:#f3f4f6}.fr.p{aspect-ratio:3/4}.fr.l{aspect-ratio:16/9}.fr img{width:100%;height:100%;object-fit:cover;display:block}
.pg{display:grid;grid-template-columns:1fr 1fr;gap:8px;align-items:start}.pc{display:flex;gap:4px;flex-wrap:wrap;margin-top:4px}.pc button{padding:3px 8px;font-size:12px}
.tp{border:2px solid var(--g);border-radius:12px;padding:12px;margin-top:10px;background:var(--gl)}.tr{margin:8px 0;font-size:14px}.tr>span{display:block;font-size:11px;color:var(--m);text-transform:uppercase}
.bar{height:8px;background:var(--b);border-radius:9px;overflow:hidden}.bar span{display:block;height:100%;background:var(--g)}
.ck{display:flex;gap:8px;align-items:center;margin:6px 0;font-weight:400;flex-wrap:wrap}.ck input{width:auto}
.sec{border-top:1px solid var(--b);margin-top:12px;padding-top:8px}.row{display:flex;gap:6px;align-items:center}.row input{flex:1}.row button{margin:0;white-space:nowrap}
header{gap:8px;flex-wrap:wrap}.hb{padding:7px 12px;font-size:13px;margin:0;border-radius:999px}
.ban{background:var(--gl);border:1px solid #6ee7b7;border-left:5px solid var(--g);border-radius:12px;padding:12px;margin:14px 0;color:var(--gd)}
.ban.ok{background:#d1fae5;border-color:#34d399;border-left-color:#059669;margin:0 0 14px;font-size:16px}
.alertb{background:#fef3c7;border-bottom:3px solid #f59e0b;color:#78350f;padding:12px 14px;display:flex;gap:10px;justify-content:space-between;align-items:center;flex-wrap:wrap;font-size:15px}.alertb button{margin:0}
.acct:disabled{opacity:.45;cursor:not-allowed}.acct:disabled:hover{border-color:var(--b);background:#fff}
.gov{position:fixed;inset:0;background:rgba(6,40,30,.55);z-index:20;display:flex;align-items:center;justify-content:center;padding:12px}
.gd{background:#fff;border-radius:16px;width:100%;max-width:760px;max-height:94vh;overflow:auto;outline:0}
.gh{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-bottom:1px solid var(--b);color:var(--gd);font-size:17px}.x{border:0;background:none;font-size:20px;cursor:pointer;color:var(--m)}
.fl{display:flex;align-items:center;gap:6px;overflow-x:auto;padding:12px 16px;scroll-snap-type:x proximity;-webkit-overflow-scrolling:touch}
.fp{flex:none;white-space:nowrap;padding:9px 14px;border-radius:999px;border:1px solid var(--b);background:#fff;font:inherit;cursor:pointer;scroll-snap-align:center;color:var(--t)}
.fp.seen{border-color:#6ee7b7;background:var(--gl)}.fp.on{background:var(--g);border-color:var(--g);color:#fff;font-weight:600}.arw{flex:none;color:var(--g);font-size:13px}
.gc{padding:4px 16px 12px}.gc h3{margin:4px 8px 4px 0;display:inline}.cmp{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:12px 0}.cmp p{margin:6px 0 0}
.iss{background:#fff1f0;border:1px solid #fecaca;border-left:4px solid #f87171;border-radius:12px;padding:12px}
.fix{background:var(--gl);border:1px solid #6ee7b7;border-left:4px solid var(--g);border-radius:12px;padding:12px}
.gf{display:flex;justify-content:space-between;align-items:center;padding:10px 16px;border-top:1px solid var(--b);position:sticky;bottom:0;background:#fff}.gf button{margin:0}
/* horizontal swipeable stage boxes */
.bh{display:flex;gap:6px;align-items:center;margin-bottom:10px}
.bj{display:flex;gap:6px;overflow-x:auto;flex:1;padding:2px}.bj .chip{white-space:nowrap;font-size:13px;padding:6px 10px;display:flex;align-items:center;gap:6px}
.dotc{display:inline-block;width:10px;height:10px;border-radius:50%}
.bw{position:relative}
.bw>.nav{position:absolute;top:50%;transform:translateY(-50%);z-index:4;width:56px;height:56px;border-radius:50%;background:#fff;border:4px solid var(--g);color:var(--gd);font-size:28px;font-weight:700;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;box-shadow:0 20px 25px -5px rgba(0,0,0,.25),0 8px 10px -6px rgba(0,0,0,.2);transition:transform .15s}
.bw>.nav.l{left:8px}.bw>.nav.r{right:8px}
.bw>.nav:hover{transform:translateY(-50%) scale(1.12);background:var(--gl)}
.bw>.nav:active{transform:translateY(-50%) scale(.96)}
@media(max-width:560px){.bw>.nav{width:48px;height:48px;font-size:24px}}
.board{display:flex;gap:10px;overflow-x:auto;overflow-y:auto;max-height:85vh;scroll-snap-type:x mandatory;position:relative;align-items:flex-start;padding-bottom:10px;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain}
/* single-photo carousel */
.car .fr{position:relative}.car .fr.p{max-width:300px;margin:8px auto 0}.car .fr.l{margin-top:8px}
.cav{position:absolute;top:50%;transform:translateY(-50%);width:36px;height:36px;border-radius:50%;border:0;background:rgba(255,255,255,.88);color:var(--gd);font-size:26px;line-height:1;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0 0 3px;box-shadow:0 2px 8px rgba(0,0,0,.3)}
.cav.l{left:8px}.cav.r{right:8px}.cav:hover{background:#fff}
.cnt{position:absolute;bottom:8px;right:8px;background:rgba(0,0,0,.55);color:#fff;font-size:12px;border-radius:999px;padding:2px 10px}
.bil{background:var(--gl);border:1px solid #6ee7b7;border-radius:10px;padding:10px;margin-top:8px;font-size:14px}.bil div{margin:3px 0}
.solvedtxt{color:#000;font-weight:800}.tpb{background:var(--gl);padding:12px}
.col{flex:0 0 92%;scroll-snap-align:start;background:#f3f4f6;border:1px solid var(--b);border-radius:14px;padding:10px;min-width:0}
.col .card{margin-bottom:10px}
.colh{display:flex;justify-content:space-between;align-items:center;border-bottom:3px solid var(--g);padding:2px 2px 8px;margin-bottom:10px;color:var(--gd);font-size:16px}.colh .badge{margin:0}
/* cleanup verification */
.cu{background:#f0fdf4;border:1px solid #86efac;border-radius:12px;padding:10px;margin-top:10px}
.vr{background:#fff;border:1px dashed var(--g);border-radius:10px;padding:10px;margin-top:8px}
.vs{display:inline-block;border-radius:999px;padding:3px 12px;font-weight:700;margin:4px 0}.vs.pending{background:#fef3c7;color:#92400e}.vs.approved{background:#d1fae5;color:#065f46}.vs.revision{background:#fee2e2;color:#991b1b}
.dev{border:1px dashed #a78bfa;background:#f5f3ff;border-radius:10px;padding:10px;margin-top:12px}.dev input[type=range]{width:100%}
/* big dropdown headers */
.dd{border:2px solid var(--g);border-radius:14px;margin-top:12px;overflow:hidden;background:#fff}
.dd>summary{list-style:none;display:flex;justify-content:space-between;align-items:center;background:var(--g);color:#fff;font-weight:800;font-size:17px;padding:15px 16px;margin:0;cursor:pointer;user-select:none}
.dd>summary::-webkit-details-marker{display:none}.dd>summary:hover{background:var(--gd)}
.chev{font-size:22px;transition:transform .2s}.dd[open]>summary .chev{transform:rotate(180deg)}
/* vertical folder-style tabs */
.fold{display:flex;align-items:flex-start;padding:12px 12px 12px 0;background:#fff}
.ftabs{display:flex;flex-direction:column;gap:5px;width:122px;flex:none}
.ft{text-align:left;padding:11px 8px 11px 10px;border:1px solid var(--b);border-left:4px solid #d1d5db;border-right:0;background:#f3f4f6;color:var(--m);border-radius:10px 0 0 10px;font:inherit;font-size:12.5px;line-height:1.25;cursor:pointer;position:relative}
.ft:hover{background:#e5e7eb}
.ft.on{background:var(--gl);color:var(--gd);font-weight:700;border-color:#6ee7b7;border-left:4px solid var(--g);border-right:0;margin-right:-1px;padding-right:9px;z-index:2;box-shadow:-3px 3px 8px rgba(5,150,105,.2)}
.fbody{flex:1;min-width:0;background:var(--gl);border:1px solid #6ee7b7;border-radius:0 12px 12px 12px;padding:12px;position:relative;z-index:1;min-height:90px}
.fbody .sec:first-child{border-top:0;margin-top:0;padding-top:0}
@media(max-width:560px){.cmp{grid-template-columns:1fr}.ftabs{width:96px}.ft{font-size:11.5px}.fold{padding-left:0}.col{flex-basis:94%}}

/* logo button, splash, account banner, role gate */
.logob{background:none;border:0;padding:0;cursor:pointer;display:flex;align-items:center;gap:7px;font:inherit;font-weight:800;font-size:19px;color:var(--gd)}.logob:hover{opacity:.8}.logob:focus-visible{outline:3px solid #6ee7b7;border-radius:8px}
.splash{position:fixed;inset:0;z-index:100;background:linear-gradient(135deg,#34d399 0%,#059669 45%,#064e3b 100%);display:flex;align-items:center;justify-content:center;padding:24px;text-align:center;color:#fff;transition:opacity .45s}
.splash.out{opacity:0}.sp-in{max-width:760px;display:flex;flex-direction:column;align-items:center}
.sp-logo{display:flex;flex-direction:column;align-items:center;gap:6px;opacity:0;animation:spIn 1s cubic-bezier(.2,.8,.2,1) .1s forwards}
.sp-title{font-size:clamp(2.6rem,9vw,4.2rem);font-weight:900;letter-spacing:.5px;text-shadow:0 4px 18px rgba(0,0,0,.25)}
.sp-tag{margin-top:10px;font-size:clamp(1.2rem,4.5vw,1.9rem);font-weight:800;color:#fff;opacity:0;animation:spUp .7s ease .7s forwards}
.sp-head{margin:22px 0 0;font-size:clamp(1.5rem,5.6vw,2.5rem);font-weight:900;line-height:1.2;color:#fff;text-shadow:0 3px 14px rgba(0,0,0,.28)}
.sp-head span{display:inline-block;opacity:0;transform:translateY(34px);animation:spUp .6s cubic-bezier(.2,.8,.2,1) forwards}
.sp-btn{margin-top:30px;background:#fff;color:var(--gd);border:0;border-radius:999px;padding:12px 28px;font:inherit;font-weight:800;font-size:17px;cursor:pointer;box-shadow:0 10px 25px rgba(0,0,0,.25);opacity:0;animation:spUp .6s ease 2.2s forwards}.sp-btn:hover{transform:scale(1.05)}
@keyframes spIn{from{opacity:0;transform:scale(.55)}to{opacity:1;transform:scale(1)}}
@keyframes spUp{from{opacity:0;transform:translateY(34px)}to{opacity:1;transform:none}}
@media(prefers-reduced-motion:reduce){.sp-logo,.sp-tag,.sp-head span,.sp-btn{animation-duration:.01s;animation-delay:0s}}
.login{max-width:480px}.lbrand{display:flex;align-items:center;gap:8px;font-weight:900;font-size:26px;color:var(--gd);margin-bottom:14px}
.lh{background:linear-gradient(135deg,#059669,#065f46);color:#FFFFFF;font-size:2rem;font-weight:800;line-height:1.2;padding:18px 20px;border-radius:16px;margin:0 0 16px;box-shadow:0 8px 20px rgba(5,150,105,.3)}
@media(max-width:560px){.lh{font-size:1.85rem}}
.gate .vid{width:100%;border-radius:14px;background:#000;max-height:60vh}
.vph{border:2px dashed var(--g);border-radius:14px;background:var(--gl);padding:34px 16px;text-align:center;color:var(--gd)}.vph code{background:#fff;padding:2px 6px;border-radius:6px}
.purp{background:linear-gradient(135deg,#065f46,#059669);color:#fff;font-size:1.25rem;font-weight:800;line-height:1.4;padding:18px 20px;border-radius:16px;margin:0;box-shadow:0 8px 20px rgba(5,150,105,.3)}
.okbtn{display:block;width:100%;margin:16px 0 0;padding:15px;font-size:18px;font-weight:800;border-radius:14px}
.cmpt{width:100%;border-collapse:separate;border-spacing:0;margin-top:14px;font-size:13px;background:#fff;border-radius:14px;overflow:hidden;border:1px solid var(--b)}
.cmpt th{padding:10px;text-align:left;font-size:13px}.cmpt th:nth-child(1){background:#f3f4f6;width:17%}.cmpt th:nth-child(2){background:#fee2e2;color:#991b1b}.cmpt th:nth-child(3){background:var(--g);color:#fff}
.cmpt td{padding:9px 10px;vertical-align:top;border-top:1px solid var(--b)}.cmpt td:nth-child(1){font-weight:700;color:var(--gd);background:#f9fafb}.cmpt td:nth-child(2){background:#fff7f7}.cmpt td:nth-child(3){background:var(--gl)}
@media(max-width:560px){.cmpt{font-size:11.5px}.cmpt th,.cmpt td{padding:7px 6px}}
</style></head><body><div id="app"></div><script>
const $=s=>document.querySelector(s),ROLE={citizen:'Citizen',authority:'Authority',volunteer:'Volunteer'};
const TYPES=['Domestic/Household','Plastic','Construction Debris','Industrial','Medical/Hazardous','Organic'];
const STEPS=['Reported','Assigned','Cleaned','Monitoring'],IDX={reported:0,assigned:1,cleaned:2,monitored:3};
const DOT=['#EF4444','#F97316','#EAB308','#10B981'],LINE=['#F97316','#EAB308','#10B981'];
let S={me:{},users:[],hs:[],teams:[],tab:null,drawer:null,ft:{},bs:{},sub:null,alert:null,alertDone:false,splash:true,cmpSeen:false,cmp:false,inited:false,guideOpen:false,gvDone:false,guides:{},
 watched:{citizen:false,volunteer:false,authority:false}},F={},T={},C={},A={};
try{Object.assign(S.watched,JSON.parse(sessionStorage.getItem('ecospot_watched')||'{}'))}catch(e){}
const RL=u=>u.kind=='professional'?'Professional Team':ROLE[u.role];
const LOGO=(n,pin,leaf)=>`<svg width="${n}" height="${n}" viewBox="0 0 64 64" aria-hidden="true"><path d="M32 3C19.8 3 10 12.6 10 24.5 10 40 32 61 32 61s22-21 22-36.5C54 12.6 44.2 3 32 3z" fill="${pin}"/><path d="M21 36C19.5 25 27 18 43 17 44 31 36 40 25 39z" fill="${leaf}"/><path d="M23 37L37 23" stroke="${pin}" stroke-width="2.4" stroke-linecap="round"/></svg>`;
/* single active drawer: only one expandable section is open at a time (state: S.drawer, like active_drawer_id) */
function closeDrawers(){S.drawer=null;document.querySelectorAll('details.dd[open]').forEach(d=>d.open=false)}
function toggleDrawer(e,k){e.preventDefault();S.drawer=S.drawer==k?null:k;document.querySelectorAll('details.dd').forEach(d=>d.open=d.dataset.k==S.drawer)}
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt=t=>new Date(t).toLocaleString([],{dateStyle:'medium',timeStyle:'short'});
const tm=t=>new Date(t).getTime();
const stamp=h=>Math.max(...h.reports.map(r=>tm(r.time)),h.cleanup?tm(h.cleanup.time):0);
const newest=a=>[...a].sort((x,y)=>stamp(y)-stamp(x));   /* hotspots, newest activity first */
const nf=a=>[...a].sort((x,y)=>tm(y.time)-tm(x.time));   /* any timestamped items, newest first */
async function api(u,b){const r=await fetch(u,{method:b?'POST':'GET',headers:{'Content-Type':'application/json'},body:b?JSON.stringify(b):undefined});return r.json()}
function toast(m){const t=document.createElement('div');t.className='toast';t.textContent=m;document.body.append(t);setTimeout(()=>t.remove(),2600)}

/* ---- officer "since your last login" alert ---- */
const LK=()=>'ecospot_last_login_'+S.me.id;
function lastLogin(){try{const v=localStorage.getItem(LK());if(v)return new Date(v);const d=new Date(Date.now()-36*36e5);localStorage.setItem(LK(),d.toISOString());return d}catch(e){return new Date(Date.now()-36*36e5)}}
function checkAlert(){if(S.me.role!='authority'||S.alertDone){S.alert=null;return}
 const since=S.alert?S.alert.since:lastLogin();let n=0;S.hs.forEach(h=>h.reports.forEach(r=>{if(new Date(r.time)>since)n++}));S.alert={n,since}}
function okAlert(){try{localStorage.setItem(LK(),new Date().toISOString())}catch(e){}S.alertDone=true;S.alert=null;render()}

async function load(){S.me=await api('/api/me');S.users=await api('/api/users');S.guides=await api('/api/guides');
 if(!S.inited){S.inited=true;if(S.me.id){S.splash=false;S.cmpSeen=true}}
 if(!S.me.id)return render();
 const d=await api('/api/hotspots');S.hs=d.hotspots;S.teams=d.teams;checkAlert();render()}
async function login(id){await api('/api/login',{id});closeDrawers();S.guideOpen=false;S.gvDone=false;S.tab=null;S.sub=null;S.alert=null;S.alertDone=false;F=newForm();load()}
async function goHome(){await api('/api/login',{id:null});closeDrawers();S.guideOpen=false;S.gvDone=false;S.tab=null;S.sub=null;S.alert=null;S.alertDone=false;scrollTo(0,0);load()}
async function logout(){await api('/api/login',{id:null});closeDrawers();S.guideOpen=false;S.gvDone=false;S.sub=null;S.alert=null;S.alertDone=false;load()}
function tabs(){const r=S.me.role;return r=='citizen'?[['report','File Litter Complaint'],['mine','My Complaints'],['comm','Community']]:r=='authority'?[['dash','Dashboard'],['mine','My Complaints'],['report','Report']]:[['open','Open drives'],['my','My drives'],['fix','Permanent fixes'],['mine','My Complaints'],['report','Report']]}
function newForm(){return{lat:null,lng:null,acc:null,address:'',address_ta:'',photos:[],types:[],scale:'small',notes:'',gpsMsg:''}}
/* stage shown to the current viewer: citizens stay on Assigned until the officer approves the cleanup */
function dstage(h){let i=IDX[h.status];if(S.me.role=='citizen'&&h.cleanup&&h.cleanup.verify!='approved'&&i>=2)i=1;return i}
function pipe(h){const i=dstage(h);return '<div class="pipe cp">'+STEPS.map((s,n)=>`<div class="step ${n<=i?'done':''}" style="${n<=i?'--dc:'+DOT[n]+';':''}${n<i?'--lc:'+LINE[n]:''}"><i></i>${s}${n==1&&i>=1&&h.route?'<br>('+(h.route=='pro'?'Pro':'Volunteer')+')':''}</div>`).join('')+'</div>'}
function cleanBox(h){const c=h.cleanup;if(!c)return h.after_photo?`<div class="sub">After cleanup:</div><img class="pv" src="${h.after_photo}">`:'';
 const r=S.me.role,v=c.verify,id=h.id;
 const bd=v=='approved'?'<span class="badge">✅ Cleanup Approved by Officer</span>':v=='revision'?'<span class="badge red">↩️ Needs Revision</span>':'<span class="badge warn">⏳ Waiting for Officer Verification &amp; Approval</span>';
 let x=`<div class="cu"><b>🧹 After-Cleanup Proof</b> ${bd}${h.after_photo?`<img class="pv" src="${h.after_photo}">`:''}<div class="sub" style="margin-top:6px">${esc(c.by)}${c.crew?' · crew of '+c.crew:''} · ${fmt(c.time)}</div><div>📝 ${esc(c.notes||'No notes added.')}</div>`;
 if(r!='citizen'){x+=`<div class="vr"><b>Verification Status Report</b><br><span class="vs ${v}">${v=='approved'?'✔ Approved':v=='revision'?'↩ Needs Revision':'⏳ Pending Approval'}</span>${c.feedback?`<div>Officer feedback: ${esc(c.feedback)}</div>`:''}${c.reviewed_by?`<div class="sub">Reviewed by ${esc(c.reviewed_by)} · ${fmt(c.reviewed_at)}</div>`:''}`;
  if(r=='authority'&&v=='pending')x+=`<button class="p" onclick="w(${id},'verify',{result:'approved'})">Approve Cleanup</button><div class="row" style="margin-top:8px">${inp('rv'+id,'What needs to be redone?')}<button class="s" onclick="w(${id},'verify',{result:'revision',text:take('rv${id}')})">Needs Revision</button></div>`;
  if(r=='volunteer'&&v=='revision')x+='<div class="sub">Upload a corrected cleanup photo from <b>My drives</b>.</div>';
  x+='</div>'}
 else if(v!='approved')x+='<div class="sub" style="margin-top:6px">The tracker stays on <b>Assigned</b> until the Sanitary Officer approves this cleanup.</div>';
 return x+'</div>'}
function card(h){const u=S.me,r=u.role,n=h.reports.length,mine=h.reports.some(x=>x.by==u.name),pend=h.cleanup&&h.cleanup.verify!='approved';
 let a='';
 if(r=='citizen'){const up=h.upvotes.includes(u.id);a=`<button class="s" ${up?'disabled':''} onclick="act(${h.id},'upvote')">▲ ${up?'Upvoted':'Upvote'} (${h.upvotes.length})</button>`}
 if(r=='authority'){
  if(h.status=='reported')a=`<div class="sub">Suggested: ${h.scale=='large'||h.types.some(t=>['Industrial','Medical/Hazardous','Construction Debris'].includes(t))?'Professional team':'Volunteers'}</div>
   <button class="p" onclick="route(${h.id},'volunteer')">Send to Volunteers</button>
   <select id="t${h.id}" style="width:auto;margin-top:8px">${S.teams.map(t=>`<option>${esc(t)}</option>`).join('')}</select>
   <button class="s" onclick="route(${h.id},'pro')">Send to Pro Team</button>`;
  if(h.status=='assigned')a=`<button class="p" onclick="stat(${h.id},'cleaned')">Mark cleaned</button><button class="s" onclick="stat(${h.id},'reported')">Re-route</button>`;
  if(h.status=='cleaned')a=`<button class="p" ${pend?'disabled title="Approve the cleanup first"':''} onclick="stat(${h.id},'monitored')">Mark Clean &amp; Monitoring</button>${pend?'<div class="sub">Approve the cleanup verification above first.</div>':''}`}
 if(r=='volunteer'&&h.route=='volunteer'&&h.status=='assigned'){const c=h.claimed.find(c=>c.user==u.id);
  a=c?`<div class="sub">You claimed this (crew of ${c.crew}). ${h.sample_after?'Add notes and mark it cleaned - this spot\'s sample <b>cleaned</b> photo is attached automatically:':'Upload proof &amp; notes when done:'}</div>${h.sample_after?`<img class="pv" src="${h.sample_after}">`:`${A[h.id]?`<img class="pv" src="${A[h.id]}">`:''}<input type="file" accept="image/*" onchange="after(${h.id},this)">`}
   <textarea rows="2" style="margin-top:8px" placeholder="Cleanup notes (what was cleared, anything to flag)" oninput="T['cn${h.id}']=this.value">${esc(T['cn'+h.id]||'')}</textarea>
   <button class="p" onclick="doneDrive(${h.id})">Submit cleanup &amp; mark cleaned</button>`
  :`<div style="display:flex;gap:8px;align-items:center;margin-top:8px"><input type="number" id="c${h.id}" min="1" value="1" style="width:80px"><span class="sub">crew size</span><button class="p" style="margin:0" onclick="claim(${h.id})">Claim drive</button></div>`}
 const days=h.monitored_since?Math.floor((Date.now()-new Date(h.monitored_since))/864e5):0,rt=h.route=='volunteer'?'rv':h.route=='pro'?'rp':'';
 return `<div class="card ${rt} ${h.resolved?'solved':''}" id="h${h.id}">${h.resolved?'<div class="trophy">🏆 Permanently Solved</div>':''}<h3>${esc(h.address)}</h3>${h.address_ta?`<div class="sub">${esc(h.address_ta)}</div>`:''}<div class="sub">${h.lat?h.lat.toFixed(4)+', '+h.lng.toFixed(4):'Manual location'}</div>
 <span class="badge">👥 ${n} report${n>1?'s':''} · ${h.upvotes.length} upvote${h.upvotes.length!=1?'s':''}</span><span class="badge ${h.scale=='large'?'red':''}">${h.scale=='large'?'Large scale':'Small scale'}</span>${rt?`<span class="badge ${rt=='rv'?'teal':'ind'}">${rt=='rv'?'🤝 Volunteer Assignment':'🚛 Professional Team Assignment'}</span>`:''}${mine?'<span class="badge warn">You flagged this</span>':''}
 <div style="margin-top:4px">${h.types.map(t=>`<span class="badge">${t}</span>`).join('')}</div>
 ${gallery(h)}
 ${pipe(h)}${h.team?`<div class="sub">Team: ${esc(h.team)}</div>`:''}${h.claimed.length?`<div class="sub">Volunteers: ${h.claimed.map(c=>esc(S.users.find?.(x=>x.id==c.user)?.name||c.user)+' ×'+c.crew).join(', ')}</div>`:''}
 ${h.status=='monitored'?`<div class="sub">🌿 Clean streak: ${days}/180 days</div>`:''}
 ${cleanBox(h)}
 ${transparency(h)}${a}${extras(h)}</div>`}
function list(arr,empty){return arr.length?newest(arr).map(card).join(''):`<div class="card sub">${empty}</div>`}
function board(id,arr){const cols=STEPS.map((_,i)=>newest(arr.filter(h=>dstage(h)==i)));
 return `<div class="bh"><div class="bj">${STEPS.map((nm,i)=>`<button class="chip" onclick="bjump('${id}',${i})"><span class="dotc" style="background:${DOT[i]}"></span>${nm} · ${cols[i].length}</button>`).join('')}</div></div>
 <div class="bw"><button class="nav l" onclick="bnav('${id}',-1)" aria-label="Previous box">←</button><button class="nav r" onclick="bnav('${id}',1)" aria-label="Next box">→</button>
 <div class="board" id="bd_${id}" onscroll="S.bs['${id}']=this.scrollLeft">${cols.map((a,i)=>`<section class="col"><div class="colh" style="border-color:${DOT[i]}"><b>${i+1}. ${STEPS[i]}</b><span class="badge">${a.length}</span></div>${a.length?a.map(card).join(''):'<div class="sub" style="padding:8px">Nothing here yet.</div>'}</section>`).join('')}</div></div>`}
function bnav(id,d){closeDrawers();const b=document.getElementById('bd_'+id),c=b.querySelector('.col');b.scrollBy({left:d*(c.offsetWidth+10),behavior:'smooth'})}
function bjump(id,i){closeDrawers();const b=document.getElementById('bd_'+id);b.scrollTo({left:b.querySelectorAll('.col')[i].offsetLeft,behavior:'smooth'})}
const photoTile=(p,i)=>`<div><div class="fr ${p.o}"><img src="${p.src}"></div><div class="pc"><button class="chip ${p.o=='p'?'on':''}" onclick="ori(${i},'p')">Portrait 3:4</button><button class="chip ${p.o=='l'?'on':''}" onclick="ori(${i},'l')">Landscape 16:9</button><button class="chip" onclick="rm(${i})">✕ Remove</button></div></div>`;
function form(){const u=S.me,n=F.photos.length,fx=v=>v!=null?(+v).toFixed(6):'';return `<div class="card"><h3>Report a Dump Spot</h3>
 <label>Location</label><button class="s" style="margin:0 0 8px" onclick="gps()">📍 Auto-detect location</button>${F.gpsMsg?`<div class="sub">${F.gpsMsg}</div>`:''}
 <div class="two"><div><div class="sub">Latitude (editable pin)</div><input type="number" step="0.000001" value="${fx(F.lat)}" onchange="setPin(this.value,F.lng)"></div><div><div class="sub">Longitude</div><input type="number" step="0.000001" value="${fx(F.lng)}" onchange="setPin(F.lat,this.value)"></div></div>
 ${F.lat!=null&&F.lng!=null?`<div class="sub" style="margin-top:6px">📌 ${fx(F.lat)}, ${fx(F.lng)}${F.acc?` · accuracy ±${F.acc} m`:''}${F.acc>50?' <b style="color:#b45309">- weak signal (indoors?). Adjust the pin or name below.</b>':''}</div>`:''}
 <input type="text" style="margin-top:8px" placeholder="Street / landmark (editable)" value="${esc(F.address)}" oninput="F.address=this.value">
 ${F.lat!=null&&F.lng!=null?`<div class="bil"><div>🇬🇧 <b>English:</b> ${esc(F.address)}</div><div>🇮🇳 <b>தமிழ்:</b> ${esc(F.address_ta||'…')}</div><div>📌 ${fx(F.lat)}, ${fx(F.lng)}</div></div>`:''}
 ${F.lat!=null&&F.lng!=null?'<button class="s" onclick="rev()">↻ Update name from pin</button>':''}
 <label>Photos (${n}/4 · minimum 3)</label>${n<4?'<input type="file" accept="image/*" multiple onchange="pick(this)">':''}<div class="pg" style="margin-top:8px">${F.photos.map(photoTile).join('')}</div>
 <label>Type of waste</label><div class="chips">${TYPES.map(t=>`<button class="chip ${F.types.includes(t)?'on':''}" onclick="tog('${t}')">${t}</button>`).join('')}</div>
 <label>Estimated scale</label><div class="two"><button class="chip ${F.scale=='small'?'on':''}" onclick="F.scale='small';render()">Small<br><small>Volunteer-friendly</small></button><button class="chip ${F.scale=='large'?'on':''}" onclick="F.scale='large';render()">Large<br><small>Needs professionals</small></button></div>
 <div class="two"><div><label>Date &amp; time</label><input type="text" readonly value="${fmt(new Date())}"></div><div><label>Flagged by</label><input type="text" readonly value="${esc(u.name)} · ${RL(u)}"></div></div>
 <label>Notes (optional)</label><textarea rows="3" placeholder="e.g. Dumped near school gate, recurring every morning" oninput="F.notes=this.value">${esc(F.notes)}</textarea>
 <button class="p" style="width:100%;margin-top:16px" onclick="submit()">Submit report</button></div>`}

/* ---- permanent-solution ecosystem ---- */
const FOR=[['Vegetable peels & banana leaves','Nearby market or wedding hall'],['Takeout boxes & paper cups','Late-night food stalls'],['Diapers & kitchen bags','Residential apartments missing morning collection'],['Rubble & broken tiles','Local renovation contractor']];
const IDN=[['frame','Painted Signature “EcoSpot Green Frame” (emerald border + white leaf-and-pin #EcoSpot stencil)'],['kolam','Green-and-white Kolam / geometric leaf stencil on ground + white recycled tire planter'],['mirror','Eye-level reflection mirror: “You are looking at the person who keeps this street clean”'],['qr','“Tired of Trash Here?” neighbor QR plaque mounted inside the green frame']];
const RC=['No dustbin nearby',"Truck timing doesn't match",'Existing bin overflows','Catering/commercial dumping at night','Street is dark/unmonitored'];
const FIXST=['Investigating','Alternative Proposed','Fix Assigned','Permanently Solved'],CAM={existing:'Existing municipal camera linked',sponsored:'Sponsored solar/Wi-Fi camera authorized'};
const isClean=h=>['cleaned','monitored'].includes(h.status),take=k=>{const v=T[k];T[k]='';return v};
const inp=(k,ph)=>`<input type="text" placeholder="${ph}" value="${esc(T[k]||'')}" oninput="T['${k}']=this.value">`;
async function w(id,a,b){const y=scrollY;const r=await api(`/api/hotspots/${id}/w/${a}`,b||{});toast(r.error||'Saved');await load();scrollTo(0,y);return r}
const idPhoto=(id,k,sd,i)=>i.files[0]&&down(i.files[0],d=>w(id,'ident',{key:k,[sd]:d}));
const fixSt=h=>h.resolved?3:h.fixes.length&&h.fixes.every(f=>f.done)?2:h.fixes.length?1:0;
const weeks=h=>h.weeks||0;
/* single-photo carousel; frame ratio follows each photo's real orientation */
const CA={},OR={};
const photosOf=h=>h.reports.flatMap(r=>r.photos||[]);
function fixO(img){const k=img.getAttribute('src'),o=img.naturalHeight>img.naturalWidth?'p':'l';OR[k]=o;const f=img.parentElement;if(!f.classList.contains(o)){f.classList.remove('p','l');f.classList.add(o)}}
function gallery(h){const ps=photosOf(h);if(!ps.length)return'<div class="ph">No photo</div>';
 const i=Math.min(CA[h.id]||0,ps.length-1),p=ps[i],o=OR[p.src]||p.o;
 return `<div class="car" id="car${h.id}"><div class="fr ${o}"><img src="${p.src}" alt="Complaint photo ${i+1}" onload="fixO(this)">${ps.length>1?`<button class="cav l" onclick="cgo(${h.id},-1)" aria-label="Previous photo">‹</button><button class="cav r" onclick="cgo(${h.id},1)" aria-label="Next photo">›</button>`:''}<span class="cnt">${i+1} / ${ps.length}</span></div></div>`}
function cgo(id,d){const h=S.hs.find(x=>x.id==id),n=photosOf(h).length;CA[id]=((CA[id]||0)+d+n)%n;const el=document.getElementById('car'+id);if(el)el.outerHTML=gallery(h)}
function causes(h){const cnt={};h.crowd.forEach(x=>x.reasons.forEach(r=>cnt[r]=(cnt[r]||0)+1));return{src:[...new Set(h.clues.filter(x=>x.source).map(x=>x.source))],clues:h.clues.map(x=>x.label),rep:Object.entries(cnt).sort((a,b)=>b[1]-a[1])}}
function transparency(h){if(h.status!='monitored'||(S.me.role=='citizen'&&h.cleanup&&h.cleanup.verify!='approved'))return'';const c=causes(h),st=fixSt(h),wk=weeks(h),I=h.ident,rc=[...c.src.map(x=>'Likely source: '+x),...c.rep.map(([r,n])=>`Neighbors report: ${r} (${n})`)];
 return `<details class="dd" data-k="${h.id}_0" ${S.drawer==h.id+'_0'?'open':''}><summary onclick="toggleDrawer(event,'${h.id}_0')"><span>🔎 Know Root Cause &amp; Fix</span><span class="chev">▾</span></summary><div class="tpb">
 <div class="tr"><span>Identified root cause</span>${c.clues.length?`<div class="sub">Clues: ${c.clues.map(esc).join(', ')}</div>`:''}${rc.length?rc.map(x=>'• '+esc(x)).join('<br>'):'<i>Still investigating</i>'}</div>
 <div class="tr"><span>Proposed alternative / fix</span>${h.fixes.length?nf(h.fixes).map(f=>`${f.done?'✔':'⏳'} ${esc(f.text)}`).join('<br>'):'<i>None proposed yet</i>'}</div>
 <div class="pipe gp">${FIXST.map((x,n)=>`<div class="step ${n<=st?'done':''} ${n==3?'fin':''}"><i></i>${x}</div>`).join('')}</div>
 <div class="tr"><span>EcoSpot signature &amp; streak</span>Green Frame: ${I.frame.done?'✅ installed':'— not yet'} · Mirror: ${I.mirror.done?'✅ installed':'— not yet'}<div class="bar" style="margin:6px 0 2px"><span style="width:${Math.min(100,wk/26*100)}%"></span></div>${h.resolved?'<span class="solvedtxt">🏆 Permanently Solved</span>':wk>=26?'🏆 Verified 6-month clean streak':`Clean streak: ${wk} of 26 weeks`}</div></div></details>`}
const tr=i=>{const q=RC[i];C.reasons=C.reasons.includes(q)?C.reasons.filter(x=>x!=q):[...C.reasons,q];render()};
function addOther(){const v=(C.other||'').trim();if(v)C.reasons.push(v);C.other='';render()}
async function sendCrowd(){const r=await w(C.id,'crowd',{reasons:C.reasons,who_when:C.who});if(!r.error){C={};render()}}
function crowdForm(){return `<div class="card" style="background:#fff;margin-top:10px"><b>Tired of trash here? Tell us why it happens so we can fix it permanently.</b><div class="sub">Anonymous - your name isn't saved.</div>
 ${RC.map((q,i)=>`<label class="ck"><input type="checkbox" ${C.reasons.includes(q)?'checked':''} onchange="tr(${i})"> ${q}</label>`).join('')}
 <div>${C.reasons.map((q,i)=>RC.includes(q)?'':`<span class="badge">${esc(q)} <a href="#" onclick="C.reasons.splice(${i},1);render();return false">✕</a></span>`).join('')}</div>
 <div class="row"><input type="text" placeholder="+ Add other reason" value="${esc(C.other)}" oninput="C.other=this.value"><button class="s" onclick="addOther()">+ Add Other</button></div>
 <label>Who / when does the dumping happen?</label><input type="text" placeholder="e.g. Shop staff, around 10:30 PM" value="${esc(C.who)}" oninput="C.who=this.value">
 <button class="p" onclick="sendCrowd()">Submit anonymously</button><button class="s" onclick="C={};render()">Cancel</button></div>`}
const logList=h=>nf(h.cctv.log).map(l=>`<div class="rep">Week ${l.week}: ${esc(l.note||'—')} ${l.clean?'✅':'⚠️'} <span class="sub">${esc(l.by)} · ${fmt(l.time)}</span></div>`).join('');

/* ---- big dropdowns + vertical folder tabs ---- */
function fold(id,sec,tb){let cur=S.ft[id+'_'+sec];if(!tb.some(t=>t[0]==cur))cur=tb[0][0];
 return `<div class="fold"><div class="ftabs">${tb.map(t=>`<button class="ft ${t[0]==cur?'on':''}" data-k="${t[0]}" onclick="ftab(this,${id},${sec},'${t[0]}')">${t[1]}</button>`).join('')}</div><div class="fbody">${tb.map(t=>`<div class="fpn" data-k="${t[0]}" ${t[0]==cur?'':'hidden'}>${t[2]}</div>`).join('')}</div></div>`}
function ftab(el,id,sec,k){S.ft[id+'_'+sec]=k;const f=el.closest('.fold');f.querySelectorAll('.ft').forEach(b=>b.classList.toggle('on',b.dataset.k==k));f.querySelectorAll('.fpn').forEach(p=>p.hidden=p.dataset.k!=k)}
const dd=(id,sec,title,tb)=>`<details class="dd" data-k="${id}_${sec}" ${S.drawer==id+'_'+sec?'open':''}><summary onclick="toggleDrawer(event,'${id}_${sec}')"><span>${title}</span><span class="chev">▾</span></summary>${fold(id,sec,tb)}</details>`;

function canvasTabs(h){const r=S.me.role,id=h.id,off=r=='authority',wk=weeks(h),ok=wk>=26,can=off&&isClean(h)&&ok&&!h.resolved;
 let fd=nf(h.findings).map(f=>`<div class="rep"><b>${esc(f.by)}</b> <span class="sub">${fmt(f.time)}</span><br>${esc(f.text)}</div>`).join('')||'<div class="sub">None logged yet.</div>';
 if(r=='volunteer')fd+=`<div class="row" style="margin-top:6px">${inp('fd'+id,'e.g. Food vendors close at 11 PM, after the 8 PM truck')}<button class="p" onclick="w(${id},'finding',{text:take('fd${id}')})">Log</button></div>`;
 let fx=h.fixes.map((f,i)=>({...f,i}));
 let fi=nf(fx).map(f=>`<label class="ck"><input type="checkbox" ${f.done?'checked':''} ${off?'':'disabled'} onchange="w(${id},'fixdone',{idx:${f.i},done:this.checked})"> ${f.done?'<b style="color:var(--g)">✔ Assigned</b> ':''}${esc(f.text)}</label>`).join('')||'<div class="sub">No fix assigned yet.</div>';
 if(off)fi+=`<div class="row" style="margin-top:6px"><input list="fx" placeholder="Choose or type a fix" value="${esc(T['fx'+id]||'')}" oninput="T['fx${id}']=this.value"><button class="p" onclick="w(${id},'fix',{text:take('fx${id}')})">Assign</button></div><div class="sub">Assigning ticks the item automatically.</div>`;
 const cam=!isClean(h)?'<div class="sub">Available once the spot is cleaned.</div>':h.cctv.requested?(off?`<select onchange="w(${id},'cctv_ok',{mode:this.value})"><option value="">Pending approval</option><option value="existing" ${h.cctv.mode=='existing'?'selected':''}>Link existing municipal camera</option><option value="sponsored" ${h.cctv.mode=='sponsored'?'selected':''}>Authorize sponsored solar/Wi-Fi camera</option></select>`:`<div class="sub">${h.cctv.mode?CAM[h.cctv.mode]:'Request sent - awaiting officer approval.'}</div>`):'<div class="sub">No volunteer request yet.</div>';
 let sv=`<div class="bar"><span style="width:${Math.min(100,wk/26*100)}%"></span></div><div class="sub" style="margin:4px 0 8px">Week ${wk} / 26 of clean monitoring</div>`;
 if(h.resolved)sv+=`<div class="trophy" style="margin:0">🏆 Permanently Solved</div>`+(off?`<button class="s" onclick="w(${id},'resolve',{on:false})">Undo (demo)</button>`:'');
 else if(off)sv+=`<button class="p" style="margin:0" ${can?'':'disabled'} title="${ok?'':'Unlocks after 26 weeks of clean monitoring — currently Week '+wk+'/26'}" onclick="w(${id},'resolve',{on:true})">Mark as Permanently Solved</button><div class="sub" style="margin-top:6px">${ok?(isClean(h)?'✅ 26 weeks reached - ready to mark as solved.':'Spot must be cleaned first.'):'🔒 Unlocks after 26 weeks of clean monitoring — currently Week '+wk+'/26'}</div>`;
 else sv+=`<div class="sub">${ok?'26 weeks reached - waiting for the officer to mark this solved.':'🔒 Officer can mark this solved after 26 weeks of clean monitoring (Week '+wk+'/26).'}</div>`;
 if(off)sv+=`<div class="dev"><b>🧪 Dev control</b> <span class="sub">- simulate weeks monitored</span><div class="row"><input type="range" min="0" max="26" value="${wk}" oninput="this.nextElementSibling.textContent='Week '+this.value" onchange="w(${id},'demoweeks',{weeks:this.value})"><b style="min-width:64px;text-align:right">Week ${wk}</b></div><button class="s" style="margin-top:6px" onclick="w(${id},'demoweeks',{weeks:null})">Reset to real data</button></div>`;
 return[['find','💬 Ground Findings',fd],['fixes','🛠️ Official Fixes',fi],['cam','📹 Surveillance',cam+logList(h)],['solved','🏆 Permanently Solved',sv]]}
function workTabs(h){const id=h.id,c=h.cctv,tot=k=>h.onboard.reduce((a,o)=>a+o[k],0);
 if(!isClean(h))return[['lock','🔒 Locked','<div class="sub">Unlocks once the cleanup is submitted and the spot moves to Cleaned.</div>']];
 const f=`<b>Trash Forensics</b><div class="sub">Tick what you found - likely sources appear automatically.</div>`+FOR.map((x,i)=>{const on=h.clues.some(k=>k.label==x[0]);return `<label class="ck"><input type="checkbox" ${on?'checked':''} onchange="w(${id},'clue',{label:FOR[${i}][0],source:FOR[${i}][1],remove:${on}})"> ${x[0].replace('&','&amp;')}${on?`<span class="badge">→ ${x[1]}</span>`:''}</label>`}).join('')
 +`<div class="row">${inp('cl'+id,'+ Add other clue (e.g. coconut shells)')}<button class="s" onclick="w(${id},'clue',{label:take('cl${id}'),custom:true})">+ Add Other Clue</button></div><div>${h.clues.filter(k=>k.custom).map(k=>`<span class="badge">${esc(k.label)} <a href="#" data-l="${esc(k.label)}" onclick="w(${id},'clue',{label:this.dataset.l,remove:true});return false">✕</a></span>`).join('')}</div>`;
 const ide=`<b>EcoSpot Signature Street Identity</b>`+IDN.map(([k,t])=>{const s=h.ident[k];return `<div class="card" style="padding:10px;margin:8px 0"><label class="ck"><input type="checkbox" ${s.done?'checked':''} onchange="w(${id},'ident',{key:'${k}',done:this.checked})"> ${t}</label><div class="two">${['before','after'].map(sd=>`<div><div class="sub">${sd=='before'?'Before':'After'}</div>${s[sd]?`<div class="fr l"><img src="${s[sd]}"></div>`:''}<input type="file" accept="image/*" onchange="idPhoto(${id},'${k}','${sd}',this)"></div>`).join('')}</div></div>`}).join('');
 const cc=`<b>Official CCTV &amp; 26-Week Log</b>`+(!c.requested?`<div><button class="s" onclick="w(${id},'cctv_req')">Request Official Surveillance</button></div>`:!c.mode?'<div class="sub">Request sent - awaiting Sanitary Officer approval.</div>':`<div class="badge">✔ ${CAM[c.mode]}</div><div class="row" style="margin-top:6px">${inp('wl'+id,'Week '+(c.log.length+1)+' update, e.g. Zero new dumps')}</div><label class="ck"><input type="checkbox" ${T['wc'+id]===false?'':'checked'} onchange="T['wc${id}']=this.checked"> No new dumps this week</label><button class="p" style="margin-top:0" onclick="wlog(${id})">Log Week ${c.log.length+1}</button>`)+logList(h)+`<div class="sub">6-month streak: ${weeks(h)}/26 weeks</div><div class="bar"><span style="width:${Math.min(100,weeks(h)/26*100)}%"></span></div>`;
 const on=`<b>Green Ambassador Onboarding</b>`+(!h.fixes.length?'<div class="sub">Unlocks once the officer assigns an alternative fix in the Joint Solution Canvas.</div>':`<div><span class="badge">🏠 ${tot('households')} households</span><span class="badge">🏪 ${tot('shops')} shops onboarded</span></div><div class="two" style="margin-top:6px"><input type="number" min="0" placeholder="Households visited" value="${esc(T['oh'+id]||'')}" oninput="T['oh${id}']=this.value"><input type="number" min="0" placeholder="Shops visited" value="${esc(T['os'+id]||'')}" oninput="T['os${id}']=this.value"></div><div class="row" style="margin-top:6px">${inp('on'+id,'Notes (optional)')}<button class="p" onclick="w(${id},'onboard',{households:take('oh${id}'),shops:take('os${id}'),notes:take('on${id}')})">Log visits</button></div>`+nf(h.onboard).map(o=>`<div class="rep">${o.households} homes, ${o.shops} shops · ${esc(o.notes||'—')} <span class="sub">${fmt(o.time)}</span></div>`).join(''));
 return[['for','🔍 Trash Forensics',f],['sig','🎨 EcoSpot Signature Makeover',ide],['cctv','📹 CCTV &amp; 26-Week Log',cc],['onb','🌱 Green Ambassador Onboarding',on]]}
function reportTabs(h){const c=causes(h),n=h.reports.length;
 const reps=nf(h.reports).map(x=>`<div class="rep"><b>${esc(x.by)}</b> <span class="sub">(${x.role}) · ${fmt(x.time)}</span><br>${esc(x.note||'—')}</div>`).join('');
 const qr=(C.id==h.id?crowdForm():`<button class="p" style="margin:0 0 8px" onclick="C={id:${h.id},reasons:[],who:'',other:''};render()">Report Root Cause (Neighbor/Shopkeeper)</button>`)+(nf(h.crowd).map(x=>`<div class="rep">${x.reasons.map(esc).join(', ')}<br><span class="sub">${x.who_when?esc(x.who_when)+' · ':''}${fmt(x.time)} · anonymous</span></div>`).join('')||'<div class="sub">No neighbor reports yet.</div>');
 const cl=(c.clues.length?c.clues.map(x=>`<span class="badge">${esc(x)}</span>`).join(''):'<div class="sub">No forensic clues logged yet.</div>')+(c.src.length?'<div class="tr"><span>Likely sources</span>'+c.src.map(x=>'• '+esc(x)).join('<br>')+'</div>':'')+(c.rep.length?'<div class="tr"><span>Neighbor-reported reasons</span>'+c.rep.map(([r,k])=>`• ${esc(r)} (${k})`).join('<br>')+'</div>':'');
 return[['reps',`📋 Reports (${n})`,reps],['qr',`📱 Neighbor QR Reports (${h.crowd.length})`,qr],['clues','🕵️ Root-Cause Clues',cl]]}
function extras(h){const r=S.me.role,id=h.id,o=[];
 if(r!='citizen')o.push(dd(id,1,'🤝 Joint Solution Canvas',canvasTabs(h)));
 if(r=='volunteer')o.push(dd(id,2,'🛠️ Permanent Solution &amp; Spot Transformation',workTabs(h)));
 o.push(dd(id,3,'📋 Reports &amp; Neighbor Root-Cause Clues',reportTabs(h)));return o.join('')}
const wlog=id=>w(id,'weeklog',{note:take('wl'+id),clean:T['wc'+id]!==false});

/* ---- splash, role video gate ---- */
function splashHTML(){const w='A place where citizens, volunteers and authorities build a clean India together'.split(' ');
 return `<div class="splash"><div class="sp-in"><div class="sp-logo">${LOGO(118,'#fff','#059669')}<div class="sp-title">EcoSpot</div></div><div class="sp-tag">Spot it. Solve it. Sustain it.</div>
 <h1 class="sp-head">${w.map((x,i)=>`<span style="animation-delay:${(1.2+i*.12).toFixed(2)}s">${x}</span>`).join(' ')}</h1><button class="sp-btn" onclick="endSplash()">Continue →</button></div></div>`}
function endSplash(){if(!S.splash)return;const el=document.querySelector('.splash');if(el)el.classList.add('out');setTimeout(()=>{S.splash=false;render();scrollTo(0,0)},450)}
const PURPOSE='EcoSpot doesn’t just sweep garbage away—it unites citizens, volunteers, and sanitary authorities to uncover why dumping happens, fix broken disposal systems, and monitor streets for 26 weeks until the problem is permanently solved.';
const CMP=[['Post-Cleanup Action','Leaves cleaned corners bare and unguarded, inviting fresh dumping within 24 hours.','Claims spots with the signature EcoSpot Green Frame, ground kolam, eye-level Reflection Mirror, and Neighbor QR Plaque.'],
 ['Root-Cause Discovery','Ignores why dumping happens because habitual dumpers refuse to answer surveys.','Deduces the source using Trash Forensics clues and anonymous Neighbor &amp; Shopkeeper QR reports.'],
 ['Long-Term Accountability','One-day cleanup drives end with zero follow-up or lasting proof.','Enforces 26 weeks (180 days) of official CCTV tracking and weekly audits before awarding the black Permanently Solved badge.'],
 ['Triage','Sends untrained volunteers into toxic waste or wastes city trucks on tiny piles.','Safely routes small domestic waste to Volunteers (teal) and heavy/hazardous waste to Professional Teams (indigo).'],
 ['Reporting','Floods authorities with dozens of duplicate complaints for the same pile.','Auto-clusters nearby reports within 100m into one Hotspot Card with bilingual English + Tamil GPS and 3–4 multi-angle photos.']];
/* one-page purpose + comparison screen (step 2 of onboarding, and re-openable from the top bar) */
const WHY=`<button class="s hb" onclick="openCmp()" title="Why EcoSpot? - purpose &amp; comparison">📊 Why EcoSpot?</button>`;
function openCmp(){closeDrawers();S.cmp=true;render();scrollTo(0,0)}
function okStart(){S.cmpSeen=true;S.cmp=false;render();scrollTo(0,0)}
function cmpHTML(){const u=S.me;
 return `<header><button class="logob" onclick="goHome()" title="Back to account selection">${LOGO(28,'#059669','#fff')}<span>EcoSpot</span></button>${u.id?`<div class="who">${esc(u.name)}<br>${RL(u)}</div>`:''}</header>
 <main class="cmpage"><h1 class="purp">${PURPOSE}</h1>
 <table class="cmpt"><thead><tr><th></th><th>❌ Without EcoSpot (Old Broken Cycle)</th><th>✅ With EcoSpot (Permanent Systemic Fix)</th></tr></thead><tbody>${CMP.map(r=>`<tr><td>${r[0]}</td><td>${r[1]}</td><td>${r[2]}</td></tr>`).join('')}</tbody></table>
 <button class="p okbtn" onclick="okStart()">OK, Let's Start →</button></main>`}
function gvEnded(){S.gvDone=true;const b=document.getElementById('enterBtn');if(b){b.disabled=false;b.title=''}const h=document.getElementById('gvHint');if(h)h.textContent='✅ Video complete - you can enter the dashboard.'}
function enterDash(){S.watched[S.me.role]=true;try{sessionStorage.setItem('ecospot_watched',JSON.stringify(S.watched))}catch(e){}S.guideOpen=false;S.gvDone=false;render();scrollTo(0,0)}
function openRoleGuide(){closeDrawers();S.guideOpen=true;S.gvDone=false;render();scrollTo(0,0)}
function gateHTML(){const u=S.me,rk=u.role,g=S.guides[rk]||{exists:false,file:rk+'_guide.mp4'},re=S.watched[rk],ok=re||S.gvDone||!g.exists;
 return `<header><button class="logob" onclick="goHome()" title="Back to account selection">${LOGO(28,'#059669','#fff')}<span>EcoSpot</span></button>${WHY}<div class="who">${esc(u.name)}<br>${RL(u)} · <a href="#" onclick="logout();return false">switch</a></div></header>
 <main class="gate"><div class="card"><h3>🎬 ${re?'Role Guide':'Welcome! Watch your role guide first'}</h3><div class="sub">${esc(RL(u))} walkthrough · about 1:20 min${re?'':' · required the first time you use this role'}</div>
 ${g.exists?`<video class="vid" controls preload="metadata" playsinline src="/guide-video/${rk}" onended="gvEnded()" style="margin-top:10px"></video>`:`<div class="vph" style="margin-top:10px"><div style="font-size:42px">🎬</div><b>Guide video coming soon</b><div class="sub">Add <code>${g.file}</code> to the <code>NIAT videos</code> folder next to <code>app.py</code>.</div></div>`}
 <div id="gvHint" class="sub" style="margin-top:8px">${ok?(g.exists?'':'No video yet - you can continue.'):'The button unlocks when the video ends.'}</div>
 <button id="enterBtn" class="p" ${ok?'':'disabled'} title="${ok?'':'Finish the video to unlock'}" onclick="enterDash()">✅ Enter Dashboard</button></div>
</main>`}

function render(){
 if(!S.me.id&&S.splash){$('#app').innerHTML=splashHTML();return}
 if(S.cmp||(!S.me.id&&!S.cmpSeen)){$('#app').innerHTML=cmpHTML();return}
 if(!S.me.id){$('#app').innerHTML=`<div class="login"><div class="lbrand">${LOGO(40,'#059669','#fff')}<span>EcoSpot</span><span style="flex:1"></span>${WHY}</div>
 <h1 class="lh">Civic waste reporting &amp; cleanup. Choose a demo account:</h1>${S.users.map(u=>`<button class="acct" onclick="login('${u.id}')"><b>${esc(u.name)}</b><br><span class="sub">${RL(u)}</span></button>`).join('')}</div>`;return}
 if(!S.watched[S.me.role]||S.guideOpen){$('#app').innerHTML=gateHTML();return}
 const TB=tabs();if(!S.tab||!TB.some(t=>t[0]==S.tab))S.tab=TB[0][0];const u=S.me,hs=S.hs;let body='';
 if(S.tab=='report')body=form();
 else if(S.tab=='comm')body=board('comm',hs);
 else if(S.tab=='mine'){const m=hs.filter(h=>h.reports.some(r=>r.by==u.name));body=u.role=='volunteer'?list(m,'You haven\'t filed any complaints yet.'):board('mine',m)}
 else if(S.tab=='dash'){const c=s=>hs.filter(h=>h.status==s).length;body=`<div class="card sub">${hs.length} hotspots · ${c('reported')} to route · ${c('assigned')} assigned · ${c('cleaned')} to monitor · ${c('monitored')} monitoring · <span class="solvedtxt">🏆 ${hs.filter(h=>h.resolved).length} Permanently Solved</span></div>`+board('dash',hs)}
 else if(S.tab=='fix')body=list(hs.filter(h=>['cleaned','monitored'].includes(h.status)),'No cleaned hotspots yet.');
 else if(S.tab=='open')body=list(hs.filter(h=>h.route=='volunteer'&&h.status=='assigned'&&!h.claimed.some(c=>c.user==u.id)),'No open drives right now.');
 else if(S.tab=='my')body=list(hs.filter(h=>h.claimed.some(c=>c.user==u.id)&&h.status=='assigned'),'No active drives. Finished drives move to Permanent fixes.');
 const sub=S.sub?`<div class="ban ok"><b>✅ Complaint successfully submitted!</b>${S.sub.merged?'<div class="sub">It was merged into an existing hotspot nearby.</div>':''}<div><button class="p" onclick="again()">File Another Complaint</button><button class="s" onclick="seeMine()">See My Complaints</button></div></div>`:'';
 const al=S.alert?`<div class="alertb"><span>🔔 <b>${S.alert.n}</b> new garbage dump${S.alert.n==1?'':'s'} reported since your last login at <b>${fmt(S.alert.since)}</b></span><button class="p" onclick="okAlert()">OK</button></div>`:'';
 $('#app').innerHTML=`${al}<header><button class="logob" onclick="goHome()" title="Back to account selection">${LOGO(28,'#059669','#fff')}<span>EcoSpot</span></button><button class="p hb" onclick="openRoleGuide()">🎬 Watch Role Guide</button>${WHY}<div class="who">${esc(u.name)}<br>${RL(u)} · <a href="#" onclick="logout();return false">switch</a></div></header><main>${sub}<nav>${TB.map(t=>`<button class="${S.tab==t[0]?'on':''}" onclick="S.tab='${t[0]}';S.sub=null;closeDrawers();render()">${t[1]}</button>`).join('')}</nav>${body}</main><datalist id="fx"><option value="Install a 240L covered bin"><option value="Adjust night-shift collection route"><option value="Add recycling partner pickup point"><option value="Install solar street light"></datalist>`;
 document.querySelectorAll('.board').forEach(b=>{b.scrollLeft=S.bs[b.id.slice(3)]||0})}
function again(){closeDrawers();S.sub=null;F=newForm();S.tab='report';render();scrollTo(0,0)}
function seeMine(){closeDrawers();S.sub=null;S.tab='mine';render();scrollTo(0,0)}
async function act(id,a,b={}){const y=scrollY;const r=await api(`/api/hotspots/${id}/${a}`,b);r.error?toast(r.error):toast('Done');await load();scrollTo(0,y);return r}
const route=(id,r)=>act(id,'route',{route:r,team:r=='pro'?$('#t'+id).value:null}),stat=(id,s)=>act(id,'status',{status:s}),claim=id=>act(id,'claim',{crew:$('#c'+id).value});
function down(file,cb){const rd=new FileReader();rd.onload=()=>{const im=new Image();im.onload=()=>{const k=Math.min(1,800/im.width),c=document.createElement('canvas');c.width=im.width*k;c.height=im.height*k;c.getContext('2d').drawImage(im,0,0,c.width,c.height);cb(c.toDataURL('image/jpeg',.7),im.width,im.height)};im.src=rd.result};rd.readAsDataURL(file)}
const after=(id,i)=>i.files[0]&&down(i.files[0],d=>{A[id]=d;render()});
async function doneDrive(id){const hh=S.hs.find(x=>x.id==id);if(!A[id]&&!(hh&&hh.sample_after))return toast('Please upload an after-cleanup photo first.');
 const r=await api(`/api/hotspots/${id}/complete`,{photo:A[id],notes:T['cn'+id]||''});if(r.error)return toast(r.error);
 delete A[id];T['cn'+id]='';toast('Submitted - moved to Permanent fixes, awaiting officer verification');S.tab='fix';await load();setTimeout(()=>document.getElementById('h'+id)?.scrollIntoView({behavior:'smooth',block:'start'}),60)}
function tog(t){F.types=F.types.includes(t)?F.types.filter(x=>x!=t):[...F.types,t];render()}
function gps(){if(!navigator.geolocation)return toast('GPS not supported');F.gpsMsg='Locating…';render();
 navigator.geolocation.getCurrentPosition(p=>{F.lat=+p.coords.latitude.toFixed(6);F.lng=+p.coords.longitude.toFixed(6);F.acc=Math.round(p.coords.accuracy);F.gpsMsg='';rev()},
 e=>{F.gpsMsg=e.code==1?'Location permission denied - type an address or enter coordinates.':'No GPS fix - try outdoors or enter the pin manually.';render()},
 {enableHighAccuracy:true,timeout:10000,maximumAge:0})}
const hav=(a,b,c,d)=>{const p=Math.PI/180,x=Math.sin((c-a)*p/2)**2+Math.cos(a*p)*Math.cos(c*p)*Math.sin((d-b)*p/2)**2;return 12742000*Math.asin(Math.sqrt(x))};
async function rev(){F.address='Looking up street…';F.address_ta='தேடுகிறது…';render();
 const co=(+F.lat).toFixed(6)+', '+(+F.lng).toFixed(6),g=async l=>{try{const r=await(await fetch(`https://nominatim.openstreetmap.org/reverse?format=jsonv2&zoom=18&accept-language=${l}&lat=${F.lat}&lon=${F.lng}`)).json();return(r.display_name||'').split(', ').slice(0,3).join(', ')}catch(e){return ''}};
 const [en,ta]=await Promise.all([g('en'),g('ta')]);
 const nb=S.hs.filter(h=>h.lat!=null&&hav(F.lat,F.lng,h.lat,h.lng)<=300).sort((x,y)=>hav(F.lat,F.lng,x.lat,x.lng)-hav(F.lat,F.lng,y.lat,y.lng))[0];
 F.address=en||(nb?nb.address:'Near '+co);F.address_ta=ta||(nb&&nb.address_ta)||(co+' அருகில்');render()}
function setPin(a,b){const n=v=>v===''||v==null||isNaN(v)?null:+(+v).toFixed(6);F.lat=n(a);F.lng=n(b);F.acc=null;F.lat!=null&&F.lng!=null?rev():render()}
const ori=(i,o)=>{F.photos[i].o=o;render()},rm=i=>{F.photos.splice(i,1);render()};
function pick(i){const room=4-F.photos.length;if(i.files.length>room)toast('Max 4 photos');[...i.files].slice(0,room).forEach(f=>down(f,(d,w,h)=>{F.photos.push({src:d,o:h>w?'p':'l'});render()}))}
async function submit(){if(F.photos.length<3)return toast('Please add 3–4 photos');const r=await api('/api/reports',F);if(r.error)return toast(r.error);
 S.sub={merged:r.merged};F=newForm();S.tab='report';await load();scrollTo(0,0)}
F=newForm();load();
</script></body></html>'''


@app.get("/")
def index():
    return PAGE


if __name__ == "__main__":
    app.run(debug=True)