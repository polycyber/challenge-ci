#!/bin/sh
set -eu
curl -fsS "$CHALLENGE_URL/flag"
echo
