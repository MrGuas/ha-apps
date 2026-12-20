# syntax=docker/dockerfile:1
# Servidor pequeño en Python, sin dependencias externas.

FROM alpine:3.24
RUN apk add --no-cache python3 ca-certificates tzdata
COPY app/server.py /usr/bin/panelfish.py

ARG BUILD_VERSION
LABEL \
    io.hass.name="PanelFish" \
    io.hass.description="Acuario familiar para el panel de la cocina" \
    io.hass.type="addon" \
    io.hass.version="${BUILD_VERSION}" \
    org.opencontainers.image.title="PanelFish" \
    org.opencontainers.image.source="https://github.com/MrGuas/ha-apps" \
    org.opencontainers.image.licenses="MIT"

CMD ["python3", "-u", "/usr/bin/panelfish.py"]
