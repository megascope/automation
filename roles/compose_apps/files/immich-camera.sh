#!/bin/bash
set -eu

# Never start a library scan against an empty mount point or ephemeral storage.
mountpoint -q /mnt/photos
mountpoint -q /mnt/overlay
mkdir -p /mnt/overlay/{upper,work} /media/camera
mount -t overlay overlay \
  -o lowerdir=/mnt/photos,upperdir=/mnt/overlay/upper,workdir=/mnt/overlay/work,userxattr,index=off,metacopy=off,redirect_dir=nofollow,xino=off \
  /media/camera

exec tini -- /bin/bash -c start.sh
