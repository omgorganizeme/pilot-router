# Pilot router. Python standard library only: small image, nothing to install.
FROM public.ecr.aws/docker/library/python:3.11-slim
WORKDIR /app
COPY server.py /app/
ENV PYTHONUNBUFFERED=1
CMD ["python", "server.py"]
