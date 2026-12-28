"""Small transaction API. UNSAFE=1 plants bugs so the probe has something to catch."""
import os
import sqlite3
import time
from contextlib import contextmanager

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

DB = os.getenv("DB_PATH", "txn.db")
DAILY_LIMIT = 100_000
UNSAFE = os.getenv("UNSAFE") == "1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, owner TEXT, opening INTEGER, balance INTEGER);
CREATE TABLE IF NOT EXISTS transfers(id INTEGER PRIMARY KEY, src INTEGER, dst INTEGER, amount INTEGER,
  idem_key TEXT, day TEXT DEFAULT (date('now')));
"""

app = FastAPI(title="TxnProbe API")


@contextmanager
def db(write=False):
    con = sqlite3.connect(DB, timeout=30, isolation_level=None)
    try:
        con.executescript(SCHEMA)
        # IMMEDIATE takes the write lock first, so check-then-debit cannot race
        if write and not UNSAFE:
            con.execute("BEGIN IMMEDIATE")
        yield con
        if con.in_transaction:
            con.execute("COMMIT")
    finally:
        con.close()  # an uncommitted transaction is rolled back


class NewAccount(BaseModel):
    owner: str = Field(min_length=1)
    balance: int = Field(ge=0)  # money in paise, never floats


class Transfer(BaseModel):
    src: int
    dst: int
    amount: int = Field(gt=0)


@app.post("/accounts", status_code=201)
def create_account(a: NewAccount):
    with db(write=True) as con:
        cur = con.execute("INSERT INTO accounts(owner,opening,balance) VALUES(?,?,?)",
                          (a.owner, a.balance, a.balance))
        return {"id": cur.lastrowid, "balance": a.balance}


@app.get("/accounts/{account_id}")
def get_account(account_id: int):
    with db() as con:
        row = con.execute("SELECT balance FROM accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise HTTPException(404, "account not found")
    return {"id": account_id, "balance": row[0]}


@app.post("/transfers", status_code=201)
def transfer(t: Transfer, idempotency_key: str = Header(min_length=1)):
    if t.src == t.dst:
        raise HTTPException(422, "same account")
    with db(write=True) as con:
        if not UNSAFE:
            old = con.execute("SELECT id,src,dst,amount FROM transfers WHERE idem_key=?",
                              (idempotency_key,)).fetchone()
            if old:
                if old[1:] != (t.src, t.dst, t.amount):
                    raise HTTPException(409, "key reused with a different request")
                return {"id": old[0]}
        src = con.execute("SELECT balance FROM accounts WHERE id=?", (t.src,)).fetchone()
        dst = con.execute("SELECT 1 FROM accounts WHERE id=?", (t.dst,)).fetchone()
        if not src or not dst:
            raise HTTPException(404, "account not found")
        if src[0] < t.amount:
            raise HTTPException(400, "insufficient funds")
        spent = con.execute("SELECT COALESCE(SUM(amount),0) FROM transfers "
                            "WHERE src=? AND day=date('now')", (t.src,)).fetchone()[0]
        if spent + t.amount > DAILY_LIMIT:
            raise HTTPException(400, "daily limit exceeded")
        if UNSAFE:
            time.sleep(0.05)  # widens the race window
        con.execute("UPDATE accounts SET balance=balance-? WHERE id=?", (t.amount, t.src))
        con.execute("UPDATE accounts SET balance=balance+? WHERE id=?", (t.amount, t.dst))
        cur = con.execute("INSERT INTO transfers(src,dst,amount,idem_key) VALUES(?,?,?,?)",
                          (t.src, t.dst, t.amount, idempotency_key))
        return {"id": cur.lastrowid}


@app.get("/reconcile")
def reconcile():
    """Every balance must equal opening + money in - money out."""
    with db() as con:
        bad = con.execute("""SELECT id FROM accounts a WHERE balance != opening
          + (SELECT COALESCE(SUM(amount),0) FROM transfers WHERE dst=a.id)
          - (SELECT COALESCE(SUM(amount),0) FROM transfers WHERE src=a.id)""").fetchall()
    return {"ok": not bad, "mismatched": [r[0] for r in bad]}
