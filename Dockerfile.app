# The Streamlit app, for Cloud Run (service) or any container host.
#   docker build -f Dockerfile.app -t homes-app .
#   docker run --rm -p 8080:8080 homes-app        # then open http://localhost:8080
# The data in data/ is copied in at build time: the image shows the CSVs of the commit it was built from, so a new
# nightly commit needs a new image. No secrets, no environment variables required, no GCP access.

# python:3.12-slim (Debian 13), pinned by digest (checked 22 Dec 2026) so every build starts from the same base.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Only what the app reads at runtime (app.py, logic/, ui/, assets/, data/, the Streamlit theme).
COPY .streamlit/config.toml .streamlit/config.toml
COPY app.py ./
COPY logic/ logic/
COPY ui/ ui/
COPY assets/ assets/
COPY data/ data/

# Run as an unprivileged user; the app only reads files.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

# Cloud Run sets PORT (8080 by default). Headless: no browser, no first-run email prompt.
ENV PORT=8080
EXPOSE 8080
CMD ["sh", "-c", "exec streamlit run app.py --server.port=${PORT} --server.address=0.0.0.0 --server.headless=true"]
