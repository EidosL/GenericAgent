"""CLI for context_mode.

    python plugins/context_mode/cli.py index <file> [--label L]
    python plugins/context_mode/cli.py search "query1" "query2" [--source L] [--limit 5]
    python plugins/context_mode/cli.py exec --lang python --intent "..." [--file F] --code "print(1)"
    python plugins/context_mode/cli.py batch "cmd1" "cmd2" --queries "q1" "q2"
    python plugins/context_mode/cli.py journal "note" --session s
    python plugins/context_mode/cli.py resume [--session s]
    python plugins/context_mode/cli.py stats | purge
    python plugins/context_mode/cli.py ingest <dir> [--pattern "*.log"]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from plugins.context_mode import engine
    from plugins.context_mode.store import Store
else:
    from . import engine
    from .store import Store


def _emit(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="context_mode", description="GA context_mode tools")
    p.add_argument("--db", default=None, help="sqlite path (default: CTX_MODE_DB or ~/.context_mode_ga/context.db)")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("index", help="index a file (html stripped) or stdin with '-'")
    a.add_argument("path")
    a.add_argument("--label", default=None)
    a.add_argument("--kind", default=None)

    s = sub.add_parser("search", help="FTS5 search across indexed sources")
    s.add_argument("queries", nargs="+")
    s.add_argument("--source", default=None, help="only search this source label")
    s.add_argument("--limit", type=int, default=5)

    e = sub.add_parser("exec", help="run code, return only its printed output")
    e.add_argument("--lang", default="python", choices=["python", "javascript", "shell", "powershell"])
    e.add_argument("--code", default=None)
    e.add_argument("--code-file", default=None)
    e.add_argument("--intent", default="")
    e.add_argument("--file", default=None, help="exposed to the script as CTX_FILE / FILE_CONTENT")
    e.add_argument("--timeout", type=float, default=120)
    e.add_argument("--json", action="store_true")

    b = sub.add_parser("batch", help="run commands, index outputs, answer queries")
    b.add_argument("commands", nargs="+")
    b.add_argument("--queries", nargs="+", required=True)
    b.add_argument("--limit", type=int, default=3)
    b.add_argument("--timeout", type=float, default=120)

    j = sub.add_parser("journal", help="append a session journal note")
    j.add_argument("text")
    j.add_argument("--kind", default="note")
    j.add_argument("--session", default="default")

    r = sub.add_parser("resume", help="state block for session resumption")
    r.add_argument("--session", default=None)
    r.add_argument("--budget", type=int, default=2048)

    sub.add_parser("stats", help="store counters")
    sub.add_parser("purge", help="drop all indexed sources and journal")

    pr = sub.add_parser("prune", help="automatic time-and-size based retention (age + size cap)")
    pr.add_argument("--dry-run", action="store_true",
                    help="report what would be removed without changing the DB")
    pr.add_argument("--days", type=int, default=None,
                    help="max source age in days (0 disables the age rule)")
    pr.add_argument("--max-mb", type=int, default=None,
                    help="live DB size cap in MiB (0 disables the size rule)")
    pr.add_argument("--keep-min", type=int, default=None,
                    help="never evict sources younger than N minutes")
    pr.add_argument("--session", default=None, help="protect this session's sources")
    pr.add_argument("--vacuum", dest="vacuum", action="store_true", default=None)
    pr.add_argument("--no-vacuum", dest="vacuum", action="store_false")

    i = sub.add_parser("ingest", help="index files of a directory (e.g. GA .ga-output archives)")
    i.add_argument("dir")
    i.add_argument("--pattern", default="*.log")
    i.add_argument("--kind", default="ga-output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = Store(args.db)
    try:
        if args.cmd == "index":
            if args.path == "-":
                text = sys.stdin.read()
                res = engine.index_text(store, text, label=args.label, kind=args.kind or "stdin")
            else:
                res = engine.index_file(store, args.path, label=args.label, kind=args.kind)
            _emit(json.dumps(res, ensure_ascii=False))
        elif args.cmd == "search":
            labels = [args.source] if args.source else None
            _emit(engine.render_search(store, args.queries, labels=labels, limit=args.limit))
        elif args.cmd == "exec":
            code = args.code if args.code is not None else Path(args.code_file).read_text(encoding="utf-8")
            res = engine.execute(store, code, language=args.lang, intent=args.intent,
                                 timeout=args.timeout, file=args.file)
            if args.json:
                _emit(json.dumps({k: v for k, v in res.items() if k != "text"}, ensure_ascii=False))
            else:
                _emit(res["text"])
        elif args.cmd == "batch":
            res = engine.batch(store, args.commands, args.queries, timeout=args.timeout, limit=args.limit)
            _emit(res["text"])
        elif args.cmd == "journal":
            _emit(json.dumps(engine.journal_add(store, args.text, kind=args.kind, session=args.session)))
        elif args.cmd == "resume":
            _emit(engine.resume(store, session=args.session, budget=args.budget))
        elif args.cmd == "stats":
            _emit(json.dumps(engine.stats(store), ensure_ascii=False, indent=2))
        elif args.cmd == "purge":
            _emit(json.dumps(engine.purge(store)))
        elif args.cmd == "prune":
            res = engine.prune(store, max_age_days=args.days, max_db_mb=args.max_mb,
                               keep_min=args.keep_min, protect_session=args.session,
                               dry_run=args.dry_run, vacuum=args.vacuum)
            _emit(json.dumps(res, ensure_ascii=False, indent=2))
        elif args.cmd == "ingest":
            res = engine.ingest_dir(store, args.dir, pattern=args.pattern, kind=args.kind)
            _emit(json.dumps({"files": len(res), "changed": sum(1 for r in res if not r.get("unchanged")),
                              "chunks": sum(r.get("chunks", 0) for r in res)}, ensure_ascii=False))
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
