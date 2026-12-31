#!/bin/bash
# prepare.sh PATH_TO_HERMES_AGENT_CLONE     (then: bash build.sh)
# Writes ctx/: the product files of the two PR heads, merged onto the main revision of the pinned image.
# The clone needs the three commits: the image's revision and both heads (git fetch origin pull/175697/head).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
main=f14083810cbfb516c2a5783c00c34e3d23e19384   # org.opencontainers.image.revision of the image in build.sh
cd "$1"
for spec in O:0937fdca56e0968819666e42d57abc5aabdd270a N:6b43cca5f9c250c6910517c739da5e99527827cf; do
  arm=${spec%%:*} head=${spec#*:}
  tree=$(git merge-tree --write-tree "$main" "$head")   # stops here on a conflict
  mkdir -p "$here/ctx/$arm/overlay"
  git diff --name-only "$main" "$tree" -- . ':!tests' ':!apps' > "$here/ctx/$arm/files.txt"
  : > "$here/ctx/$arm/base.sha256"
  while read -r f; do
    mkdir -p "$here/ctx/$arm/overlay/$(dirname "$f")"
    git show "$tree:$f" > "$here/ctx/$arm/overlay/$f"
    echo "$(git show "$main:$f" | sha256sum | cut -d' ' -f1)  /opt/hermes/$f" >> "$here/ctx/$arm/base.sha256"
  done < "$here/ctx/$arm/files.txt"
  echo "$arm head=$head files=$(tr '\n' ' ' < "$here/ctx/$arm/files.txt")"
done
