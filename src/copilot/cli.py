"""Command line: `copilot <command>`. The Dagster assets call the same functions."""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from copilot.settings import get_settings
from copilot.sources import b3_cotahist, bcb_sgs, cvm, investor, tesouro


def _d(s: str) -> date:
    return date.fromisoformat(s)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="copilot")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("synthetic", help="generate the fictional portfolio through the real parsers")
    s.add_argument("--start", type=_d)
    s.add_argument("--end", type=_d)

    c = sub.add_parser("cotahist", help="B3 end-of-day prices")
    c.add_argument("--start", type=_d, default=date.today() - timedelta(days=7))
    c.add_argument("--end", type=_d, default=date.today())

    b = sub.add_parser("bcb", help="CDI, Selic, IPCA, PTAX")
    b.add_argument("--start", type=_d, default=date.today() - timedelta(days=365 * 3))
    b.add_argument("--end", type=_d, default=date.today())

    sub.add_parser("tesouro", help="Tesouro Direto rates")

    v = sub.add_parser("cvm", help="CVM open data")
    v.add_argument("dataset", choices=["ipe", "fca", "dfp", "itr", "fii"])
    v.add_argument("--year", type=int, default=date.today().year)

    sub.add_parser("inbox", help="load your B3 exports and balances from data/inbox")

    e = sub.add_parser("export-marts", help="write the app's tables to parquet (data/marts)")
    e.add_argument("--out", default=None)

    pe = sub.add_parser("export-public", help="write the public screener snapshot")
    pe.add_argument("--out", default="snapshots")
    pe.add_argument("--min-rows", type=int, default=1000, help="refuse to publish fewer assets than this")

    args = p.parse_args(argv)
    st = get_settings()
    if args.cmd == "synthetic":
        from copilot.synthetic import default_window, generate

        start, end = default_window()
        out = generate(st, args.start or start, args.end or end)
    elif args.cmd == "cotahist":
        out = {}
        d = args.start
        while d <= args.end:
            if d.weekday() < 5:
                out[d.isoformat()] = b3_cotahist.ingest_day(st, d)
            d += timedelta(days=1)
    elif args.cmd == "bcb":
        out = bcb_sgs.ingest_all(st, args.start, args.end)
    elif args.cmd == "tesouro":
        out = {"rows": tesouro.ingest(st)}
    elif args.cmd == "cvm":
        fn = {"ipe": cvm.ingest_ipe, "fca": cvm.ingest_fca, "fii": cvm.ingest_fii,
              "dfp": lambda s, y: cvm.ingest_statements(s, "DFP", y),
              "itr": lambda s, y: cvm.ingest_statements(s, "ITR", y)}[args.dataset]
        out = {"rows": fn(st, args.year)}
    elif args.cmd == "export-public":
        from copilot.marts import export_public

        out = export_public(st, args.out, args.min_rows)
    elif args.cmd == "export-marts":
        from copilot.marts import export

        out = export(st, args.out)
    else:
        out = [r.__dict__ for r in investor.process_inbox(st)]
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
