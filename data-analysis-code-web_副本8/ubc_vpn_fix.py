#!/usr/bin/env python3
"""
macOS network reset helper for 'VPN always needed' problem.

What it does:
1) Detect all network services (Wi-Fi, Ethernet, etc.).
2) Turn OFF all system proxies on each service (HTTP/HTTPS/SOCKS/FTP, Auto Proxy URL, Auto-Discovery).
3) Reset DNS servers to clean public ones (Cloudflare + Google) OR back to Empty if you prefer.
4) Flush DNS cache.
5) Print a final summary from `scutil --proxy` and `networksetup -getdnsservers`.

USAGE:
  sudo python3 ubc_vpn_fix.py           # apply (recommended)
  sudo python3 ubc_vpn_fix.py --empty   # use 'Empty' DNS (DHCP-provided) instead of public DNS

Notes:
- Needs admin rights (sudo).
- Safe: only touches network proxies & DNS, nothing else.
"""

import subprocess
import shlex
import sys

PUBLIC_DNS = ["1.1.1.1", "8.8.8.8"]  # Cloudflare + Google
USE_EMPTY_DNS = ("--empty" in sys.argv)

def run(cmd):
    """Run a shell command, returning (code, stdout, stderr)."""
    if isinstance(cmd, str):
        cmd_list = shlex.split(cmd)
    else:
        cmd_list = cmd
    proc = subprocess.Popen(cmd_list, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    out, err = proc.communicate()
    return proc.returncode, out.strip(), err.strip()

def list_services():
    code, out, err = run(["networksetup", "-listallnetworkservices"])
    if code != 0:
        raise SystemExit(f"Failed to list services: {err or out}")
    services = []
    for line in out.splitlines():
        line = line.strip()
        if not line or "denotes that a network service is disabled" in line:
            continue
        if line.startswith("*"):
            continue  # disabled
        services.append(line)
    return services

def turn_off_all_proxies(service):
    cmds = [
        ["networksetup", "-setwebproxystate", service, "off"],
        ["networksetup", "-setsecurewebproxystate", service, "off"],
        ["networksetup", "-setsocksfirewallproxystate", service, "off"],
        ["networksetup", "-setftpproxystate", service, "off"],
        ["networksetup", "-setautoproxystate", service, "off"],
        ["networksetup", "-setproxyautodiscovery", service, "off"],
    ]
    for c in cmds:
        run(c)

def set_dns(service):
    if USE_EMPTY_DNS:
        run(["networksetup", "-setdnsservers", service, "Empty"])
    else:
        run(["networksetup", "-setdnsservers", service, *PUBLIC_DNS])

def flush_dns():
    run(["dscacheutil", "-flushcache"])
    run(["killall", "-HUP", "mDNSResponder"])

def show_summary(services):
    print("\n=== PROXY SUMMARY (scutil --proxy) ===")
    code, out, err = run(["scutil", "--proxy"])
    print(out or err)

    print("\n=== DNS SERVERS PER SERVICE ===")
    for s in services:
        code, out, err = run(["networksetup", "-getdnsservers", s])
        print(f"[{s}] {out or err}")

def main():
    services = list_services()
    if not services:
        raise SystemExit("No network services found.")

    print("Services detected:", services)

    for s in services:
        print(f"\n-- Turning OFF proxies on: {s}")
        turn_off_all_proxies(s)

        print(f"-- Setting DNS on: {s} ->", "Empty (DHCP)" if USE_EMPTY_DNS else "1.1.1.1, 8.8.8.8")
        set_dns(s)

    print("\n-- Flushing DNS cache")
    flush_dns()

    show_summary(services)
    print("\nDone. If you're on campus, try visiting https://www.google.com without any third-party VPN.")
    if not USE_EMPTY_DNS:
        print("If you prefer to use your ISP/DHCP DNS, re-run with:  sudo python3 ubc_vpn_fix.py --empty")

if __name__ == "__main__":
    main()