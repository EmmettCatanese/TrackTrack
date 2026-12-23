"""
Endpoints:
    GET /health                                  liveness check
    GET /predict?station=NYK&train_num=868       single prediction
    GET /upcoming?station=NYK&limit=10           next N trains at a station
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from predictor import predict

DB_PATH = Path("lirr.db")


def get_conn():
    """One read-only connection per request.

    FastAPI runs sync endpoints on a thread pool, so a single shared
    connection gets used by many threads at once. SQLite connections are
    not safe for that: it corrupts the connection's state (wrong/empty
    results) and eventually segfaults the process. Opening a connection is
    cheap, so each request gets its own.
    """
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


app = FastAPI(title="LIRR Track Predictor")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/health")
def health(conn: sqlite3.Connection = Depends(get_conn)):
    row = conn.execute(
        "SELECT COUNT(*) AS n, MAX(observed_at) AS latest FROM events"
    ).fetchone()
    return {
        "ok": True,
        "events_total": row["n"],
        "latest_event_unix": row["latest"],
        "latest_event_local": (
            datetime.fromtimestamp(row["latest"]).isoformat() if row["latest"] else None
        ),
    }


@app.get("/predict")
def predict_endpoint(
    station: str = Query(..., description="station code, e.g. NYK"),
    train_num: str = Query(..., description="train number, e.g. 868"),
    conn: sqlite3.Connection = Depends(get_conn),
):
    p = predict(conn, train_num, station.upper())
    return asdict(p)


@app.get("/upcoming")
def upcoming(
    station: str = Query(..., description="station code"),
    limit: int = Query(10, ge=1, le=30),
    window_hours: int = Query(2, ge=1, le=6),
    conn: sqlite3.Connection = Depends(get_conn),
):
    """Predictions for trains departing the station in the next `window_hours`."""
    station = station.upper()
    now = int(datetime.now().timestamp())
    end = now + window_hours * 3600

    trips = conn.execute(
        """
        SELECT DISTINCT train_num, scheduled_departure
        FROM trips
        WHERE polled_station = ?
          AND scheduled_departure BETWEEN ? AND ?
        ORDER BY scheduled_departure ASC
        LIMIT ?
        """,
        (station, now, end, limit),
    ).fetchall()

    results = []
    for row in trips:
        p = predict(conn, row["train_num"], station, row["scheduled_departure"])
        results.append(asdict(p))
    return {"station": station, "count": len(results), "predictions": results}