"""Give every version of ADM the same macOS identity, so macOS keeps the owner's privacy choices after an update.

The identity is the owner's team, not one certificate: a renewed certificate still matches. The secure timestamp keeps the installed app valid after the
certificate expires. The certificate and its key stay in the Keychain. The build runs this (scripts/tauri-cli.cjs), so an older ADM installs a signed version too.
Usage: adm_sign.py AppDateManager.app
"""
import re
import subprocess
import sys

BUNDLE = "com.underchargers.appdatemanager"


def signing_identity():
    """The owner's valid Apple certificate: Developer ID first, then Apple Development. Expired ones are not listed by macOS."""
    if sys.platform != "darwin":
        return None
    listed = subprocess.run(["/usr/bin/security", "find-identity", "-v", "-p", "codesigning"], capture_output=True, text=True, timeout=30).stdout
    found = re.findall(r'\b([0-9A-F]{40}) "((Developer ID Application|Apple Development): [^"]+)"', listed)
    for ident, name, kind in sorted(found, key=lambda row: row[2] != "Developer ID Application"):
        # The name of a development certificate shows a member number. The team is inside the certificate.
        pem = subprocess.run(["/usr/bin/security", "find-certificate", "-a", "-Z", "-p", "-c", name], capture_output=True, text=True, timeout=30).stdout
        for digest_, certificate in re.findall(r"SHA-1 hash: ([0-9A-F]{40})\n(?:.*\n)*?(-----BEGIN CERTIFICATE-----[^-]+-----END CERTIFICATE-----)", pem):
            subject = subprocess.run(["/usr/bin/openssl", "x509", "-noout", "-subject", "-enddate"], input=certificate, capture_output=True, text=True, timeout=30).stdout
            team = re.search(r"\bOU ?= ?([A-Z0-9]{10})\b", subject)
            if digest_ == ident and team:
                return {"id": ident, "name": name, "team": team[1], "expires": (re.search(r"notAfter=(.+)", subject) or [None, None])[1]}
    return None


def sign(app):
    identity = signing_identity()
    if not identity:
        print("No valid Apple signing certificate on this Mac. macOS will ask for its privacy permissions again after this update.")
        return
    rule = f'=designated => identifier "{BUNDLE}" and anchor apple generic and certificate leaf[subject.OU] = "{identity["team"]}"'
    subprocess.run(["/usr/bin/codesign", "--force", "--timestamp", "--identifier", BUNDLE, "-r", rule, "--sign", identity["id"], str(app)], check=True, timeout=300)
    print("Signed for team", identity["team"])


if __name__ == "__main__":
    sign(sys.argv[1])
