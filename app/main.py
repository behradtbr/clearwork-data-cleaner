"""Project-local API and persistence. External email/calendar writes are not implemented."""
import csv
import hmac
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from string import Formatter
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .cleaning import Recipe, clean, file_hash, profile
from .inference import GenerationFailed, ModelUnavailable, generate_email


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="data-entry.csv", min_length=1, max_length=200)
    records: list[dict[str, str | int | float | None]] = Field(min_length=1, max_length=10000)


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["template", "qwen"] = "template"
    template: str = Field(min_length=1, max_length=10000)
    values: dict[str, str] = Field(default_factory=dict, max_length=50)


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200)
    start: datetime
    end: datetime
    description: str = Field(default="", max_length=5000)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Use timezone-aware start and end times")
        if self.end <= self.start:
            raise ValueError("End must be after start")
        return self


def create_app(data_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="Clearwork · Project 01", version="0.1.0")
    root = Path(data_dir or os.getenv("DATA_DIR", "var")).resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    db_path = root / "workbench.sqlite"
    gate = threading.BoundedSemaphore(1)
    token = os.getenv("API_TOKEN", "")
    max_upload = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024

    @contextmanager
    def db():
        conn = sqlite3.connect(db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    with db() as conn:
        conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY, name TEXT NOT NULL, created TEXT NOT NULL, profile TEXT NOT NULL, sha256 TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, created TEXT NOT NULL, status TEXT NOT NULL, report TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY, kind TEXT NOT NULL, created TEXT NOT NULL, payload TEXT NOT NULL);
        """)
        conn.execute("UPDATE runs SET status='failed', report=? WHERE status='running'", (json.dumps({"error": "Processing interrupted; run again from preserved source"}),))

    def now():
        return datetime.now(timezone.utc).isoformat()

    def auth(request: Request):
        if token and not hmac.compare_digest(request.headers.get("authorization", ""), f"Bearer {token}"):
            raise HTTPException(401, "API token required")

    @app.middleware("http")
    async def boundaries(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            # No cookie credentials, cross-origin writes or permissive CORS.
            origin = request.headers.get("origin")
            if origin and origin != str(request.base_url).rstrip("/"):
                return JSONResponse({"detail": "Cross-origin API access denied"}, status_code=403)
            size = request.headers.get("content-length")
            if size:
                try:
                    if int(size) > max_upload + 1024 * 1024:
                        return JSONResponse({"detail": "Request too large"}, status_code=413)
                except ValueError:
                    return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)
            # Also bound chunked request bodies before multipart/JSON parsing.
            total = 0
            receive = request._receive

            async def bounded_receive():
                nonlocal total
                message = await receive()
                total += len(message.get("body", b""))
                if total > max_upload + 1024 * 1024:
                    raise HTTPException(413, "Request too large")
                return message

            request._receive = bounded_receive
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        response.headers["Cache-Control"] = "no-store"
        return response

    @contextmanager
    def processing():
        if not gate.acquire(blocking=False):
            raise HTTPException(409, "Another dataset is processing; retry shortly")
        try:
            yield
        finally:
            gate.release()

    def lookup(table, identifier):
        # Only internal constant table names; validate all public identifiers.
        try:
            uuid.UUID(identifier)
        except ValueError:
            raise HTTPException(404, "Record not found")
        with db() as conn:
            record = conn.execute(f"SELECT * FROM {table} WHERE id=?", (identifier,)).fetchone()
        if record is None:
            raise HTTPException(404, "Record not found")
        return dict(record)

    def register(path, identifier, name):
        info = profile(path)
        sha = file_hash(path)
        created = now()
        with db() as conn:
            conn.execute("INSERT INTO datasets VALUES(?,?,?,?,?)", (identifier, name, created, json.dumps(info), sha))
        return {"id": identifier, "name": name, "created": created, "profile": info, "sha256": sha}

    def save_action(kind, payload):
        identifier = str(uuid.uuid4())
        with db() as conn:
            conn.execute("INSERT INTO actions VALUES(?,?,?,?)", (identifier, kind, now(), json.dumps(payload)))
        return identifier

    @app.get("/api/health")
    def health():
        return {"status": "ok", "generation_configured": bool(os.getenv("QWEN_BASE_URL")), "auth_required": bool(token)}

    @app.get("/api/datasets", dependencies=[Depends(auth)])
    def datasets():
        with db() as conn:
            records = conn.execute("SELECT * FROM datasets ORDER BY created DESC").fetchall()
        return [{**dict(r), "profile": json.loads(r["profile"])} for r in records]

    @app.post("/api/datasets", dependencies=[Depends(auth)], status_code=201)
    def upload(file: UploadFile = File()):
        if not (file.filename or "").lower().endswith(".csv"):
            raise HTTPException(415, "Upload a UTF-8 .csv file")
        identifier = str(uuid.uuid4())
        path = root / f"{identifier}.csv"
        with processing():
            try:
                total = 0
                with path.open("wb") as handle:
                    while chunk := file.file.read(1024 * 1024):
                        total += len(chunk)
                        if total > max_upload:
                            raise HTTPException(413, "CSV exceeds upload limit")
                        handle.write(chunk)
                return register(path, identifier, Path(file.filename.replace("\\", "/")).name[:200])
            except (ValueError, UnicodeError, csv.Error) as exc:
                path.unlink(missing_ok=True)
                raise HTTPException(422, str(exc))
            except Exception:
                path.unlink(missing_ok=True)
                raise
            finally:
                file.file.close()

    @app.post("/api/entries", dependencies=[Depends(auth)], status_code=201)
    def entries(entry: Entry):
        headers = list(entry.records[0])
        if not headers or any(set(r) != set(headers) for r in entry.records):
            raise HTTPException(422, "All records must have the same nonempty column names")
        identifier = str(uuid.uuid4())
        path = root / f"{identifier}.csv"
        with processing():
            try:
                with path.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(headers)
                    for record in entry.records:
                        writer.writerow(["" if record[h] is None else str(record[h]) for h in headers])
                result = register(path, identifier, entry.name)
                save_action("data_entry", {"dataset_id": identifier, "rows": len(entry.records)})
                return result
            except (ValueError, UnicodeError, csv.Error) as exc:
                path.unlink(missing_ok=True)
                raise HTTPException(422, str(exc))

    @app.get("/api/datasets/{identifier}", dependencies=[Depends(auth)])
    def dataset(identifier: str):
        record = lookup("datasets", identifier)
        record["profile"] = json.loads(record["profile"])
        return record

    @app.post("/api/datasets/{identifier}/runs", dependencies=[Depends(auth)], status_code=201)
    def run(identifier: str, recipe: Recipe):
        lookup("datasets", identifier)
        run_id = str(uuid.uuid4())
        temporary = root / f"{run_id}.partial"
        with processing():
            with db() as conn:
                conn.execute("INSERT INTO runs VALUES(?,?,?,?,?)", (run_id, identifier, now(), "running", "{}"))
            try:
                report = clean(root / f"{identifier}.csv", temporary, recipe)
                report["source_sha256"] = file_hash(root / f"{identifier}.csv")
                temporary.replace(root / f"{run_id}.csv")
                with db() as conn:
                    conn.execute("UPDATE runs SET status='completed', report=? WHERE id=?", (json.dumps(report), run_id))
                return {"id": run_id, "dataset_id": identifier, "status": "completed", "report": report}
            except Exception as exc:
                temporary.unlink(missing_ok=True)
                with db() as conn:
                    conn.execute("UPDATE runs SET status='failed', report=? WHERE id=?", (json.dumps({"error": str(exc), "recipe": recipe.model_dump(mode="json")}), run_id))
                if isinstance(exc, (ValueError, UnicodeError, csv.Error)):
                    raise HTTPException(422, str(exc))
                raise

    @app.get("/api/runs", dependencies=[Depends(auth)])
    def runs():
        with db() as conn:
            records = conn.execute("SELECT * FROM runs ORDER BY created DESC LIMIT 100").fetchall()
        return [{**dict(r), "report": json.loads(r["report"])} for r in records]

    @app.get("/api/runs/{identifier}/download", dependencies=[Depends(auth)])
    def download(identifier: str):
        record = lookup("runs", identifier)
        if record["status"] != "completed":
            raise HTTPException(409, "Run has no completed output")
        return FileResponse(root / f"{identifier}.csv", media_type="text/csv", filename="cleaned-data.csv")

    @app.get("/api/runs/{identifier}/report", dependencies=[Depends(auth)])
    def report(identifier: str):
        record = lookup("runs", identifier)
        return Response(record["report"], media_type="application/json", headers={"Content-Disposition": 'attachment; filename="audit-report.json"'})

    @app.post("/api/drafts", dependencies=[Depends(auth)])
    async def draft(request: Draft):
        if any(len(k) > 100 or len(v) > 10000 for k, v in request.values.items()):
            raise HTTPException(422, "Template values too long")
        if request.mode == "template":
            try:
                fields = list(Formatter().parse(request.template))
                for _, field, spec, conversion in fields:
                    if field is not None and (not field.isidentifier() or spec or conversion):
                        raise ValueError("Use simple placeholders such as {name}")
                body = request.template.format_map(request.values)
            except (KeyError, ValueError) as exc:
                raise HTTPException(422, f"Invalid template or missing value: {exc}")
            provider = "template"
        else:
            try:
                generated = await generate_email(request.template, request.values)
                identifier = save_action("email_draft", generated)
                return {"id": identifier, **generated, "status": "draft_for_review"}
            except ModelUnavailable as exc:
                raise HTTPException(503, str(exc))
            except GenerationFailed as exc:
                raise HTTPException(502, str(exc))
        identifier = save_action("email_draft", {"body": body, "provider": provider})
        return {"id": identifier, "body": body, "provider": provider, "status": "draft_for_review"}

    @app.post("/api/events", dependencies=[Depends(auth)], status_code=201)
    def event(request: Event):
        identifier = save_action("calendar_event", request.model_dump(mode="json"))
        return {"id": identifier, "status": "ready_to_export"}

    @app.get("/api/events/{identifier}/download", dependencies=[Depends(auth)])
    def calendar(identifier: str):
        record = lookup("actions", identifier)
        if record["kind"] != "calendar_event":
            raise HTTPException(404, "Event not found")
        event = Event.model_validate(json.loads(record["payload"]))

        def escaped(value):
            return value.replace("\\", "\\\\").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n").replace(";", "\\;").replace(",", "\\,")

        def stamp(value):
            return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Clearwork//Project01//EN", "BEGIN:VEVENT", f"UID:{identifier}@clearwork.local", "DTSTAMP:" + stamp(datetime.fromisoformat(record["created"])), "DTSTART:" + stamp(event.start), "DTEND:" + stamp(event.end), "SUMMARY:" + escaped(event.title), "DESCRIPTION:" + escaped(event.description), "END:VEVENT", "END:VCALENDAR"]
        # Fold on Unicode boundaries to keep every physical line <= 75 octets.
        folded = []
        for line in lines:
            part = ""
            for char in line:
                if len((part + char).encode("utf-8")) > 75:
                    folded.append(part)
                    part = " "
                part += char
            folded.append(part)
        return Response("\r\n".join(folded) + "\r\n", media_type="text/calendar", headers={"Content-Disposition": 'attachment; filename="event.ics"'})

    @app.get("/api/actions", dependencies=[Depends(auth)])
    def actions():
        with db() as conn:
            records = conn.execute("SELECT * FROM actions ORDER BY created DESC LIMIT 100").fetchall()
        return [{**dict(r), "payload": json.loads(r["payload"])} for r in records]

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[h.strip() for h in os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()])
    app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="ui")
    return app
