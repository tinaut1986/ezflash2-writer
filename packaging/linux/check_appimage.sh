#!/bin/bash
# Start the AppImage in a bare Ubuntu container without network and wait for its window, so a library that
# only the build machine has is noticed before a release (the AppImage catalog tests it in a similar way).
#   packaging/linux/check_appimage.sh dist/EZFlash2Writer-X.Y.Z-linux-x86_64.AppImage
# Needs docker, Xvfb and xwininfo. The X server runs outside the container: installing it inside would bring
# in some of the libraries this check is about.
set -euo pipefail

APPIMAGE="$(readlink -f "$1")"
TITLE='EZ-Flash II'
SECONDS_MAX=40
N=97
WORK="$(mktemp -d)"
NAME="ezflash2-check-$$"
XPID=

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  [ -z "$XPID" ] || kill "$XPID" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

cp "$APPIMAGE" "$WORK/app.AppImage"
chmod +x "$WORK/app.AppImage"
(cd "$WORK" && ./app.AppImage --appimage-extract >/dev/null)
chmod -R a+rX "$WORK"

# Only what every desktop has and an AppImage must not carry: the OpenGL libraries
docker build -q -t ezflash2-check - >/dev/null <<'DOCKERFILE'
FROM ubuntu:22.04
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends libgl1 libegl1 >/dev/null
DOCKERFILE

Xvfb ":$N" -screen 0 1280x900x24 -ac >/dev/null 2>&1 &
XPID=$!

docker run -d --name "$NAME" --network none --ipc host -e "DISPLAY=:$N" -e QT_QPA_PLATFORM=xcb \
  -v /tmp/.X11-unix:/tmp/.X11-unix -v "$WORK/squashfs-root:/app:ro" ezflash2-check /app/AppRun >/dev/null

for _ in $(seq "$SECONDS_MAX"); do
  sleep 1
  if [ "$(docker inspect -f '{{.State.Running}}' "$NAME")" != true ]; then
    echo "ERROR: the app closed instead of showing its window:"
    docker logs "$NAME" 2>&1 | tail -40
    exit 1
  fi
  for id in $(xwininfo -display ":$N" -root -tree 2>/dev/null | grep -F "$TITLE" | awk '{print $1}'); do
    if xwininfo -display ":$N" -id "$id" | grep -q 'Map State: IsViewable'; then
      echo "OK: the app shows its window in a clean system"
      exit 0
    fi
  done
done
echo "ERROR: no window titled '$TITLE' after $SECONDS_MAX seconds:"
docker logs "$NAME" 2>&1 | tail -40
exit 1
