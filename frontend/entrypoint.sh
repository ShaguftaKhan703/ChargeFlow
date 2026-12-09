#!/bin/sh
set -eu

# Read the nameserver rather than assuming Docker and Kubernetes share DNS.
if [ -z "${DNS_RESOLVER:-}" ]; then
    DNS_RESOLVER="$(awk '$1 == "nameserver" { print $2; exit }' /etc/resolv.conf)"
    case "$DNS_RESOLVER" in *:*) DNS_RESOLVER="[$DNS_RESOLVER]" ;; esac
    export DNS_RESOLVER
fi

exec /docker-entrypoint.sh "$@"
