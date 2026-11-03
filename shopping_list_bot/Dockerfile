FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && \
    groupadd -r shopping && useradd -r -g shopping -d /app shopping
COPY shopping_bot ./shopping_bot
RUN mkdir -p /app/data && chown -R shopping:shopping /app
USER shopping
CMD ["python", "-m", "shopping_bot.main"]
