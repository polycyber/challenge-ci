FROM python:3.12-alpine
RUN touch /srv/first-boot
CMD ["sh", "-c", "[ -e /srv/first-boot ] || { echo 'setup file gone'; exit 1; }; rm /srv/first-boot; exec python3 -m http.server 8000"]
