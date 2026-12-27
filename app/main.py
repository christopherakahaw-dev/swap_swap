"""The website. Run with: uvicorn app.main:app"""
import os
import secrets
import sqlite3
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth
from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import rounds
from .db import connect, load_times, transaction
from .matcher import PROTECTED_AFTER, clashes
from .seed import add_request, add_student, give_timetable, seed

HERE = Path(__file__).parent
env_file = HERE.parent / ".env"
if env_file.exists():
    for line in env_file.read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())

DEMO = os.environ.get("DEMO_LOGIN") == "1"
TENANT = os.environ.get("MS_TENANT_ID", "")
ADMINS = {a.strip() for a in os.environ.get("ADMIN_ACCOUNT_IDS", "").split(",") if a.strip()}
SECRET = os.environ.get("SESSION_SECRET", "")
MAX_CHOICES = 5
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

if not SECRET:
    if not DEMO:
        raise RuntimeError("Set SESSION_SECRET, or DEMO_LOGIN=1 for the demo")
    SECRET = secrets.token_hex(32)
if TENANT in ("common", "organizations", "consumers"):
    raise RuntimeError("MS_TENANT_ID must be one organisation's ID, or anyone could sign in")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
# SameSite=lax stops other websites from submitting our forms.
app.add_middleware(SessionMiddleware, secret_key=SECRET, same_site="lax",
                   https_only=not DEMO, max_age=8 * 3600)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(HERE / "templates")

oauth = OAuth()
if TENANT:
    oauth.register(
        "microsoft",
        client_id=os.environ["MS_CLIENT_ID"],
        client_secret=os.environ["MS_CLIENT_SECRET"],
        server_metadata_url=f"https://login.microsoftonline.com/{TENANT}/v2.0/.well-known/openid-configuration",
        client_kwargs={"scope": "openid profile email"},
    )


def database():
    con = connect()
    try:
        yield con
    finally:
        con.close()


DB = Annotated[sqlite3.Connection, Depends(database)]


def current_student(request: Request, con: DB):
    row = con.execute("SELECT * FROM student WHERE account_id = ?",
                      (request.session.get("account", ""),)).fetchone()
    if row is None:
        raise HTTPException(303, headers={"Location": "/login"})
    return row


Student = Annotated[sqlite3.Row, Depends(current_student)]


def require_admin(request: Request):
    account = request.session.get("account", "")
    if not (DEMO and account == "demo:admin") and account.removeprefix("ms:") not in ADMINS:
        raise HTTPException(403, "Only approved accounts can run matching")


def page(request, template, **data):
    account = request.session.get("account", "")
    data |= {
        "demo": DEMO, "account": account, "flash": request.session.pop("flash", None),
        "is_admin": (DEMO and account == "demo:admin") or account.removeprefix("ms:") in ADMINS,
        "matching_time": os.environ.get("MATCHING_TIME", "8pm"),
        "protected_after": PROTECTED_AFTER,
    }
    return templates.TemplateResponse(request, template, data)


def go(url, request=None, flash=None):
    if flash:
        request.session["flash"] = flash
    return RedirectResponse(url, 303)


def when(slots):
    clock = lambda t: f"{t // 60:02}:{t % 60:02}"
    return ", ".join(
        f"{DAYS[d]} {clock(s)}–{clock(e)}" + ("" if w == "all" else f" ({w} weeks)")
        for d, s, e, w in slots)


