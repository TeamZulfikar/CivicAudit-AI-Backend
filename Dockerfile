# ==============================================================================
# CivicAudit AI - Backend Production Dockerfile
# Multi-Agent Procurement Forensic Engine
# ==============================================================================

FROM python:3.13-slim AS production

# Set Python environment variables for container stability
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PORT=8000 \
    HOST=0.0.0.0

WORKDIR /app

# Install curl and ca-certificates for health checks and Obscura download
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Install Obscura Rust headless browser (auto-detect x86_64 / aarch64; non-fatal fallback if unreachable)
RUN ARCH=$(uname -m) && \
    if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then ASSET="obscura-aarch64-linux-stealth.tar.gz"; \
    else ASSET="obscura-x86_64-linux-stealth.tar.gz"; fi && \
    (curl -fsSL "https://github.com/h4ckf0r0day/obscura/releases/latest/download/${ASSET}" -o /tmp/obscura.tar.gz && \
     tar -xzf /tmp/obscura.tar.gz -C /usr/local/bin && \
     chmod +x /usr/local/bin/obscura* && \
     rm -f /tmp/obscura.tar.gz) || echo "Obscura download skipped; falling back to Serper/DuckDuckGo."

# Create a secure, non-root user and group
RUN groupadd -g 10001 civicgroup && \
    useradd -u 10001 -g civicgroup -s /bin/bash -m civicuser

# Copy requirements and install Python dependencies (layer cached)
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# Copy source code and default assets
COPY . .

# Ensure data and reports directories exist with correct permissions
RUN mkdir -p /app/reports /app/data && \
    sed -i 's/\r$//' /app/start.sh && \
    chmod +x /app/start.sh && \
    chown -R civicuser:civicgroup /app

# Switch to non-root execution
USER civicuser

# Expose API port
EXPOSE 8000

# Health check to verify API responsiveness
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8000/api/settings || exit 1

# Launch Obscura CDP (if available) + Uvicorn
CMD ["/app/start.sh"]
