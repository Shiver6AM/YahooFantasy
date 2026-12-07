"""Command line:  python -m fantasy_hockey [auth|refresh|app]"""
import subprocess
import sys
import webbrowser
from pathlib import Path

from .config import load_settings


def main(argv=None):
    argv = argv or sys.argv[1:]
    cmd = argv[0] if argv else "app"
    s = load_settings()
    if cmd == "auth":
        from .sources.yahoo import oauth_from_settings
        o = oauth_from_settings(s)
        url = o.authorize_url()
        print("Opening Yahoo in your browser. Approve access, then paste the code (or the full redirect URL) here.\n")
        print(url, "\n")
        webbrowser.open(url)
        o.exchange(input("Code: "))
        print("Authorized. Token saved.")
        print("For a cloud deployment, put this in the app's Secrets under [yahoo]:")
        print(f'refresh_token = "{o.token["refresh_token"]}"')
    elif cmd == "refresh":
        from .sources import live
        ld = live.fetch(s, prev=live.load_latest())
        print("Saved", live.save_snapshot(ld))
        um = ld.meta.get("unmatched_players") or []
        if um:
            print(f"{len(um)} players not matched to NHL stats:", ", ".join(um[:30]))
    elif cmd == "app":
        app = Path(__file__).resolve().parents[1] / "app.py"
        subprocess.run([sys.executable, "-m", "streamlit", "run", str(app)])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
