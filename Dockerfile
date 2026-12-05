FROM python:3.12-slim
WORKDIR /app
COPY graphops.py .
COPY static ./static
EXPOSE 8000
CMD ["python", "-u", "graphops.py"]
