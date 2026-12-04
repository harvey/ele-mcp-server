FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .
RUN useradd --system app
USER app
EXPOSE 8000
# Stateless: no volume, no database. Configure with environment variables (see .env.example).
CMD ["exeter-ele-mcp", "--http", "--host", "0.0.0.0", "--port", "8000"]
