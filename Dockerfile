FROM python:3.12.16-alpine3.25@sha256:bc21b0346f531d55bcf3759f1f03df668fa0f0ba6bb1f5fa50f395f9dd680ea7
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 BOT_DB_PATH=/data/bot.sqlite3
WORKDIR /app
# Apply updates from the pinned Alpine release. The bot uses the standard library.
RUN apk upgrade --no-cache \
    && python -m pip uninstall --yes pip \
    && rm -f /usr/local/lib/python3.12/ensurepip/_bundled/pip-*.whl \
    && mkdir /data \
    && chown 10001:10001 /data
COPY business_bot/ business_bot/
COPY config/example.toml config/example.toml
USER 10001:10001
ENTRYPOINT ["python", "-m", "business_bot"]
CMD ["demo"]
