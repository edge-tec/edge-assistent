#!/bin/zsh
cd "${0:A:h}" || exit 1
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
.venv/bin/python -m modules.check_media
result=$?
if [[ -t 0 ]]; then read -r "?Press Return to close "; fi
exit "$result"
