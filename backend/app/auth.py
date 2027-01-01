"""Sign-in for the two panels. Customers never sign in here: their bank has already done that.

Every portal query takes the bank from the signed token, never from the request, so one bank
cannot read another bank's data by changing a parameter.
"""
import hashlib
import hmac
import os
import time

import jwt
from fastapi import Depends, HTTPException, Request

from .config import ADMIN_EMAIL, ADMIN_PASSWORD, BANKS, SESSION_SECRET
from .store import db

TOKEN_HOURS = 12


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    return salt.hex() + ":" + hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 120_000).hex()


def check_password(password: str, stored: str) -> bool:
    try:
        salt, _ = stored.split(":")
        return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)), stored)
    except ValueError:
        return False


def make_token(user: dict) -> str:
    return jwt.encode({"uid": user["id"], "exp": int(time.time()) + TOKEN_HOURS * 3600}, SESSION_SECRET, algorithm="HS256")


def seed() -> None:
    """Create the banks, the admin, and the officers named in the environment (used for the judges' logins)."""
    for bank_id, name in BANKS.items():
        db.run("INSERT INTO banks (bank_id, name, status) VALUES (?,?, 'ACTIVE') ON CONFLICT DO NOTHING", (bank_id, name))
    if not db.row("SELECT id FROM users WHERE email=?", (ADMIN_EMAIL,)):
        db.run("INSERT INTO users (email, name, pw, role, status, created) VALUES (?,?,?,?,?,?)",
               (ADMIN_EMAIL, "Service admin", hash_password(ADMIN_PASSWORD), "admin", "APPROVED", time.time()))
    for bank_id in BANKS:
        email, password = os.getenv(f"OFFICER_{bank_id}_EMAIL"), os.getenv(f"OFFICER_{bank_id}_PASSWORD")
        if email and password and not db.row("SELECT id FROM users WHERE email=?", (email,)):
            db.run("INSERT INTO users (email, name, pw, role, bank_id, status, created) VALUES (?,?,?,?,?,?,?)",
                   (email, f"{BANKS[bank_id]} fraud officer", hash_password(password), "officer", bank_id, "APPROVED", time.time()))


def current_user(request: Request) -> dict:
    token = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    try:
        uid = jwt.decode(token, SESSION_SECRET, algorithms=["HS256"])["uid"]
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Sign in first.") from exc
    user = db.row("SELECT id, email, name, role, bank_id, status FROM users WHERE id=?", (uid,))
    if not user:
        raise HTTPException(401, "Sign in first.")
    return user


def admin_only(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Only the service admin may do this.")
    return user


def officer_only(user: dict = Depends(current_user)) -> dict:
    """An approved officer of a bank whose portal is open. Checked on the server for every portal call."""
    if user["role"] != "officer" or not user["bank_id"]:
        raise HTTPException(403, "Only bank officers may open the bank portal.")
    if user["status"] != "APPROVED":
        raise HTTPException(403, "Your account is waiting for approval." if user["status"] == "PENDING" else "Your account is suspended.")
    bank = db.row("SELECT status FROM banks WHERE bank_id=?", (user["bank_id"],))
    if not bank or bank["status"] != "ACTIVE":
        raise HTTPException(403, "This bank's portal is suspended. Its cases are still handled by the service.")
    return user
