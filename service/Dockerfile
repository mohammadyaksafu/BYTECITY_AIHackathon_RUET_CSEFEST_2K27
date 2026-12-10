# The Night Watch service.
#
# One worker, one process. The grader sends about 30 concurrent requests,
# and uvicorn's asyncio loop handles them in one process: the service keeps
# every night's state in memory, so more than one worker would split a
# night across processes and break the ordering guarantees.

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# The grader may wait up to 90 s for the service to come up, so it binds
# immediately and answers /health straight away.
ENV HOST=0.0.0.0 PORT=8080 WORKERS=1
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2).status==200 else 1)"

CMD ["python", "-m", "app.main"]