def timetable(items):
    """Lay out (slots, details) pairs on a Monday to Friday grid of half hours."""
    flat = [(slot, info) for slots, info in items for slot in slots]
    first = min([s for (_, s, _, _), _ in flat] + [540]) // 60 * 60
    last = -(-max([e for (_, _, e, _), _ in flat] + [1020]) // 60) * 60
    row = lambda t: (t - first) // 30 + 2  # row 1 holds the day names
    return {
        "days": DAYS[:max([5] + [d + 1 for (d, _, _, _), _ in flat])],
        "hours": [(row(t), f"{t // 60:02}:00") for t in range(first, last, 60)],
        "blocks": [info | {"column": d + 2, "row": row(s), "end": row(e), "weeks": w,
                           "when": when([(d, s, e, w)])}
                   for (d, s, e, w), info in sorted(flat, key=lambda x: x[0][:2])],
    }


# --- Sign-in ---------------------------------------------------------------

@app.get("/login")
def login_page(request: Request, con: DB):
    people = con.execute("SELECT * FROM student WHERE account_id LIKE 'demo:%' ORDER BY id").fetchall()
    return page(request, "login.html", people=people if DEMO else [], microsoft=bool(TENANT))


@app.post("/login/demo")
def demo_login(request: Request, con: DB, account: Annotated[str, Form()]):
    known = account == "demo:admin" or con.execute(
        "SELECT 1 FROM student WHERE account_id = ?", (account,)).fetchone()
    if not DEMO or not account.startswith("demo:") or not known:
        raise HTTPException(404)
    request.session.clear()
    request.session["account"] = account
    return go("/admin" if account == "demo:admin" else "/")


@app.get("/login/microsoft")
async def microsoft_login(request: Request):
    if not TENANT:
        raise HTTPException(404)
    return await oauth.microsoft.authorize_redirect(request, str(request.url_for("microsoft_callback")))


@app.get("/login/microsoft/callback")
async def microsoft_callback(request: Request, con: DB):
    if not TENANT:
        raise HTTPException(404)
    try:
        # Authlib checks the signature, issuer, audience, expiry and nonce.
        token = await oauth.microsoft.authorize_access_token(request)
    except OAuthError:
        return go("/login", request, "Microsoft sign-in didn't work. Please try again.")
    user = token["userinfo"]
    if user.get("tid") != TENANT:
        return go("/login", request, "Please use your university account.")
    account = f"ms:{user['oid']}"
    with transaction(con):
        if not con.execute("SELECT 1 FROM student WHERE account_id = ?", (account,)).fetchone():
            email = user.get("email") or user.get("preferred_username", "")
            sid = add_student(con, account, user.get("name", "Student"), "Unknown", email)
            give_timetable(con, sid)
    request.session.clear()
    request.session["account"] = account
    return go("/")


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return go("/login")


# --- Student pages -----------------------------------------------------------

def active_requests(con, sid):
    found = {}
    for r in con.execute("SELECT * FROM request WHERE student = ? AND status = 'active'", (sid,)):
        choices = [c["idx"] for c in con.execute(
            "SELECT idx FROM choice WHERE request = ? ORDER BY rank", (r["id"],))]
        found[r["module"]] = dict(r) | {"choices": choices}
    return found


def clash_modules(number, module, held, times):
    return [m for m, h in held.items() if m != module and clashes(times[number], times[h])]


@app.get("/")
def home(request: Request, con: DB, student: Student):
    times, active = load_times(con), active_requests(con, student["id"])
    held = rounds.load_enrolled(con)[student["id"]]
    names = dict(con.execute("SELECT code, name FROM module").fetchall())
    modules = []
    for code, number in sorted(held.items()):
        req = active.get(code)
        warnings = []
        if req:
            partner = next((m for m, o in active.items()
                            if m != code and req["link"] and o["link"] == req["link"]), None)
            req["partner"] = partner
            for c in req["choices"]:
                for m in clash_modules(c, code, held, times):
                    if m != partner:
                        warnings.append((c, m, held[m]))
        modules.append({"code": code, "name": names[code], "index": number,
                        "when": when(times[number]), "request": req, "warnings": warnings})
    results = con.execute(
        """SELECT res.*, r.module FROM result res JOIN request r ON r.id = res.request
           WHERE r.student = ? ORDER BY res.round DESC, r.module LIMIT 10""", (student["id"],)).fetchall()
    grid = timetable([(times[m["index"]], {
        "code": m["code"], "index": m["index"], "href": f"/modules/{quote(m['code'])}",
        "label": "Waiting" if m["request"] else "", "state": "waiting" if m["request"] else "",
    }) for m in modules])
    return page(request, "home.html", student=student, results=results, grid=grid,
                requested=[m for m in modules if m["request"]])


@app.get("/modules/{code}")
def module_page(request: Request, con: DB, student: Student, code: str, link: str = ""):
    held = rounds.load_enrolled(con)[student["id"]]
    if code not in held:
        raise HTTPException(404)
    times, free, active = load_times(con), rounds.load_free(con), active_requests(con, student["id"])
    mine = active.get(code)
    options = con.execute(
        """SELECT i.number,
             (SELECT COUNT(*) FROM choice c JOIN request r ON r.id = c.request
              WHERE c.idx = i.number AND r.status = 'active') AS wanted,
             (SELECT COUNT(*) FROM request r JOIN enrolment e
                ON e.student = r.student AND e.module = r.module
              WHERE e.idx = i.number AND r.status = 'active') AS leaving
           FROM idx i WHERE i.module = ? AND i.number != ? AND (i.college IS NULL OR i.college = ?)
           ORDER BY i.number""", (code, held[code], student["college"])).fetchall()
    rows = [dict(o) | {"when": when(times[o["number"]]), "free": max(0, free[o["number"]]),
                       "clashes": clash_modules(o["number"], code, held, times)} for o in options]
    current_link = next((m for m, o in active.items()
                         if m != code and mine and mine["link"] and o["link"] == mine["link"]), None)
    linkable = [m for m, o in active.items() if m != code and (not o["link"] or m == current_link)]
    grid = timetable(
        [(times[h], {"code": m, "index": h, "state": "current" if m == code else "other"})
         for m, h in sorted(held.items())]
        # Hidden until the student picks that index.
        + [(times[o["number"]], {"code": code, "index": o["number"], "preview": True,
                                 "state": "preview clash" if o["clashes"] else "preview"})
           for o in rows])
    return page(request, "module.html", grid=grid, code=code, current=held[code], when=when(times[held[code]]),
                rows=rows, mine=mine, linkable=linkable, link=current_link or link,
                name=con.execute("SELECT name FROM module WHERE code = ?", (code,)).fetchone()[0],
                ranks=range(1, min(MAX_CHOICES, len(rows)) + 1))


@app.post("/modules/{code}")
def save_request(request: Request, con: DB, student: Student, code: str,
                 choice: Annotated[list[str], Form()], link: Annotated[str, Form()] = ""):
    back = f"/modules/{quote(code)}"
    wanted = [c for c in choice if c]
    if not wanted:
        return go(back, request, "Pick at least one index.")
    if len(set(wanted)) != len(wanted) or len(wanted) > MAX_CHOICES:
        return go(back, request, "Pick each index only once.")
    with transaction(con):
        held = rounds.load_enrolled(con)[student["id"]]
        allowed = {r["number"] for r in con.execute(
            "SELECT number FROM idx WHERE module = ? AND (college IS NULL OR college = ?)",
            (code, student["college"]))}
        if code not in held or held[code] in wanted or not set(wanted) <= allowed:
            raise HTTPException(400, "You can't request those indexes")
        active = active_requests(con, student["id"])
        mine, partner = active.get(code), active.get(link)
        if link and (partner is None or link == code
                     or (partner["link"] and (not mine or mine["link"] != partner["link"]))):
            raise HTTPException(400, "You can't link those requests")
        if mine:  # editing keeps the waiting time
            rid = mine["id"]
            con.execute("DELETE FROM choice WHERE request = ?", (rid,))
            con.executemany("INSERT INTO choice VALUES (?, ?, ?)",
                            [(rid, c, rank) for rank, c in enumerate(wanted, 1)])
            if mine["link"]:
                con.execute("UPDATE request SET link = NULL WHERE link = ?", (mine["link"],))
        else:
            rid = add_request(con, student["id"], code, wanted)
        if partner:
            con.execute("UPDATE request SET link = ? WHERE id IN (?, ?)", (rid, rid, partner["id"]))
    return go("/", request, f"Saved your request for {code}. You don't need to submit it again.")


@app.post("/modules/{code}/cancel")
def cancel_request(request: Request, con: DB, student: Student, code: str):
    with transaction(con):
        mine = active_requests(con, student["id"]).get(code)
        if mine:
            con.execute("UPDATE request SET status = 'cancelled' WHERE id = ? OR (link = ? AND status = 'active')",
                        (mine["id"], mine["link"]))
    return go("/", request, f"Cancelled your request for {code}"
              + (" and the one linked to it." if mine and mine["link"] else "."))


# --- Admin -------------------------------------------------------------------

@app.get("/admin", dependencies=[Depends(require_admin)])
def admin_page(request: Request, con: DB):
    latest = con.execute("SELECT * FROM round ORDER BY id DESC LIMIT 1").fetchone()
    results = con.execute(
        """SELECT res.*, r.module, s.name, r.link FROM result res JOIN request r ON r.id = res.request
           JOIN student s ON s.id = r.student WHERE res.round = ?
           ORDER BY res.to_idx IS NULL, s.account_id NOT LIKE 'demo:%', r.module, res.request""",
        (latest["id"] if latest else 0,)).fetchall()
    kinds = {}
    for r in results:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    waiting = con.execute("SELECT COUNT(*) FROM request WHERE status = 'active'").fetchone()[0]
    return page(request, "admin.html", latest=latest, results=results, waiting=waiting,
                kinds=sorted(kinds.items(), key=lambda k: (k[0] == "Not matched", -k[1])))


@app.post("/admin/run", dependencies=[Depends(require_admin)])
def run_matching(request: Request, con: DB):
    try:
        rounds.run_round(con)
    except (rounds.SwapError, RuntimeError) as error:
        return go("/admin", request, f"Matching stopped and nothing was changed. {error}")
    return go("/admin", request, "Matching finished.")


@app.post("/admin/reset", dependencies=[Depends(require_admin)])
def reset(request: Request, con: DB):
    if not DEMO:
        raise HTTPException(404)
    seed(con)
    return go("/admin", request, "The demo is back to the start.")
