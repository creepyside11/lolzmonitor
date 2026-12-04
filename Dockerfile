FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot.py market.py storage.py miniapp.py ./
COPY web ./web
EXPOSE 3000
CMD ["python", "bot.py"]
