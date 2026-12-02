# challenge-ci in a container, for authors who have Docker but not Python.
# It drives the host's Docker engine through its socket; see
# scripts/challenge-ci-docker and the README ("Check your challenge before pushing").
FROM docker:29.10-cli

RUN apk add --no-cache python3 git \
 && python3 -m venv /opt/challenge-ci \
 # the challenge repository is mounted from the host and owned by another uid
 && git config --system --add safe.directory '*'

COPY pyproject.toml README.md /src/
COPY challenge_ci /src/challenge_ci
RUN /opt/challenge-ci/bin/pip install --no-cache-dir --disable-pip-version-check /src && rm -rf /src

ENV PATH=/opt/challenge-ci/bin:$PATH PYTHONUNBUFFERED=1
ENTRYPOINT ["challenge-ci"]
CMD ["--help"]
