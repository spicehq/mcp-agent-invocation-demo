FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --require-hashes --no-deps -r /app/requirements.txt
COPY server.py /app/server.py
COPY registry.json /app/registry.json
EXPOSE 9100
CMD ["python", "-u", "/app/server.py"]
