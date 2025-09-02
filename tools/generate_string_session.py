"""
Generate Pyrogram string session for Muss/YukkiMusic-based bot.
Usage:
    python tools/generate_string_session.py
Requires:
    pip install pyrogram tgcrypto
"""

import sys

from pyrogram import Client


def ask(prompt, cast=str, default=None):
    val = input(
        f"{prompt}{' ['+str(default)+']' if default else ''}: ").strip()
    if not val and default is not None:
        return default
    return cast(val) if val else None


def main():
    print("=== Pyrogram String Session Generator ===")
    api_id = ask("API_ID (my.telegram.org)", int)
    api_hash = ask("API_HASH (my.telegram.org)")
    if not api_id or not api_hash:
        print("API_ID dan API_HASH wajib diisi.")
        sys.exit(1)

    print("\nLogin dengan nomor HP akun Telegram Anda (contoh: +62812xxxxxxx).")
    phone_number = ask(
        "Nomor HP (opsional, tekan Enter untuk input saat diminta oleh Pyrogram)",
        default="",
    )

    # ":memory:" agar tidak membuat file session lokal
    app = Client(
        name=":memory:",
        api_id=api_id,
        api_hash=api_hash,
        phone_number=phone_number or None,
    )

    print("\nMembuka sesi... Masukkan kode OTP dan password 2FA (jika diminta).")
    with app:
        session = app.export_session_string()
    print("\n=== STRING SESSION (salin semuanya) ===\n")
    print(session)
    print("\nSimpan ke ENV var: STRING_SESSIONS")
    print(
        "Jika ingin lebih dari satu assistant, pisahkan beberapa string dengan spasi atau baris baru."
    )
    print("\nContoh .env:")
    print("STRING_SESSIONS=" + session)


if __name__ == "__main__":
    main()
