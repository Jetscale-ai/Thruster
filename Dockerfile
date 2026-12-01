# ==========================================
# Jetscale Thruster
# The Kinetic Engine (Base OS + Tools)
# ==========================================

# Base images are pinned to the multi-arch index digest so a moved tag cannot
# change what we build on. The tag is informational only; to update a base,
# bump the digest in a reviewed change (see README "Updating base images").

# ------------------------------------------
# TARGET: thruster-dev
# ------------------------------------------
FROM ubuntu:24.04@sha256:562111b88caa79c71391c0c4d3c2114a7d5c35915c20561fd893cb1e07929e6b AS thruster-dev

ENV DEBIAN_FRONTEND=noninteractive
SHELL ["/bin/bash", "-c"]

# Install Core Mechanics
RUN apt-get update && apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
    curl \
    wget \
    git \
    make \
    jq \
    vim \
    nano \
    openssh-client \
    gnupg \
    ca-certificates \
    iputils-ping \
    dnsutils \
    tini \
    tzdata \
    unzip \
    ripgrep \
    && rm -rf /var/lib/apt/lists/*

# eMudhra intermediate compromise (2026-10-20): fail the build if the system
# bundle still trusts the root that chains to the compromised intermediates.
# Fixed in Ubuntu ca-certificates 20260816ubuntu0.24.04.1 / Alpine 20261020-r0.
# https://emudhra.we-have-a-problem.com/
# (grep matches the first base64 line of emSign ECC Root CA - G3,
#  SHA-256 86:A1:EC:BA:...:6B:BE:6B; the bundle carries no labels)
# Also fail if the bundle is missing or empty (grep would exit 2 and `!` would
# pass), and if the per-cert file is still in /etc/ssl/certs, which Go and
# OpenSSL clients read as a directory too.
RUN test -s /etc/ssl/certs/ca-certificates.crt \
    && ! grep -qF "MIICTjCCAdOgAwIBAgIKPPYHqWhwDtqLhDAKBggqhkjOPQQDAzBrMQswCQYDVQQG" /etc/ssl/certs/ca-certificates.crt \
    && ! test -e /etc/ssl/certs/emSign_ECC_Root_CA_-_G3.pem

# Install yq (Pinned Version + SHA-256 from the release's `checksums` file).
# Overriding YQ_VERSION or YQ_BINARY requires overriding YQ_SHA256 to match.
ARG YQ_VERSION=v4.44.3
ARG YQ_BINARY=yq_linux_amd64
ARG YQ_SHA256=a2c097180dd884a8d50c956ee16a9cec070f30a7947cf4ebf87d5f36213e9ed7
RUN curl -fsSL "https://github.com/mikefarah/yq/releases/download/${YQ_VERSION}/${YQ_BINARY}" -o /tmp/yq && \
    echo "${YQ_SHA256}  /tmp/yq" | sha256sum -c - && \
    install -m 0755 /tmp/yq /usr/bin/yq && \
    rm -f /tmp/yq

# -----------------------------------------
# TARGET: thruster
# -----------------------------------------
FROM alpine:3.22.8@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f AS thruster

RUN apk upgrade --no-cache && \
    apk add --no-cache --upgrade \
    ca-certificates \
    tini \
    tzdata \
    bash \
    curl

# eMudhra intermediate compromise (2026-10-20): fail the build if the system
# bundle still trusts the root that chains to the compromised intermediates.
# Fixed in Ubuntu ca-certificates 20260816ubuntu0.24.04.1 / Alpine 20261020-r0.
# https://emudhra.we-have-a-problem.com/
# (grep matches the first base64 line of emSign ECC Root CA - G3,
#  SHA-256 86:A1:EC:BA:...:6B:BE:6B; the bundle carries no labels)
# Also fail if the bundle is missing or empty (grep would exit 2 and `!` would
# pass), and if the per-cert file is still in /etc/ssl/certs, which Go and
# OpenSSL clients read as a directory too.
RUN test -s /etc/ssl/certs/ca-certificates.crt \
    && ! grep -qF "MIICTjCCAdOgAwIBAgIKPPYHqWhwDtqLhDAKBggqhkjOPQQDAzBrMQswCQYDVQQG" /etc/ssl/certs/ca-certificates.crt \
    && ! test -e /etc/ssl/certs/ca-cert-emSign_ECC_Root_CA_-_G3.pem

ENTRYPOINT ["/sbin/tini", "--"]
