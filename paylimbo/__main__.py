"""PayLimbo finds "money debited, order not placed" bugs before customers do.

    python -m paylimbo              open the dashboard
    python -m paylimbo test         test a practice shop and print the problems
    python -m paylimbo selfcheck    prove that every planted bug is found, one at a time
"""
import argparse
import json
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx

from .engine import JOURNEYS, KINDS, Engine
from .history import History
from .net import start_server
from .wire import FAULTS, MESSAGES


def describe(plan):
    return " + ".join(f"{MESSAGES[m][2]}: {FAULTS[f].lower()}" for m, f in plan) or "nothing broken"


def wait_forever():
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopped.")


def cmd_dashboard(args):
    from .server import create_dashboard
    engines = ([Engine(args.gateway, args.shop_url, args.wire_port, args.webhook_path)] if args.shop_url
               else [Engine(kind) for kind in KINDS])
    url = start_server(create_dashboard(engines, History()), args.port)
    print(f"PayLimbo is running at {url}\nKeep this window open. Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, [url]).start()
    wait_forever()


def cmd_test(args):
    engine = Engine(args.gateway, args.shop_url, args.wire_port, args.webhook_path)
    bugs = list(engine.bugs) if args.bugs == "all" else [b for b in args.bugs.split(",") if b and b != "none"]
    unknown = [b for b in bugs if b not in engine.bugs]
    if unknown:
        sys.exit(f"Unknown bug: {', '.join(unknown)}. Choose from: {', '.join(engine.bugs)}")
    if (args.browser or args.show) and not engine.has_page:
        sys.exit("Only the UPI practice shop has a web page to test in a browser.")
    history = History()
    result = history.get(history.save(engine.run_all(bugs, args.deep, args.browser or args.show, args.show)))
    s = result["summary"]
    print(f"\n{s['runs']} checkouts tested on {result['shop_name']}, {s['failed']} ended with a problem.\n")
    for g in s["groups"]:
        first = result["cases"][g["cases"][0]]
        print(f"  {g['title']}  ({len(g['cases'])} run{'s' if len(g['cases']) > 1 else ''})\n    Example: {JOURNEYS[first['journey']]}, "
              f"{describe(first['plan'])}\n    {g['text']}\n    Likely fix: {g['hint']}\n")
    for word, items in (result["changes"] or {}).items():
        if items:
            print(f"  {word.capitalize()} since the last run: {'; '.join(items)}")
    if args.report:
        from .report import make_report
        Path(args.report).write_text(make_report(result), encoding="utf-8")
        print(f"Report saved to {args.report}")
    if args.save:
        Path(args.save).write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Full results saved to {args.save}")
    sys.exit(1 if s["failed"] else 0)            # lets GitHub Actions and similar tools stop a release


def cmd_selfcheck(args):
    good = True
    for kind in KINDS:
        engine = Engine(kind)
        print(f"\n{engine.name:<36}{'Found?':<9}Failing runs")
        found = 0
        for name, (title, _) in engine.bugs.items():
            s = engine.run_all([name])["summary"]
            found += bool(s["failed"])
            print(f"  {title:<34}{'yes' if s['failed'] else 'NO':<9}{s['failed']} of {s['runs']}", flush=True)
        clean = engine.run_all([], deep=args.deep)["summary"]
        print(f"  Found {found} of {len(engine.bugs)} planted bugs. "
              f"With no bugs: {clean['failed']} false alarms in {clean['runs']} runs.")
        good = good and found == len(engine.bugs) and not clean["failed"]
    sys.exit(0 if good else 1)


def cmd_shop(args):
    shop = KINDS[args.gateway][2].create_shop(args.gateway_url)
    print(f"The {KINDS[args.gateway][0]} is running at {start_server(shop, args.port)}\nPress Ctrl+C to stop.", flush=True)
    wait_forever()


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # so Windows can print the rupee sign
    parser = argparse.ArgumentParser(prog="paylimbo", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    own = argparse.ArgumentParser(add_help=False)
    own.add_argument("--gateway", choices=KINDS, default="upi", help="which payment gateway the shop uses")
    own.add_argument("--shop-url", help="test your own shop instead of a practice shop")
    own.add_argument("--wire-port", type=int, default=0, help="fixed port for the wire (needed for your own shop)")
    own.add_argument("--webhook-path", help="where your own shop receives payment messages")
    commands = parser.add_subparsers(dest="command")

    p = commands.add_parser("dashboard", parents=[own], help="open the dashboard (default)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--no-browser", action="store_true", help="do not open the page automatically")
    p.set_defaults(run=cmd_dashboard)

    p = commands.add_parser("test", parents=[own], help="run the tests and print the problems")
    p.add_argument("--bugs", default=None, help="all, none, or bug names separated by commas")
    p.add_argument("--browser", action="store_true", help="click through the shop's page in a real browser")
    p.add_argument("--show", action="store_true", help="the same, with the browser window visible")
    p.add_argument("--deep", action="store_true", help="also break two messages at once")
    p.add_argument("--report", metavar="FILE", help="save a shareable HTML report")
    p.add_argument("--save", metavar="FILE", help="save every result as JSON")
    p.set_defaults(run=cmd_test)

    p = commands.add_parser("selfcheck", help="check that each planted bug is found")
    p.add_argument("--deep", action="store_true", help="also break two messages at once on the correct shops")
    p.set_defaults(run=cmd_selfcheck)

    p = commands.add_parser("shop", help="run only a practice shop")
    p.add_argument("--gateway", choices=KINDS, default="upi")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--gateway-url", default="http://127.0.0.1:8100/bank")
    p.set_defaults(run=cmd_shop)

    argv = sys.argv[1:]
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help")):
        argv = ["dashboard", *argv]
    args = parser.parse_args(argv)
    if args.command == "test" and args.bugs is None:
        args.bugs = "none" if args.shop_url else "all"
    try:
        args.run(args)
    except httpx.ConnectError:
        sys.exit(f"Could not reach the shop at {args.shop_url}. Is it running?")
    except httpx.HTTPStatusError as problem:
        sys.exit(f"Your shop did not accept {problem.request.url.path}. See the README for the addresses it needs.")
    except RuntimeError as problem:
        sys.exit(str(problem))
    except OSError as problem:
        sys.exit(f"Could not open a port, so it may be in use. Try another one, such as --port 8050. ({problem})")


if __name__ == "__main__":
    main()
