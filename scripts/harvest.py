"""Harvest CLI.

    python -m scripts.harvest identify <repo-name>   # verify an OAI-PMH endpoint (Identify)
    python -m scripts.harvest run [--source NAME] [--full]
    python -m scripts.harvest status
    python -m scripts.harvest list                   # configured repositories
"""

import argparse
import asyncio

from lxml import etree
from sqlalchemy import select

from app.db.models import HarvestState
from app.db.session import worker_session
from app.sources.http import PoliteClient
from app.sources.oai_pmh import NS, OaiPmhConnector
from app.sources.registry import load_repositories
from app.worker.tasks import _harvest


async def identify(name: str) -> None:
    repo = next((r for r in load_repositories() if r.name == name), None)
    if repo is None:
        raise SystemExit(f"no repository named {name!r} in config")
    if not repo.base_url:
        raise SystemExit(f"{name}: base_url is not set (TODO in config/repositories.yaml)")
    async with PoliteClient() as client:
        xml = await OaiPmhConnector(repo, client).identify()
    root = etree.fromstring(xml)
    ident = root.find("oai:Identify", NS)
    if ident is None:
        err = root.find("oai:error", NS)
        raise SystemExit(f"not a valid Identify response: {err.text if err is not None else xml[:300]!r}")
    for field in ("repositoryName", "baseURL", "protocolVersion", "earliestDatestamp", "granularity",
                  "deletedRecord", "adminEmail"):
        print(f"{field:18} {ident.findtext(f'oai:{field}', namespaces=NS)}")


async def status() -> None:
    async with worker_session() as s:
        for st in (await s.execute(select(HarvestState).order_by(HarvestState.source_name))).scalars():
            print(f"{st.source_name:28} {st.last_status or '-':8} from={st.last_from_datestamp or '-':22} "
                  f"records={st.records_seen:<8} token={'yes' if st.last_resumption_token else 'no'} "
                  f"{('error=' + st.last_error[:80]) if st.last_error else ''}")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("identify").add_argument("name")
    run = sub.add_parser("run")
    run.add_argument("--source")
    run.add_argument("--full", action="store_true", help="ignore incremental state")
    sub.add_parser("status")
    sub.add_parser("list")
    a = p.parse_args()
    if a.cmd == "identify":
        asyncio.run(identify(a.name))
    elif a.cmd == "run":
        for r in asyncio.run(_harvest(only=a.source, full=a.full)):
            print(r)
    elif a.cmd == "status":
        asyncio.run(status())
    else:
        for r in load_repositories():
            print(f"{r.name:12} enabled={r.enabled!s:5} {r.base_url or 'TODO: base_url not set'}")


if __name__ == "__main__":
    main()
