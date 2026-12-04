"""`mft` command line. Every board write is a dry run unless --execute is given."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

from . import __version__
from .adapters.base import IncompleteRead, StoreError, WriteBlocked
from .adapters.local import LocalStore
from .config import ConfigError, load_config
from .extract import SCHEMA, ExtractionError, build_prompt, parse_reply
from .sources import SourceError, ingest_chat, ingest_notes
from .state import State
from .validate import validate_extraction
from . import engine
from .brief import render_brief
from .drafts import write_draft

EXIT_ERR, EXIT_REFUSED, EXIT_INCOMPLETE = 1, 2, 3


def get_store(cfg, execute: bool):
    st = cfg.store
    if st.get("type", "local") == "local":
        return LocalStore(st.get("path") or os.path.join(cfg.state_dir, "board.json"), allow_writes=execute)
    from .adapters.notion import NotionStore
    return NotionStore.from_config(st, allow_writes=execute)


def _today(args) -> str:
    return args.today or os.environ.get("MFT_TODAY") or dt.date.today().isoformat()


def cmd_ingest(cfg, args):
    with State(cfg.state_dir) as s:
        if args.kind == "notes":
            if not args.date:
                raise SourceError("notes need --date (the meeting date, YYYY-MM-DD)")
            src, how = ingest_notes(s, args.file, args.title, args.date, args.source_id, args.link, args.replace)
        else:
            src, how = ingest_chat(s, args.file, args.title, args.date, args.source_id, args.link, args.replace)
        s.save()
    print(f"{how}: {src['source_id']} ({src['kind']}, {src['date']}, {len(src['lines'])} lines)")


def cmd_sources(cfg, args):
    with State(cfg.state_dir) as s:
        for src in s.list_sources():
            print(f"{src['source_id']}  {src['kind']}  {src['date']}  {src['title']}  ({len(src['lines'])} lines)")


def _board(cfg, execute=False):
    store = get_store(cfg, execute)
    return store, engine.board_items(store)


def cmd_prompt(cfg, args):
    with State(cfg.state_dir) as s:
        src = s.get_source(args.source_id)
        if not src:
            raise SourceError(f"unknown source {args.source_id}")
        _, board = _board(cfg)
        open_items = list(engine.open_items_index(s, board).values())
        text = build_prompt(src, [p.name for p in cfg.roster], open_items)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(text)
        print(f"prompt written to {args.out}")
    else:
        print(text)


def cmd_extract(cfg, args):
    with State(cfg.state_dir) as s:
        src = s.get_source(args.source_id)
        if not src:
            raise SourceError(f"unknown source {args.source_id}")
        _, board = _board(cfg)
        oi = engine.open_items_index(s, board)
        if args.from_file:
            with open(args.from_file, encoding="utf-8") as f:
                reply = f.read()
        else:
            from .llm import from_config
            reply = from_config(cfg.llm).complete(build_prompt(src, [p.name for p in cfg.roster], list(oi.values())))
        data = parse_reply(reply)
        res = validate_extraction(cfg, src, data, oi)
        added = 0
        for c in res["accepted"]:
            old = s.data["candidates"].get(c["key"])
            if old and old.get("state") != "superseded":
                continue
            c["state"] = "pending"
            s.data["candidates"][c["key"]] = c
            added += 1
        s.data["rejected"] = [r for r in s.data["rejected"] if r.get("source_id") != src["source_id"]] + \
            [dict(r, source_id=src["source_id"]) for r in res["rejected"]]
        s.data["warnings"][src["source_id"]] = res["warnings"]
        cp = s.data.setdefault("completions_pending", {})
        for c in res["completions"]:
            cp[c["key"]] = c
        s.save()
    kinds = {}
    for c in res["accepted"]:
        kinds[c["kind"]] = kinds.get(c["kind"], 0) + 1
    print(f"{src['source_id']}: accepted {len(res['accepted'])} ({', '.join(f'{v} {k}' for k, v in sorted(kinds.items())) or 'none'}),"
          f" new {added}, rejected {len(res['rejected'])}, completions {len(res['completions'])}")
    for r in res["rejected"]:
        print(f"  rejected: {r['title']}: {r['reason']}")
    for c in res["accepted"]:
        for i in c["issues"] + c["notes"]:
            print(f"  note: {c['title']}: {i}")
    for w in res["warnings"]:
        print(f"  warning: {w}")


def cmd_review(cfg, args):
    with State(cfg.state_dir) as s:
        _, board = _board(cfg)
        engine.propose(s, board)
        s.save()
        print(engine.render_review(s))


def cmd_reply(cfg, args):
    with State(cfg.state_dir) as s:
        try:
            out = engine.apply_reply(s, cfg, args.text, args.by, args.version, _today(args))
        except engine.ReviewError as e:
            print(f"NOT RECORDED: {e}")
            return EXIT_REFUSED
        s.save()
    print("\n".join(out))


def cmd_apply(cfg, args):
    with State(cfg.state_dir) as s:
        store = get_store(cfg, args.execute)
        out = engine.apply(s, cfg, store, args.execute, _today(args), float(cfg.brief.get("approval_ttl_hours", 72)))
        s.save()
    print("\n".join(out))
    return EXIT_REFUSED if any("FAILED" in o for o in out) else 0


def cmd_progress(cfg, args):
    with State(cfg.state_dir) as s:
        store = get_store(cfg, args.execute)
        msg = engine.progress(s, cfg, store, args.item_id, args.note, args.by, args.execute, _today(args), args.status)
        s.save()
    print(msg)
    return EXIT_REFUSED if msg.startswith("REFUSED") else 0


def cmd_done(cfg, args):
    with State(cfg.state_dir) as s:
        store = get_store(cfg, args.execute)
        msg = engine.complete(s, cfg, store, args.item_id, args.source, args.line, args.quote, args.by,
                              args.execute, _today(args))
        s.save()
    print(msg)
    return EXIT_REFUSED if msg.startswith(("REFUSED", "NOT CLOSED")) else 0


def cmd_brief(cfg, args):
    with State(cfg.state_dir) as s:
        try:
            _, board = _board(cfg)
        except IncompleteRead as e:
            print(f"Brief skipped: the board read was incomplete ({e}). Nothing marked as shown.")
            return EXIT_INCOMPLETE
        print(render_brief(s, board, dt.date.fromisoformat(_today(args)), cfg.max_per_section, record=not args.dry_run))
        if not args.dry_run:
            s.save()


def cmd_draft(cfg, args):
    with State(cfg.state_dir) as s:
        _, board = _board(cfg)
        path = write_draft(s, args.source_id, board)
    print(f"draft written (not sent): {path}")
    with open(path, encoding="utf-8") as f:
        print(f.read())


def cmd_status(cfg, args):
    with State(cfg.state_dir) as s:
        c = {}
        for x in s.data["candidates"].values():
            c[x.get("state")] = c.get(x.get("state"), 0) + 1
        print(json.dumps({"store": cfg.store.get("type", "local"), "sources": len(s.list_sources()),
                          "candidates": c, "items": len(s.data["items"]),
                          "proposal": (s.data.get("proposal") or {}).get("version")}, sort_keys=True))


def cmd_schema(cfg, args):
    print(json.dumps(SCHEMA, indent=2))


def cmd_notion(cfg, args):
    from .adapters.notion import NotionStore, UrllibTransport, bootstrap, DEFAULT_VERSION
    if args.action == "bootstrap":
        token = os.environ.get(cfg.store.get("token_env", "NOTION_TOKEN"), "")
        if not args.execute:
            print(json.dumps(bootstrap(None, args.parent_page, args.title, False, cfg.store.get("properties")), indent=2))
            print("dry run: nothing created. Re-run with --execute (needs the token env var).")
            return
        t = UrllibTransport(token, cfg.store.get("notion_version", DEFAULT_VERSION))
        print(json.dumps(bootstrap(t, args.parent_page, args.title, True, cfg.store.get("properties")), indent=2))
        return
    if cfg.store.get("type") != "notion":
        print("config store.type is not 'notion'")
        return EXIT_ERR
    store = NotionStore.from_config(cfg.store, allow_writes=False)
    probs = store.schema_problems()
    print("schema ok" if not probs else "\n".join(probs))
    return EXIT_REFUSED if probs else 0


def cmd_demo(cfg, args):
    from .demo import run_demo
    return run_demo(args.dir)


def build_parser():
    p = argparse.ArgumentParser(prog="mft", description="Meeting follow-through: grounded extraction, chat review, safe apply.")
    p.add_argument("--config", default=os.environ.get("MFT_CONFIG"), help="config JSON (default: offline local store)")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("ingest", help="import notes (text/markdown) or a chat export (JSONL)")
    a.add_argument("kind", choices=["notes", "chat"])
    a.add_argument("file")
    a.add_argument("--title", required=True)
    a.add_argument("--date", help="meeting date YYYY-MM-DD (chat: defaults to first message)")
    a.add_argument("--source-id")
    a.add_argument("--link", help="link back to the original notes")
    a.add_argument("--replace", action="store_true", help="supersede an earlier version of the same source id")
    a.set_defaults(fn=cmd_ingest)
    sub.add_parser("sources", help="list ingested sources").set_defaults(fn=cmd_sources)
    a = sub.add_parser("prompt", help="print the extraction prompt for the host agent's model")
    a.add_argument("source_id"); a.add_argument("--out"); a.set_defaults(fn=cmd_prompt)
    a = sub.add_parser("extract", help="validate a model extraction against the source")
    a.add_argument("source_id")
    g = a.add_mutually_exclusive_group(required=True)
    g.add_argument("--from", dest="from_file", help="JSON reply saved from the host model")
    g.add_argument("--llm", action="store_true", help="use the optional configured model adapter")
    a.set_defaults(fn=cmd_extract)
    sub.add_parser("review", help="reconcile with the board and print the numbered review list").set_defaults(fn=cmd_review)
    a = sub.add_parser("reply", help="record a reviewer's chat reply")
    a.add_argument("text"); a.add_argument("--by", required=True); a.add_argument("--version", required=True)
    a.add_argument("--today"); a.set_defaults(fn=cmd_reply)
    a = sub.add_parser("apply", help="apply approved items (dry run unless --execute)")
    a.add_argument("--execute", action="store_true"); a.add_argument("--today"); a.set_defaults(fn=cmd_apply)
    a = sub.add_parser("progress", help="add a progress note to an item")
    a.add_argument("item_id"); a.add_argument("--note", required=True); a.add_argument("--by", required=True)
    a.add_argument("--status", default="In progress", choices=["Open", "In progress", "Waiting"])
    a.add_argument("--execute", action="store_true"); a.add_argument("--today"); a.set_defaults(fn=cmd_progress)
    a = sub.add_parser("done", help="close an item with proof from an ingested source")
    a.add_argument("item_id"); a.add_argument("--source", required=True)
    a.add_argument("--line", type=int, action="append", required=True); a.add_argument("--quote")
    a.add_argument("--by", required=True); a.add_argument("--execute", action="store_true"); a.add_argument("--today")
    a.set_defaults(fn=cmd_done)
    a = sub.add_parser("brief", help="daily brief (first appearance only, due today/tomorrow repeat)")
    a.add_argument("--today"); a.add_argument("--dry-run", action="store_true"); a.set_defaults(fn=cmd_brief)
    a = sub.add_parser("draft", help="write a follow-up message draft (never sent)")
    a.add_argument("source_id"); a.set_defaults(fn=cmd_draft)
    sub.add_parser("status", help="counts").set_defaults(fn=cmd_status)
    sub.add_parser("schema", help="print the extraction JSON schema").set_defaults(fn=cmd_schema)
    a = sub.add_parser("notion", help="Notion schema check or database bootstrap")
    a.add_argument("action", choices=["check", "bootstrap"])
    a.add_argument("--parent-page"); a.add_argument("--title", default="Meeting follow-through")
    a.add_argument("--execute", action="store_true"); a.set_defaults(fn=cmd_notion)
    a = sub.add_parser("demo", help="run the fictional end-to-end demo in a temp dir")
    a.add_argument("--dir"); a.set_defaults(fn=cmd_demo)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        cfg = load_config(args.config)
        if args.cmd == "notion" and args.action == "bootstrap" and not args.parent_page:
            raise ConfigError("bootstrap needs --parent-page")
        return args.fn(cfg, args) or 0
    except IncompleteRead as e:
        print(f"STOPPED, board read incomplete: {e}", file=sys.stderr)
        return EXIT_INCOMPLETE
    except WriteBlocked as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return EXIT_REFUSED
    except (ConfigError, SourceError, ExtractionError, StoreError, engine.ReviewError, ValueError,
            FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERR


if __name__ == "__main__":
    sys.exit(main())
