#!/bin/bash
# Builds the files of a GitHub release into dist/ from the last commit.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf dist
mkdir dist
git archive --prefix=steamdeck-controller/ -o dist/steamdeck-controller.tar.gz HEAD
git show HEAD:get.sh > dist/get.sh
git show HEAD:packaging/install-steam-deck-controller.desktop \
    > dist/install-steam-deck-controller.desktop
