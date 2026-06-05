FROM python:3.10-slim

# Set environment variables for Python performance and safety
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Install necessary system libraries
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Pull the high-performance uv binary directly from its official image
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Set the active workspace directory
WORKDIR /workspace

# Copy dependencies declaration files
COPY pyproject.toml uv.lock ./

# Install python dependencies in a cached layer (excluding dev dependencies)
RUN uv sync --frozen --no-install-project --no-dev

# Copy application source code
COPY . .

# Expose microservice port
EXPOSE 8000

# Run Uvicorn asynchronously
CMD ["uv", "run", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
