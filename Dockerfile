FROM python:3.13-slim
WORKDIR /app
COPY server.py /app/server.py
COPY public /app/public
RUN mkdir -p /app/data && useradd --system --uid 10001 --home-dir /app alsed && chown -R alsed:alsed /app/data
USER alsed
ENV PORT=8080 PYTHONUNBUFFERED=1 ALSED_DATA_DIR=/app/data
VOLUME ["/app/data"]
EXPOSE 8080
CMD ["python", "server.py"]
