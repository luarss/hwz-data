#!/usr/bin/env bash
set -euo pipefail

changed=$(mktemp)
{
  git diff --name-only HEAD
  git ls-files --others --exclude-standard
} | sort -u > "$changed"

if [ ! -s "$changed" ]; then
  git fetch --quiet origin master
  git merge --quiet --ff-only origin/master
  exit 0
fi

git -c user.name=hwz-sync -c user.email=hwz-sync@users.noreply.github.com \
  stash push --quiet --include-untracked
git fetch --quiet origin master
git merge --quiet --ff-only origin/master
while IFS= read -r path; do
  if git cat-file -e "stash@{0}:$path" 2>/dev/null; then
    mkdir -p "$(dirname "$path")"
    git show "stash@{0}:$path" > "$path"
  elif git cat-file -e "stash@{0}^3:$path" 2>/dev/null; then
    mkdir -p "$(dirname "$path")"
    git show "stash@{0}^3:$path" > "$path"
  else
    rm -f "$path"
  fi
done < "$changed"
git stash drop --quiet
