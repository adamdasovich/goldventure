#!/usr/bin/env bash
# Git post-merge hook for the server checkout. Installed as a symlink so a
# `git pull` keeps it current:
#
#   ln -sf /var/www/goldventure/frontend/deploy/post-merge-hook.sh \
#          /var/www/goldventure/.git/hooks/post-merge
#
# Why: `next start` serves public/ from disk, so a pull alone puts a new image
# file live. But pages that load an image through next/image never fetch that
# file — they fetch /_next/image, whose optimised output is cached under
# .next/cache/images for as long as nginx says the source is fresh, which is
# seven days for images. On 2026-09-18 a replaced socrates-miner.png stayed
# old on the homepage through every hard refresh until that directory was
# deleted by hand.
#
# deploy.sh does not need this: it swaps in a freshly built .next, which has
# no image cache. This covers the pull-only path.

set -u

cd "$(git rev-parse --show-toplevel)" || exit 0

# ORIG_HEAD is where the branch was before the merge. Missing on a fresh clone.
git rev-parse --verify -q ORIG_HEAD >/dev/null || exit 0

if git diff --name-only ORIG_HEAD HEAD -- frontend/public/ | grep -q .; then
  if [ -d frontend/.next/cache/images ]; then
    rm -rf frontend/.next/cache/images
    echo "post-merge: frontend/public/ changed, cleared .next/cache/images"
  fi
fi
