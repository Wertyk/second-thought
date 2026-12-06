#!/bin/sh
set -eu

vendor=eval/_vendor
repo=$vendor/lethe
commit=b6053b7bdacc78a91b9ea4bb25f32edad278c495
files="LICENSE bench/__init__.py bench/forgeteval/__init__.py bench/forgeteval/adapter.py bench/forgeteval/generate.py bench/forgeteval/adversarial.py bench/forgeteval/adversarial_generated.py bench/forgeteval/tests.py bench/forgeteval/run.py"

git check-ignore -q "$repo/"
mkdir -p "$vendor"
test -d "$repo/.git" || git init -q --template= "$repo"
if ! git -C "$repo" cat-file -e "$commit^{commit}" 2>/dev/null; then
    git -C "$repo" fetch --no-tags --depth=1 https://github.com/deeplethe/lethe "$commit"
    test "$(git -C "$repo" rev-parse FETCH_HEAD)" = "$commit"
fi
# Materialize only the English benchmark and its license. Keep the Git objects for verification.
test "$(git -C "$repo" rev-parse "$commit^{commit}")" = "$commit"
git -C "$repo" restore --source="$commit" --worktree -- $files
printf '%s\n' "$commit" > "$repo/.forgeteval-sha"
printf 'ForgetEval lethe SHA %s\n' "$commit"
