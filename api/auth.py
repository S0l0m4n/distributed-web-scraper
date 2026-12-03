"""Logins and roles for the API.

- Passwords are stored only as bcrypt hashes (a deliberately slow one-way function).
- Logging in returns a JWT: a short string carrying the user's name, role and expiry,
  signed with JWT_SECRET. Anyone can read it, but only the API can make a valid one
  (like a message with an HMAC), so checking it needs no database lookup.
- Endpoints declare the role they need with Depends(require_viewer) or
  Depends(require_admin). Admins pass every viewer check too.
"""
import os
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer

TOKEN_HOURS = 8  # a working day; then log in again
ALGORITHM = "HS256"  # HMAC with SHA-256, keyed with JWT_SECRET
BCRYPT_ROUNDS = 12  # cost: each +1 doubles the time to check (or guess) a password

# The two users and where their passwords come from (.env).
USERS = {"admin": "ADMIN_PASSWORD", "viewer": "VIEWER_PASSWORD"}

# Tells FastAPI (and Swagger's Authorize button) that tokens come from POST /auth/login
# and travel in the "Authorization: Bearer <token>" header.
bearer = OAuth2PasswordBearer(tokenUrl="auth/login")


def secret():
    key = os.environ.get("JWT_SECRET")
    if not key:
        raise RuntimeError("JWT_SECRET is not set (see .env.example)")
    return key


def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(BCRYPT_ROUNDS)).decode()


def seed_users(conn):
    """Create or update the admin and viewer users from ADMIN_PASSWORD and VIEWER_PASSWORD.
    Called when the API starts, so a password changed in .env applies after a restart."""
    for name, env_var in USERS.items():
        password = os.environ.get(env_var)
        if not password:
            raise RuntimeError(f"{env_var} is not set (see .env.example)")
        conn.execute(
            "INSERT INTO users (name, password_hash, role) VALUES (%s, %s, %s)"
            " ON CONFLICT (name) DO UPDATE SET password_hash = EXCLUDED.password_hash,"
            " role = EXCLUDED.role",
            (name, hash_password(password), name),
        )


def check_login(conn, name, password):
    """The user's role if name and password match, else None."""
    row = conn.execute(
        "SELECT password_hash, role FROM users WHERE name = %s", (name,)
    ).fetchone()
    if row is None or not bcrypt.checkpw(password.encode(), row[0].encode()):
        return None
    return row[1]


def make_token(name, role, hours=TOKEN_HOURS):
    expires = datetime.now(timezone.utc) + timedelta(hours=hours)
    return jwt.encode({"sub": name, "role": role, "exp": expires}, secret(), ALGORITHM)


def current_user(token: str = Depends(bearer)):
    """The {"name", "role"} in a valid token. 401 if the token is missing, forged or
    expired (FastAPI's bearer check already answers 401 when there's no token)."""
    try:
        claims = jwt.decode(token, secret(), algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:  # bad signature, expired, malformed ...
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token",
                            headers={"WWW-Authenticate": "Bearer"})
    return {"name": claims["sub"], "role": claims["role"]}


def require_viewer(user=Depends(current_user)):
    """Any logged-in user: viewers and admins."""
    return user


def require_admin(user=Depends(current_user)):
    if user["role"] != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    return user
