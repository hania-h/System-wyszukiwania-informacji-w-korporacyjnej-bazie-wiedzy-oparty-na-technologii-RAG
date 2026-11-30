#!/bin/sh
# Tworzy certyfikat samopodpisany, jeśli nie podano własnego.
# Nazwy, pod którymi system jest dostępny: SERVER_NAMES (np. "localhost 192.168.1.10 rag.firma.local").
set -e
DIR=/etc/nginx/certs
[ -f "$DIR/cert.pem" ] && [ -f "$DIR/key.pem" ] && exit 0
mkdir -p "$DIR"
SAN=""
for n in ${SERVER_NAMES:-localhost}; do
  case "$n" in
    *[!0-9.]*) SAN="$SAN,DNS:$n" ;;      # nazwa
    *)         SAN="$SAN,IP:$n" ;;       # adres IP
  esac
done
SAN="IP:127.0.0.1${SAN}"
openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
  -keyout "$DIR/key.pem" -out "$DIR/cert.pem" \
  -subj "/CN=$(echo ${SERVER_NAMES:-localhost} | cut -d' ' -f1)" \
  -addext "subjectAltName=$SAN" 2>/dev/null
echo "10-cert.sh: utworzono certyfikat samopodpisany dla: $SAN"
