# Deployment and recovery

Supported/verified path: local Python environment created with `uv sync --frozen --group dev`; run from project01 with `uv run --frozen uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8080 --workers 1`. Service startup and real HTTP/browser flows are tested on ephemeral loopback ports. Use exported environment variables from `.env.example`; .env is not read automatically.

Container candidate:

```bash
docker build -t project01-clearwork .
docker run --rm -p 127.0.0.1:8080:8080 -v project01-data:/data project01-clearwork
```

Image is intended to run as UID 10001 with one worker and persistent data volume. A build was attempted on this host. The base image pulled successfully, but the first RUN step could not start: `OCI runtime create failed ... open sysctl net.ipv4.ip_unprivileged_port_start ... permission denied`. The host also lacks the buildx CLI plugin and fell back to the legacy builder. Container build/runtime are therefore **blocked by host runtime configuration**; local execution is the tested delivery path. No privileged container workaround was attempted. Do not treat the Dockerfile as successful deployment evidence.

Set API_TOKEN before exposing to a network, configure ALLOWED_HOSTS, terminate TLS in a trusted proxy and size proxy limits/timeouts for actual CSV workloads. This service has no multi-tenant user management and must not be exposed publicly as-is. No external deployment has been performed.

Stop the service before backup. Copy the full DATA_DIR (including SQLite WAL/SHM files, if present) as a unit, protect it as client data, and restore while the service is stopped. Do not restore metadata independently from CSV artifacts. Restart converts running records to failed, preserving original input for replay. Failure tests cover process-state recovery, not power-loss/fsync or disk-failure durability. To clear all data, stop the service and remove DATA_DIR. No automated garbage collector or backup scheduler is included.
