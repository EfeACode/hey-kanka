"""Hey Kanka - Ana giriş noktası."""

from __future__ import annotations

import argparse
import sys

import agent
import config
import tools
from listener import VoiceListener, play_beep


def terminal_confirm(desc: str) -> bool:
    ans = input(f"\n[ONAY GEREKİYOR] {desc}\nOnaylıyor musun? (e/h): ").strip().lower()
    return ans in ("e", "evet", "y", "yes")


def main() -> int:
    parser = argparse.ArgumentParser(description="Hey Kanka - Yerel Sesli Bilgisayar Asistanı")
    parser.add_argument(
        "--text",
        action="store_true",
        help="Mikrofon yerine terminalden yazarak test et.",
    )
    args = parser.parse_args()

    print("=== Hey Kanka (Yerel Bilgisayar Asistanı) ===")
    print("Acil durdurma: Fareyi sol-üst köşeye çek veya Ctrl+C bas.\n")
    try:
        config.RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass

    ok, status_msg = agent.check_ollama()
    print(f"[Ollama] {status_msg}")
    if not ok:
        return 1

    if args.text:
        print("\n[Metin Modu] Komut yazıp Enter'a bas (çıkmak için 'çık').")
        try:
            while True:
                try:
                    cmd = input("\nSen > ").strip()
                except (KeyboardInterrupt, EOFError):
                    break
                if not cmd or cmd.lower() in ("çık", "exit", "quit"):
                    break
                agent.run_task(cmd, confirm_fn=terminal_confirm)
                play_beep("done")
        finally:
            tools.stop_active_recording_if_any()
        return 0

    listener = VoiceListener()
    try:
        while True:
            cmd = listener.wait_for_command()
            if not cmd:
                continue
            try:
                agent.run_task(cmd, confirm_fn=terminal_confirm)
                play_beep("done")
                listener.mark_task_completed()
            except Exception as exc:
                print(f"[Hata] {exc}")
                play_beep("error")
    except KeyboardInterrupt:
        print("\n[Hey Kanka] Kapatılıyor. Görüşürüz!")
    finally:
        tools.stop_active_recording_if_any()
    return 0


if __name__ == "__main__":
    sys.exit(main())
