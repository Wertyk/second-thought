#!/bin/sh
set -eu

vendor=eval/_vendor
repo=$vendor/MEME-public
commit=c34f44be3a99078e9fb2afeb355abd6325083333
revision=7d02962893e7274cd76405b537516ecb824dfc9f
sha256=6f70485c6c8368f28ce7125aa5d5adca21cc170838b66d023578f99c84cb1bce
data=$vendor/meme_nofiller.json

git check-ignore -q "$data"
mkdir -p "$vendor"
test -d "$repo/.git" || git init -q "$repo"
if ! git -C "$repo" cat-file -e "$commit^{commit}" 2>/dev/null; then
    git -C "$repo" fetch --no-tags --depth=1 https://github.com/SeokwonJung-Jay/MEME-public "$commit"
fi
git -C "$repo" restore --source="$commit" --worktree -- \
    LICENSE code/eval/judge.py code/eval/run_agent.py code/eval/budget_tracker.py \
    code/agents/base.py results/judge_audit_144.json

check_sha256() {
    printf '%s  %s\n' "$sha256" "$1" | shasum -a 256 -c
}

if [ ! -f "$data" ] || ! check_sha256 "$data" >/dev/null; then
    partial=$(mktemp "$vendor/meme_nofiller.XXXXXX")
    trap 'rm -f "$partial"' EXIT
    curl -fsSL --retry 2 -o "$partial" \
        "https://huggingface.co/datasets/meme-benchmark/MEME/resolve/$revision/meme_nofiller.json"
    check_sha256 "$partial"
    mv "$partial" "$data"
fi
check_sha256 "$data"
printf 'MEME nofiller SHA-256 %s\n' "$sha256"
