FROM python:3.12-alpine
CMD ["sh", "-c", "if [ -e /data/lock ]; then echo 'another instance holds /data/lock'; exit 1; fi; touch /data/lock; exec python3 -m http.server 8000"]
