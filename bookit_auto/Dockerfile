FROM python:3.12-slim
ARG BUILD_ARCH
ARG BUILD_VERSION=1.0.0-beta.24
LABEL io.hass.type="app" io.hass.version="$BUILD_VERSION" io.hass.arch="$BUILD_ARCH"
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Europe/Brussels
WORKDIR /opt/bookit
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY core/ /opt/bookit/
CMD ["python", "-u", "main_v1.py"]
