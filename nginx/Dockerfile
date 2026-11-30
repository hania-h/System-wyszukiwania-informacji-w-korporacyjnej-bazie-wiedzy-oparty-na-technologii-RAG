# nginx z automatycznym certyfikatem: jeśli w /etc/nginx/certs nie ma cert.pem i key.pem,
# przy starcie powstaje certyfikat samopodpisany (lokalne uruchomienie, prezentacja).
# Certyfikat firmowy: wgraj cert.pem i key.pem do nginx/certs/ – zostanie użyty zamiast niego.
FROM nginx:1.27-alpine
RUN apk add --no-cache openssl
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY 10-cert.sh /docker-entrypoint.d/10-cert.sh
# sed: na wypadek końców linii z Windows (CRLF) po pobraniu z gita
RUN sed -i 's/\r$//' /docker-entrypoint.d/10-cert.sh && chmod +x /docker-entrypoint.d/10-cert.sh
