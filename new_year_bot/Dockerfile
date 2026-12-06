FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    groupadd -r party && useradd -r -g party -d /app party
COPY party_bot ./party_bot
RUN mkdir -p /app/data && chown -R party:party /app
USER party
CMD ["python", "-m", "party_bot.main"]
