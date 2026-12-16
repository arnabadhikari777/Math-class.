#!/usr/bin/env python3
"""Convert the Math Class VAPID_PRIVATE_KEY (raw base64url, DER base64, or a PEM file/text) into the raw 32-byte base64url
form that the Rust engine expects in CHAT_VAPID_PRIVATE_KEY, and print the matching public key.

The Vercel engine MUST use the SAME VAPID key pair as the Math Class site: a phone's push subscription is tied to the public key
it subscribed with, and a push signed with a different key is rejected by the push service.

    python scripts/vapid_key_to_raw.py "<VAPID_PRIVATE_KEY value or path to a .pem file>"
"""
import base64
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def load(value):
    value = value.strip()
    if os.path.isfile(value):
        value = open(value, "r").read().strip()
    if value.startswith("-----BEGIN"):
        return serialization.load_pem_private_key(value.encode(), None)
    pad = value + "=" * (-len(value) % 4)
    raw = base64.urlsafe_b64decode(pad)
    if len(raw) == 32:                                   # raw private scalar
        return ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
    return serialization.load_der_private_key(raw, None)  # PKCS#8 / SEC1 DER


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    key = load(sys.argv[1])
    raw = key.private_numbers().private_value.to_bytes(32, "big")
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    print("CHAT_VAPID_PRIVATE_KEY=" + b64u(raw))
    print("CHAT_VAPID_PUBLIC_KEY=" + b64u(pub))


if __name__ == "__main__":
    main()
