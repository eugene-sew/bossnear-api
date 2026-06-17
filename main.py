from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine, Column, Integer, Float, Boolean, String, DateTime, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from pydantic import BaseModel
from datetime import datetime
from typing import Optional
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./data/bossnear.db")
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


# --- Models ---

class BossStatusRow(Base):
    __tablename__ = "boss_status"
    id               = Column(Integer, primary_key=True, default=1)
    is_boss_near     = Column(Boolean, default=False)
    alert_level      = Column(Integer, default=0)  # 0=safe 1=zone 2=caution 3=danger
    latitude         = Column(Float, nullable=True)
    longitude        = Column(Float, nullable=True)
    location_name    = Column(String, nullable=True)
    location_address = Column(String, nullable=True)
    platform         = Column(String, default="ios")
    last_updated     = Column(DateTime, default=datetime.utcnow)


class LocationEvent(Base):
    __tablename__ = "location_events"
    id               = Column(Integer, primary_key=True, autoincrement=True)
    is_boss_near     = Column(Boolean)
    alert_level      = Column(Integer, default=0)
    latitude         = Column(Float, nullable=True)
    longitude        = Column(Float, nullable=True)
    location_name    = Column(String, nullable=True)
    location_address = Column(String, nullable=True)
    platform         = Column(String, default="ios")
    timestamp        = Column(DateTime, default=datetime.utcnow)


Base.metadata.create_all(bind=engine)


def _migrate():
    """SQLite doesn't auto-add columns — run this at startup to patch older DBs."""
    migrations = [
        "ALTER TABLE boss_status ADD COLUMN alert_level INTEGER DEFAULT 0",
        "ALTER TABLE location_events ADD COLUMN alert_level INTEGER DEFAULT 0",
    ]
    with engine.connect() as conn:
        for sql in migrations:
            try:
                conn.execute(text(sql))
                conn.commit()
            except Exception:
                pass  # column already exists

_migrate()


# --- Schemas ---

class LocationUpdateIn(BaseModel):
    is_boss_near: bool
    alert_level: int = 0          # 0=safe 1=zone(600m) 2=caution(400m) 3=danger(300m)
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    location_name: Optional[str] = None
    location_address: Optional[str] = None
    platform: str = "ios"


class StatusOut(BaseModel):
    is_boss_near: bool
    alert_level: int
    location_name: Optional[str]
    location_address: Optional[str]
    latitude: Optional[float]
    longitude: Optional[float]
    platform: str
    last_updated: datetime

    class Config:
        from_attributes = True


class EventOut(BaseModel):
    id: int
    is_boss_near: bool
    location_name: Optional[str]
    platform: str
    timestamp: datetime

    class Config:
        from_attributes = True


# --- App ---

app = FastAPI(title="BossNear API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/health")
def health():
    return {"status": "ok", "time": datetime.utcnow().isoformat()}


@app.post("/location", summary="iOS publishes geofence state")
def update_location(payload: LocationUpdateIn, db: Session = Depends(get_db)):
    # Upsert current status (always row id=1)
    status = db.query(BossStatusRow).filter_by(id=1).first()
    if not status:
        status = BossStatusRow(id=1)
        db.add(status)

    status.is_boss_near     = payload.is_boss_near
    status.alert_level      = payload.alert_level
    status.latitude         = payload.latitude
    status.longitude        = payload.longitude
    status.location_name    = payload.location_name
    status.location_address = payload.location_address
    status.platform         = payload.platform
    status.last_updated     = datetime.utcnow()

    # Append to event log
    db.add(LocationEvent(**payload.model_dump()))
    db.commit()

    return {"ok": True, "is_boss_near": payload.is_boss_near, "alert_level": payload.alert_level}


@app.get("/status", response_model=StatusOut, summary="All clients poll this")
def get_status(db: Session = Depends(get_db)):
    status = db.query(BossStatusRow).filter_by(id=1).first()
    if not status:
        raise HTTPException(status_code=404, detail="No status published yet")
    return status


@app.get("/history", response_model=list[EventOut], summary="Recent events")
def get_history(limit: int = 20, db: Session = Depends(get_db)):
    return db.query(LocationEvent).order_by(LocationEvent.timestamp.desc()).limit(limit).all()


@app.delete("/status", summary="Reset boss status")
def reset_status(db: Session = Depends(get_db)):
    db.query(BossStatusRow).filter_by(id=1).delete()
    db.commit()
    return {"ok": True}
