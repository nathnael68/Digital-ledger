from contextlib import asynccontextmanager
import time
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from backend.app.core.config import settings
from backend.app.core.logging import logger
from backend.app.api.router import api_router
from backend.app.db.session import check_db_health


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting %s in %s mode...", settings.PROJECT_NAME, settings.ENVIRONMENT)
    db_ok = check_db_health()
    if db_ok:
        logger.info("Database connectivity verified successfully.")
        # Ensure all tables exist in PostgreSQL
        try:
            from backend.app.db.base import Base
            from backend.app.db.session import engine
            import backend.app.models  # registers all models
            Base.metadata.create_all(bind=engine)
            logger.info("Database tables verified/created successfully.")
        except Exception as ddl_err:
            logger.warning("Table creation notice: %s", str(ddl_err))

        try:
            import os
            from alembic.config import Config
            from alembic import command
            ini_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "alembic.ini"))
            if os.path.exists(ini_path):
                alembic_cfg = Config(ini_path)
                command.upgrade(alembic_cfg, "head")
                logger.info("Database schema migrated to latest head successfully.")
        except Exception as e:
            logger.info("Database migration check completed: %s", str(e))

        # Auto-provision initial administrator if configured via environment variables
        import os as _admin_os
        admin_u = _admin_os.getenv("INITIAL_ADMIN_USERNAME")
        admin_p = _admin_os.getenv("INITIAL_ADMIN_PASSWORD")
        if admin_u and admin_p:
            try:
                from sqlalchemy import select as _select
                from backend.app.core.security import hash_password as _hash_pw
                from backend.app.db.session import SessionLocal as _SessionLocal
                from backend.app.models.user import User as _User

                _admin_n = _admin_os.getenv("INITIAL_ADMIN_FULL_NAME", "Administrator").strip()
                _clean_u = admin_u.strip().lower()
                _adb = _SessionLocal()
                try:
                    _existing = _adb.scalar(_select(_User).where(_User.username == _clean_u))
                    if not _existing:
                        _adb.add(
                            _User(
                                username=_clean_u,
                                full_name=_admin_n,
                                password_hash=_hash_pw(admin_p),
                                role="admin",
                                is_active=True,
                            )
                        )
                        _adb.commit()
                        logger.info("Initial administrator '%s' provisioned automatically.", _clean_u)
                finally:
                    _adb.close()
            except Exception as admin_err:
                logger.warning("Admin bootstrap notice: %s", str(admin_err))

        # Seed initial catalog products if empty
        try:
            from backend.app.db.session import SessionLocal
            from backend.app.models.product import Product
            from decimal import Decimal
            seed_db = SessionLocal()
            try:
                if seed_db.query(Product).count() == 0:
                    sample_products = [
                        Product(name="RING 10MM", unit="pcs", default_price=Decimal("8.70"), is_active=True),
                        Product(name="RING 8MM", unit="pcs", default_price=Decimal("6.96"), is_active=True),
                        Product(name="Thermal Receipt Paper Roll 80mm", unit="pack", default_price=Decimal("850.00"), is_active=True),
                        Product(name="Glossy Photo Paper A4 220gsm", unit="pack", default_price=Decimal("1200.00"), is_active=True),
                        Product(name="Premium Banner Fabric 3.2m", unit="roll", default_price=Decimal("5400.00"), is_active=True),
                        Product(name="Self-Adhesive Vinyl Glossy", unit="roll", default_price=Decimal("3800.00"), is_active=True),
                    ]
                    seed_db.add_all(sample_products)
                    seed_db.commit()
                    logger.info("Seeded initial printing products into catalog.")
            finally:
                seed_db.close()
        except Exception as seed_err:
            logger.warning("Product catalog seed notice: %s", str(seed_err))
    else:
        logger.warning(
            "Initial database connection could not be established. "
            "Please ensure PostgreSQL is running and credentials are valid."
        )
    yield
    logger.info("Shutting down %s...", settings.PROJECT_NAME)


app = FastAPI(
    title=settings.PROJECT_NAME,
    version="1.0.0",
    description="Backend API engine for Delgone Digital Sales Ledger (Delgone Trading PLC)",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

# CORS Middleware Configuration
cors_kwargs = {
    "allow_credentials": True,
    "allow_methods": ["*"],
    "allow_headers": ["*"],
}

if settings.ENVIRONMENT == "production":
    import os as _os
    prod_origins = [str(origin) for origin in settings.CORS_ORIGINS]
    for _env_key in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL"):
        _host = (_os.getenv(_env_key) or "").strip()
        if _host:
            _url = _host if _host.startswith("http") else f"https://{_host}"
            if _url not in prod_origins:
                prod_origins.append(_url)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=prod_origins,
        **cors_kwargs,
    )
else:
    # In development / preview tunnels: support localhost, LAN IPs, and trycloudflare.com
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin) for origin in settings.CORS_ORIGINS],
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1|10\.\d+\.\d+\.\d+|172\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|.*\.trycloudflare\.com)(:\d+)?$",
        **cors_kwargs,
    )


# Security Headers Middleware
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
    if settings.ENVIRONMENT == "production":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


# Request timing and logging middleware
@app.middleware("http")
async def add_process_time_and_log(request: Request, call_next):
    start_time = time.time()
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.error("Unhandled error processing %s %s: %s", request.method, request.url.path, type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal Server Error"},
        )
    process_time = (time.time() - start_time) * 1000
    response.headers["X-Process-Time-Ms"] = f"{process_time:.2f}"
    logger.info(
        "%s %s -> Status %d (%.2f ms)",
        request.method,
        request.url.path,
        response.status_code,
        process_time,
    )
    return response


# Root endpoint redirecting or displaying high-level system info
@app.get("/", tags=["Root"])
def root():
    return {
        "project": settings.PROJECT_NAME,
        "version": "1.0.0",
        "status": "online",
        "docs": "/docs",
        "health": f"{settings.API_V1_STR}/health",
    }


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled Exception on %s %s: %s", request.method, request.url.path, type(exc).__name__)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal Server Error"},
    )


# Include API routes (/api/health, etc.)
app.include_router(api_router, prefix=settings.API_V1_STR)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=True)
