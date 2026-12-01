FROM nginx:1.28.0-alpine@sha256:30f1c0d78e0ad60901648be663a710bdadf19e4c10ac6782c235200619158284

ENV STATION_UPSTREAM=station-service:8000 \
    RESERVATION_UPSTREAM=reservation-service:8000 \
    QUEUE_UPSTREAM=queue-service:8000 \
    NGINX_ENVSUBST_FILTER="^(DNS_RESOLVER|STATION_UPSTREAM|RESERVATION_UPSTREAM|QUEUE_UPSTREAM)$"

COPY nginx.conf /etc/nginx/templates/default.conf.template
COPY index.html style.css app.js /usr/share/nginx/html/
COPY entrypoint.sh /opt/chargeflow-entrypoint.sh
# Keep the entrypoint portable when checked out on Windows with CRLF.
RUN sed -i 's/\r$//' /opt/chargeflow-entrypoint.sh

EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
ENTRYPOINT ["/bin/sh", "/opt/chargeflow-entrypoint.sh"]
CMD ["nginx", "-g", "daemon off;"]
