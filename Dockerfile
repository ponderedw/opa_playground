# The only place that names the OPA version. The demo's OPA and the tests use it too.
FROM openpolicyagent/opa:1.23.3-static AS opa

FROM python:3.14-alpine AS app
COPY --from=opa /opa /usr/local/bin/opa
COPY app /app
USER 1000:1000
EXPOSE 8080
HEALTHCHECK --start-period=20s --start-interval=1s CMD wget -qO- "http://127.0.0.1:${PORT:-8080}/healthz" || exit 1
CMD ["python", "-u", "/app/server.py"]

# docker build --target test .    runs every test; nothing of it is in the published image
FROM app AS test
COPY sample /src/sample
COPY tests /src/tests
WORKDIR /src
ENV PYTHONDONTWRITEBYTECODE=1 APP_DIR=/app
RUN python -m unittest discover -s tests -v

FROM app
