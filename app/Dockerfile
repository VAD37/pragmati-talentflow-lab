FROM python:3.12-slim
WORKDIR /srv
COPY --from=ghcr.io/astral-sh/uv:0.11.19 /uv /usr/local/bin/uv
COPY app/requirements.txt app/requirements.txt
RUN uv pip install --system --no-cache -r app/requirements.txt
COPY app app
COPY migrations migrations
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
