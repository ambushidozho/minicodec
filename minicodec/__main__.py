import sys


def main():
    if len(sys.argv) < 2:
        print("Usage: python -m minicodec <live|record|play|stats> [args...]")
        raise SystemExit(2)

    cmd = sys.argv[1]
    argv = sys.argv[2:]

    if cmd == "live":
        from .live import main as m
        m(argv)
    elif cmd == "record":
        from .record import main as m
        m(argv)
    elif cmd == "play":
        from .play import main as m
        m(argv)
    elif cmd == "stats":
        from .stats import main as m
        m(argv)
    else:
        print(f"Unknown command: {cmd}")
        raise SystemExit(2)


if __name__ == "__main__":
    main()