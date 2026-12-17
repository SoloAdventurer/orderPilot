FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the policy-embedding model into the image so start-up needs no download.
ENV FASTEMBED_CACHE_PATH=/srv/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')" \
    && chmod -R a+rX /srv/models

COPY app ./app
COPY data ./data
COPY prompts ./prompts

RUN useradd --create-home --uid 10001 orderpilot
USER orderpilot

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
