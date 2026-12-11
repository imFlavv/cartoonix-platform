import os, sys, json, asyncio
from motor.motor_asyncio import AsyncIOMotorClient
from dotenv import load_dotenv
load_dotenv("/app/backend/.env")
SID = sys.argv[1]
async def main():
    db = AsyncIOMotorClient(os.environ.get("MONGO_URL") or "mongodb://localhost:27017")[os.environ.get("DB_NAME") or "cartoonix"]
    t = await db.payment_transactions.find_one({"session_id": SID}, {"_id": 0})
    print(json.dumps(t, default=str, indent=1))
    print("ledger:", await db.points_ledger.count_documents({"session_id": SID}))
    print("audit:", [ {k: a.get(k) for k in ("action","source","delta","balance_after","purchase_id","stripe_ids")} async for a in db.nix_audit_log.find({"purchase_id": SID})])
    print("webhook events:", [ {k:e.get(k) for k in ("type","verified_via","status")} async for e in db.stripe_webhook_events.find({"object_id": SID})])
asyncio.run(main())
