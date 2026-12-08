FROM python:3.13-slim
WORKDIR /srv/workbench
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.13.0 && uv sync --frozen --no-dev
COPY app ./app
RUN useradd --uid 10001 --create-home workbench && mkdir /data && chown workbench /data
USER workbench
ENV DATA_DIR=/data
EXPOSE 8080
CMD [".venv/bin/python", "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
