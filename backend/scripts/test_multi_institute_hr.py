"""Verify multi-institute HR access: /api/entities lists both institutes and
X-Entity-Id switches the data scope."""
import asyncio, json, os, sys, urllib.request, uuid, bcrypt
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv

load_dotenv('/app/backend/.env')
PRIMARY = 'entity_a1b1dc51'   # Sanjay Ghodawat Junior College
EXTRA = 'entity_5b6eba04'     # Sanjay Ghodawat Institute (SGI)
EMAIL = 'hr.multi@sginstitute.in'

API = None
for line in open('/app/frontend/.env'):
    if line.startswith('REACT_APP_BACKEND_URL='):
        API = line.split('=', 1)[1].strip().rstrip('/')


def call(method, path, token=None, body=None, entity=None, expect=200):
    req = urllib.request.Request(f"{API}{path}", method=method)
    req.add_header("Content-Type", "application/json")
    req.add_header("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if entity:
        req.add_header("X-Entity-Id", entity)
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=60) as r:
            out, code = json.loads(r.read() or b'null'), r.status
    except urllib.error.HTTPError as e:
        out, code = e.read().decode()[:300], e.code
    ok = code == expect
    print(f"{'PASS' if ok else 'FAIL'} {method} {path}{' [X-Entity-Id]' if entity else ''} -> {code}" + ("" if ok else f"  {out}"))
    if not ok:
        sys.exit(1)
    return out


async def seed():
    c = AsyncIOMotorClient(os.environ['MONGO_URL'])
    db = c[os.environ['DB_NAME']]
    existing = await db.users.find_one({"email": EMAIL}, {"_id": 0, "user_id": 1})
    await db.users.update_one({"email": EMAIL}, {"$set": {
        "user_id": (existing or {}).get("user_id") or f"user_{uuid.uuid4().hex[:12]}",
        "email": EMAIL, "name": "Multi Institute HR", "role": "hr",
        "entity_id": PRIMARY, "extra_entity_ids": [EXTRA],
        "password_hash": bcrypt.hashpw(b"hr123", bcrypt.gensalt()).decode(),
        "is_active": True, "is_approved": True, "must_change_password": False,
        "approval_status": "approved",
    }}, upsert=True)
    print("seeded", EMAIL, "primary", PRIMARY, "extra", [EXTRA])

asyncio.run(seed())

tok = call("POST", "/api/auth/login", body={"email": EMAIL, "password": "hr123"})["access_token"]

ents = call("GET", "/api/entities", tok)
ids = {e["entity_id"] for e in ents}
assert PRIMARY in ids and EXTRA in ids, ids
print(f"   HR sees {len(ids)} institutes: {[e['name'] for e in ents]}")

a = call("GET", "/api/employees", tok)
b = call("GET", "/api/employees", tok, entity=EXTRA)
ea = {e.get("entity_id") for e in a}
eb = {e.get("entity_id") for e in b}
print(f"   default scope entities={ea} count={len(a)}")
print(f"   switched scope entities={eb} count={len(b)}")
assert ea == {PRIMARY}, ea
assert eb == {EXTRA}, eb

out = call("GET", "/api/employees", tok, entity="entity_f4d458e5", expect=200)
print(f"   out-of-scope entity header ignored -> {len({e.get('entity_id') for e in out})} entity in result")
assert {e.get("entity_id") for e in out} == {PRIMARY}

print("\nMULTI-INSTITUTE HR ACCESS CHECKS PASSED")
