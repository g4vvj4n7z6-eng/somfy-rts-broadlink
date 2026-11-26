FROM python:3.12-slim
RUN pip install --no-cache-dir broadlink==0.19.0
COPY scripts/ /app/
WORKDIR /app
CMD ["python", "/app/rmbridge.py"]
