#!/usr/bin/env python3
"""Set the Tapo Camera Account password without it touching chat,
shell history, or process arguments: run over an interactive SSH
session and type it at the silent prompt.

  ssh -t avanek@100.87.81.52 'python3 ~/porch-camera/go2rtc/set_camera_password.py'
"""
import getpass
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
CRED_FILE = os.path.join(BASE, "camera.env")


def main():
    print("Tapo Camera Account for the porch camera (Front Door).")
    user = input("Camera username [avanek]: ").strip() or "avanek"
    password = getpass.getpass("Camera password (typing is hidden): ")
    if not password or password == "REPLACE_ME":
        print("No password entered; nothing changed.")
        return 1
    if getpass.getpass("Type it again to confirm: ") != password:
        print("Passwords did not match; nothing changed.")
        return 1
    host = "192.168.0.245"
    try:
        with open(CRED_FILE) as fh:
            for line in fh:
                if line.startswith("CAMERA_HOST="):
                    host = line.split("=", 1)[1].strip() or host
    except OSError:
        pass
    fd = os.open(CRED_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write("# Tapo C206 local Camera Account. Mode 600, gitignored,\n"
                 "# never leaves the NUC.\n"
                 f"CAMERA_HOST={host}\nCAMERA_USER={user}\n"
                 f"CAMERA_PASSWORD={password}\n")
    os.chmod(CRED_FILE, 0o600)
    print("Saved. go2rtc and the portal pick it up within ~10 seconds;")
    print("then open the porch camera page and sign in to see the feed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
