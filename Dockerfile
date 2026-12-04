FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bridge ./bridge
COPY config.toml .
ENTRYPOINT ["python", "-m"]
CMD ["bridge", "--config", "config.toml"]
