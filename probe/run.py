"""Attack a transaction API and report money bugs: python -m probe.run [base_url]"""
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx


def account(c, balance):
    return c.post("/accounts", json={"owner": "probe", "balance": balance}).raise_for_status().json()["id"]


def pay(c, src, dst, amount, key=None):
    return c.post("/transfers", json={"src": src, "dst": dst, "amount": amount},
                  headers={"Idempotency-Key": key or str(uuid.uuid4())})


def balance(c, i):
    return c.get(f"/accounts/{i}").json()["balance"]


def storm(c, *args):
    with ThreadPoolExecutor(10) as ex:
        list(ex.map(lambda _: pay(c, *args), range(10)))


def retry_storm(c):
    a, b = account(c, 1000), account(c, 0)
    storm(c, a, b, 100, str(uuid.uuid4()))
    return balance(c, a) == 900


def double_spend(c):
    a, b = account(c, 100), account(c, 0)
    storm(c, a, b, 100)
    return balance(c, a) == 0 and balance(c, b) == 100


def limit_bypass(c):
    a, b = account(c, 1_000_000), account(c, 0)
    storm(c, a, b, 60_000)
    return balance(c, b) == 60_000


def ledger(c):
    return c.get("/reconcile").json()["ok"]


def run(client):
    return {f.__name__: f(client) for f in (retry_storm, double_spend, limit_bypass, ledger)}


if __name__ == "__main__":
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
    with httpx.Client(base_url=url, timeout=60) as c:
        results = run(c)
    for name, ok in results.items():
        print("PASS" if ok else "FAIL", name)
    sys.exit(0 if all(results.values()) else 1)
