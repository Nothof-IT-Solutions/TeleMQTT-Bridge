FROM python:3.12-slim-bookworm AS build

ARG PJSIP_VERSION=2.18
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl swig libssl-dev ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir setuptools==80.9.0

WORKDIR /build
RUN curl --fail --location --retry 3 \
    "https://github.com/pjsip/pjproject/archive/refs/tags/${PJSIP_VERSION}.tar.gz" \
    | tar xz --strip-components=1
# Per-instance capacity; the SIP coordinator starts additional instances as needed.
RUN printf '#define PJSUA_MAX_CALLS 32\n#define PJSUA_MAX_ACC 32\n' > pjlib/include/pj/config_site.h \
    && ./configure CFLAGS="-fPIC" CXXFLAGS="-fPIC" --disable-sound --disable-video \
    && make dep && make -j2
WORKDIR /build/pjsip-apps/src/swig/python
RUN make && python setup.py install
RUN python -c "import pjsua2"

FROM python:3.12-slim-bookworm
ARG BUILD_ARCH
ARG BUILD_VERSION=1.0.0
RUN apt-get update && apt-get install -y --no-install-recommends libssl3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /usr/local/lib/python3.12/site-packages/ /usr/local/lib/python3.12/site-packages/
RUN pip install --no-cache-dir paho-mqtt==2.1.0 \
    && python -c "import pjsua2, paho.mqtt.client"
WORKDIR /app
COPY sip2mqtt/ /app/
COPY icon.png /app/web/icon.png
ENV PYTHONUNBUFFERED=1
CMD ["python", "admin.py"]
LABEL io.hass.name="TeleMQTT-Bridge" \
      io.hass.description="Passive SIP-Anrufsignalisierung über MQTT" \
      io.hass.type="app" \
      io.hass.arch="${BUILD_ARCH}" \
      io.hass.version="${BUILD_VERSION}"
