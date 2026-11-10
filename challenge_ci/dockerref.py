"""Docker image reference validation, following the grammar Docker itself uses.

Port of github.com/distribution/reference (regexp.go, normalize.go), which the
Docker CLI uses for `docker build -t`, `docker pull` and compose `image:`:

    reference      := name [ ":" tag ] [ "@" digest ]
    name           := [domain "/"] remote-name
    domain         := host [":" port]          (a host may contain capitals)
    remote-name    := path-component ["/" path-component]*
    path-component := [a-z0-9]+ (separator [a-z0-9]+)*
    separator      := [_.] | "__" | "-"+
    tag            := [A-Za-z0-9_][A-Za-z0-9_.-]{0,127}
    digest         := algorithm ":" hex{32,}

As in Docker, the first path element is a registry host only when it contains
a "." or ":", is "localhost", or has a capital letter; everything else is part
of the repository path, which must be lower case. The whole name is at most
255 characters.
"""

from __future__ import annotations

import re

_ALNUM = r"[a-z0-9]+"
_SEPARATOR = r"(?:[._]|__|[-]+)"
_PATH_COMPONENT = rf"{_ALNUM}(?:{_SEPARATOR}{_ALNUM})*"
_REMOTE_NAME = rf"{_PATH_COMPONENT}(?:/{_PATH_COMPONENT})*"
_DOMAIN_COMPONENT = r"(?:[a-zA-Z0-9]|[a-zA-Z0-9][a-zA-Z0-9-]*[a-zA-Z0-9])"
_HOST = rf"(?:{_DOMAIN_COMPONENT}(?:\.{_DOMAIN_COMPONENT})*|\[[a-fA-F0-9:]+\])"
_DOMAIN = rf"{_HOST}(?::[0-9]+)?"
_TAG = r"[\w][\w.-]{0,127}"
_DIGEST = r"[A-Za-z][A-Za-z0-9]*(?:[-_+.][A-Za-z][A-Za-z0-9]*)*:[0-9a-fA-F]{32,}"

_REMOTE_RE = re.compile(_REMOTE_NAME)
_DOMAIN_RE = re.compile(_DOMAIN)
_TAG_RE = re.compile(_TAG, re.ASCII)
_DIGEST_RE = re.compile(_DIGEST)
NAME_TOTAL_LENGTH_MAX = 255


class Reference:
    def __init__(self, domain: str, path: str, tag: str | None, digest: str | None):
        self.domain, self.path, self.tag, self.digest = domain, path, tag, digest


def parse(ref: str) -> Reference:
    """Parse an image reference, or raise ValueError with the reason (for authors)."""
    if not ref:
        raise ValueError("it is empty")
    if ref != ref.strip() or any(c.isspace() for c in ref):
        raise ValueError("it contains spaces")
    rest, digest = ref, None
    if "@" in rest:
        rest, digest = rest.split("@", 1)
        if not _DIGEST_RE.fullmatch(digest):
            raise ValueError(f"'@{digest}' is not a valid digest (expected @sha256:<64 hex characters>)")
    # The tag is after the last ':' that comes after the last '/' (a ':' before
    # that is a registry port).
    tag = None
    slash = rest.rfind("/")
    colon = rest.rfind(":")
    if colon > slash:
        rest, tag = rest[:colon], rest[colon + 1:]
        if not tag:
            raise ValueError("the tag after ':' is empty")
        if len(tag) > 128:
            raise ValueError(f"the tag is {len(tag)} characters long (at most 128)")
        if not _TAG_RE.fullmatch(tag):
            raise ValueError(f"the tag '{tag}' may only contain letters, digits, '_', '.' and '-', "
                             "and cannot start with '.' or '-'")
    if not rest:
        raise ValueError("the repository name is empty")
    domain, path = "", rest
    first, sep, remainder = rest.partition("/")
    if sep and ("." in first or ":" in first or first == "localhost" or first.lower() != first):
        domain, path = first, remainder
        if not _DOMAIN_RE.fullmatch(domain):
            raise ValueError(f"'{domain}' is not a valid registry host")
        if not path:
            raise ValueError("the repository name after the registry host is empty")
    if len(rest) > NAME_TOTAL_LENGTH_MAX:
        raise ValueError(f"the name is {len(rest)} characters long (at most {NAME_TOTAL_LENGTH_MAX})")
    if path.lower() != path:
        raise ValueError(f"the repository name '{path}' has capital letters; it must be lower case "
                         "(only a registry host such as Registry.example.com may have capitals)")
    if not _REMOTE_RE.fullmatch(path):
        bad = sorted({c for c in path if not (c.isalnum() or c in "._-/")})
        if bad:
            raise ValueError(f"the repository name '{path}' contains {', '.join(repr(c) for c in bad)}; "
                             "only lower-case letters, digits, '.', '_', '-' and '/' are allowed")
        raise ValueError(f"the repository name '{path}' is malformed: each part between '/' must start and end "
                         "with a letter or digit, and '.', '_', '__' or '-' may only appear between them")
    return Reference(domain, path, tag, digest)


def problem(ref: str) -> str | None:
    """None when ref is a valid image reference, else why it is not."""
    try:
        parse(ref)
    except ValueError as exc:
        return str(exc)
    return None
