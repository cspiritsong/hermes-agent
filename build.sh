#!/bin/bash
# build.sh   Images: plain-{M,O,N} (the official image, no systemd) and sysd-{M,O,N} (the same plus systemd).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
image=docker.io/nousresearch/hermes-agent@sha256:954910f5832654b0557b5655d65270628f2e5f5eda7252a725c4dccf532f34ac
cd "$here/ctx"
podman pull -q "$image" >/dev/null
podman tag "$image" localhost/p175697-plain:M
for arm in O N; do
  # The files that the overlay replaces must be those of the main revision it was merged onto.
  cut -d' ' -f3 $arm/base.sha256 | xargs podman run --rm --network none --entrypoint sha256sum localhost/p175697-plain:M > $arm/image.sha256
  diff <(sort $arm/base.sha256) <(sort $arm/image.sha256) || { echo "STOP: image files differ from main ($arm)"; exit 1; }
  # A stale .pyc must not win over the replaced source.
  stale=""
  while read -r f; do
    case $f in *.py) stale="$stale /opt/hermes/$(dirname "$f")/__pycache__/$(basename "$f" .py).*.pyc" ;; esac
  done < $arm/files.txt
  printf 'FROM localhost/p175697-plain:M\nUSER root\nCOPY overlay/ /opt/hermes/\nRUN rm -f %s\n' "$stale" > $arm/Containerfile.plain
  podman build -q -t localhost/p175697-plain:$arm -f $arm/Containerfile.plain $arm
done
mkdir -p M
printf 'FROM localhost/p175697-plain:M\nUSER root\nRUN apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends systemd systemd-sysv dbus dbus-user-session libpam-systemd >/dev/null\n' > M/Containerfile.sysd
podman build -q -t localhost/p175697-sysd:M -f M/Containerfile.sysd M
for arm in O N; do
  sed 's#p175697-plain:M#p175697-sysd:M#' $arm/Containerfile.plain > $arm/Containerfile.sysd
  podman build -q -t localhost/p175697-sysd:$arm -f $arm/Containerfile.sysd $arm
done
echo BUILD-DONE
