#!/usr/bin/env bash
# Shared by the two deployment paths. Run before stopping the service.
set -euo pipefail
root=$(cd "$1" && pwd -P)
source_id=$2
version=$(cat "$root/VERSION")
if [[ ! "$version" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([+-][a-zA-Z0-9.-]+)?$ ]]; then
  echo "Invalid VERSION" >&2
  exit 1
fi

commit=unknown
tag=
# An unpacked source archive can be nested inside an unrelated checkout.
if [[ "$(git -C "$root" rev-parse --show-toplevel 2>/dev/null || true)" == "$root" ]]; then
  commit=$(git -C "$root" rev-parse --verify HEAD)
  changes=$(git -C "$root" status --porcelain --untracked-files=normal)
  if [[ -n "$changes" ]]; then
    commit="${commit}+local"
  elif [[ "$(git -C "$root" rev-parse --verify -q "refs/tags/$version^{commit}" || true)" == "$commit" ]]; then
    tag=$version
  fi
fi
printf 'version=%s\ncommit=%s\ntag=%s\ndeployed_at_utc=%s\nsource=%s\n' \
  "$version" "$commit" "$tag" "$(date -u +%FT%TZ)" "$source_id"
