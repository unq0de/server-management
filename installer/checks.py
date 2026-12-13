"""Input checks shared by install.sh and the installer's interface. Standard library only."""
import ipaddress
import os

# The installer gives the dashboard write access to everything inside a storage folder: never do that to the system itself.
SYSTEM_TREES = ("/etc", "/usr", "/boot", "/proc", "/sys", "/dev", "/run", "/bin", "/sbin", "/lib", "/lib64", "/root")
SYSTEM_DIRS = ("/", "/var", "/var/lib", "/var/log", "/var/cache", "/tmp")


def inside(path, parent):
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def folder_problem(path):
    path = path.strip()
    if not path:
        return "Enter a folder"
    if not path.startswith("/"):
        return "Enter the full path, starting with /"
    if ":" in path or "\n" in path:
        return "The path must not contain a colon"
    real = os.path.realpath(path)
    if not os.path.isdir(real):
        return "This folder does not exist"
    if real in SYSTEM_DIRS or any(inside(real, t) for t in SYSTEM_TREES):
        return "This is a system folder"
    return None


def ip_problem(ip):
    try:
        a = ipaddress.IPv4Address(ip.strip())
    except ValueError:
        return "Enter an IPv4 address, e.g. 192.168.1.10"
    if a.is_loopback or a.is_unspecified or a.is_multicast or int(a) == 0xFFFFFFFF:
        return "Other devices cannot reach this address"
    return None


def password_problem(pw, repeat):
    if not 10 <= len(pw) <= 128:
        return "Use 10 to 128 characters"
    if any(ord(c) < 32 or ord(c) == 127 for c in pw):
        return "Control characters are not allowed"
    if pw != repeat:
        return "The passwords do not match"
    return None
