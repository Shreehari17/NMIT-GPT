
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from backend.routes.ask import router as ask_router
from backend.routes.debug import router as debug_router
from backend.routes.auth import router as auth_router
from backend.routes.health import router as health_router


app = FastAPI(title="NMIT-GPT Backend")


# ============================================================
# CORS CONFIGURATION
# ============================================================

_default_origins = (
    "http://localhost:8000,"
    "http://localhost:5500,"
    "http://127.0.0.1:5500,"
    "http://localhost:3000"
)

ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "ALLOWED_ORIGINS", _default_origins
    ).split(",")
    if origin.strip()
]

print("Allowed CORS origins:", ALLOWED_ORIGINS)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# ============================================================
# ENVIRONMENT CONFIGURATION
# ============================================================

LITE_MODE = os.getenv(
    "LITE_MODE", "false"
).lower() == "true"

ENABLE_TIMETABLE_ROUTES = os.getenv(
    "ENABLE_TIMETABLE_ROUTES", "false"
).lower() == "true"

ENABLE_DEBUG_ROUTES = os.getenv(
    "ENABLE_DEBUG_ROUTES", "false"
).lower() == "true"


# ============================================================
# CORE ROUTES
# ============================================================

app.include_router(ask_router)
app.include_router(auth_router)
app.include_router(health_router)


# ============================================================
# HEAVY ADMIN ROUTES
# ============================================================

if not LITE_MODE:

    from backend.routes.admin_upload import (
        router as admin_router
    )

    from backend.routes.admin_calendar import (
        router as admin_calendar_router
    )

    from backend.routes.admin_circulars import (
        router as admin_circulars_router
    )

    app.include_router(admin_router)
    app.include_router(admin_calendar_router)
    app.include_router(admin_circulars_router)


# ============================================================
# TIMETABLE ROUTES
# Independently enabled, including in LITE_MODE.
# ============================================================

if not LITE_MODE or ENABLE_TIMETABLE_ROUTES:

    from backend.routes.admin_timetable import (
        router as admin_timetable_router
    )

    app.include_router(admin_timetable_router)


# ============================================================
# DEBUG ROUTES
# ============================================================

if ENABLE_DEBUG_ROUTES:
    app.include_router(debug_router)


# ============================================================
# FRONTEND ROUTES
# ============================================================

FRONTEND_DIR = (
    Path(__file__).resolve().parent.parent / "frontend"
)


@app.get("/", include_in_schema=False)
@app.get("/nmit-gpt.html", include_in_schema=False)
def student_frontend():
    return FileResponse(
        FRONTEND_DIR / "nmit-gpt.html"
    )


@app.get("/admin", include_in_schema=False)
@app.get("/admin.html", include_in_schema=False)
def admin_frontend():
    return FileResponse(
        FRONTEND_DIR / "admin.html"
    )
