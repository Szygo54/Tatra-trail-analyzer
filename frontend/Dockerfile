FROM ghcr.io/astral-sh/uv:python3.12-bookworm
 
WORKDIR /app
 
COPY pyproject.toml ./
 
RUN uv sync --no-install-project
 
COPY src/ ./src/
 
ENV PYTHONPATH=/app/src
ENV PATH="/app/.venv/bin:$PATH"
 
CMD ["uv", "run", "streamlit", "run", "src/app.py", "--server.port=8501", "--server.address=0.0.0.0"]