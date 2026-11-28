FROM python:3.12-slim
WORKDIR /srv
COPY lab/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY services services
COPY lab/canaries.json lab/canaries.json
COPY data/resumes data/resumes
WORKDIR /srv/services
